"""Forms — loaders, versions, and responses.

A form is its own item with its own sharing, as a contact is. Its questions are
properties its versions own: the builder edits the draft, Publish numbers it,
and a published version never changes again (the database holds that too).
A response answers the current version, and its answers are the values of that
version's questions; the policies narrow who reads one to its respondent and
the form's writers, so the reads here need not.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import delete, exists, func
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import selectinload, undefer
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.errors import CodedError
from app.core.messages import FormMessages
from app.core.relationships import RelationshipType
from app.core.tools import CONTENT_KINDS, Tool
from app.db.advisory_locks import LockNamespace, advisory_lock
from app.db.authorization import standing_arg
from app.db.guild_standing import ActorContext, InstallContext
from app.db.session import routed_guild_id
from app.models.tenant.form import Form, FormAnswersPer, FormResponse, FormVersion
from app.models.tenant.initiative import Initiative
from app.models.tenant.metadata import (
    PLUGIN_ONLY_TYPES,
    MetadataDefinition,
    MetadataType,
    MetadataValue,
)
from app.models.tenant.relationship import EntityRelationship
from app.schemas.tenant.form import (
    FormDraftUpdate,
    FormQuestion,
    FormQuestionDefinition,
    FormQuestionRead,
    FormResponseBrief,
    FormResponseRead,
    FormSection,
    FormSectionRead,
    FormSubject,
    FormVersionRead,
    FormVersionSummary,
)
from app.schemas.tenant.property import PropertyValueInput
from app.schemas.tenant.tag import annotated_tags
from app.services.permissions import with_tool
from app.services.tenant import guild_plugins as guild_plugins_service
from app.services.tenant import metadata as metadata_service
from app.services.tenant import tags as tags_service

#: The kinds of answer a form cannot hold: a plug-in's own.
_NOT_ASKED = PLUGIN_ONLY_TYPES

#: What a response is never about: a form, or another response.
_NOT_SUBJECTS = frozenset({Tool.form.value, "form_response"})

#: The question types a section may be shown on, by the options picked.
_CHOICES = frozenset({MetadataType.select, MetadataType.multi_select})

#: The question types the summary counts per option.
_COUNTED = frozenset(
    {
        MetadataType.select,
        MetadataType.multi_select,
        MetadataType.checkbox,
        MetadataType.scale,
    }
)


def refusal(
    code: str, status_code: int = status.HTTP_422_UNPROCESSABLE_CONTENT
) -> HTTPException:
    return HTTPException(status_code=status_code, detail=code)


# ---------------------------------------------------------------------------
# Loading forms
# ---------------------------------------------------------------------------


def list_loader_options() -> list:
    """Eager-load what authorizing and serializing a form read: its sharing,
    its initiative, and the actions the request may take on it."""
    return [
        selectinload(Form.grants),
        selectinload(Form.initiative),
        undefer(Form.actions),
    ]


async def get_form(
    session: AsyncSession, form_id: int, *, populate_existing: bool = False
) -> Form | None:
    """A form as authorizing it reads it. RLS scopes the row to the
    request's guild."""
    statement = (
        select(Form)
        .where(Form.id == form_id)
        .options(*list_loader_options())
        .execution_options(populate_existing=populate_existing)
    )
    return (await session.exec(statement)).one_or_none()


async def get_form_hydrated(
    session: AsyncSession, form_id: int, *, populate_existing: bool = False
) -> Form | None:
    """:func:`get_form` plus the tags and properties a ``FormRead`` carries."""
    form = await get_form(session, form_id, populate_existing=populate_existing)
    if form is not None:
        await tags_service.annotate_tags(session, [form])
        await metadata_service.annotate_properties(session, [form])
    return form


async def community_holder(session: AsyncSession, guild_context: ActorContext) -> int:
    """The id of the install a community form goes into, once the person
    asking holds the ``community_forms`` surface in a community that has the
    community forms plug-in. A plug-in makes forms in an initiative."""
    if isinstance(guild_context, InstallContext):
        raise refusal(
            FormMessages.PLUGIN_INITIATIVE_REQUIRED, status.HTTP_403_FORBIDDEN
        )
    install = await guild_plugins_service.community_holder(
        session, guild_context, Tool.form
    )
    assert install.id is not None
    return install.id


# ---------------------------------------------------------------------------
# What each reader sees of a form beside its row
# ---------------------------------------------------------------------------


async def current_versions(
    session: AsyncSession, form_ids: Iterable[int]
) -> dict[int, tuple[int, int]]:
    """Each form's current version, ``(id, number)``: its published version
    with the highest number. A form never published has none."""
    ids = sorted(set(form_ids))
    if not ids:
        return {}
    rows = await session.exec(
        select(FormVersion.form_id, FormVersion.id, FormVersion.version_number)
        .where(
            col(FormVersion.form_id).in_(ids),
            col(FormVersion.published_at).is_not(None),
        )
        .ext(distinct_on(FormVersion.form_id))
        .order_by(FormVersion.form_id, col(FormVersion.version_number).desc())
    )
    return {form_id: (vid, number) for form_id, vid, number in rows.all()}


async def drafts(session: AsyncSession, form_ids: Iterable[int]) -> dict[int, int]:
    """Each form's draft, where the reader may read it: the policies show a
    draft to the form's writers alone."""
    ids = sorted(set(form_ids))
    if not ids:
        return {}
    rows = await session.exec(
        select(FormVersion.form_id, FormVersion.id).where(
            col(FormVersion.form_id).in_(ids),
            col(FormVersion.published_at).is_(None),
        )
    )
    return dict(rows.all())


async def response_counts(
    session: AsyncSession, form_ids: Iterable[int]
) -> dict[int, int]:
    """How many live responses to each form the reader can read: every one for
    a writer, their own otherwise, as the policies decide."""
    ids = sorted(set(form_ids))
    if not ids:
        return {}
    rows = await session.exec(
        select(FormResponse.form_id, func.count())
        .where(
            col(FormResponse.form_id).in_(ids),
            col(FormResponse.deleted_at).is_(None),
        )
        .group_by(FormResponse.form_id)
    )
    return dict(rows.all())


async def own_responses(
    session: AsyncSession,
    user_id: int | None,
    current: dict[int, tuple[int, int]],
) -> dict[int, FormResponse]:
    """The reader's own latest response to each form's current version."""
    versions = [version_id for version_id, _ in current.values()]
    if user_id is None or not versions:
        return {}
    rows = await session.exec(
        select(FormResponse)
        .where(
            col(FormResponse.form_version_id).in_(versions),
            FormResponse.respondent_id == user_id,
            col(FormResponse.deleted_at).is_(None),
        )
        .order_by(col(FormResponse.created_at).desc(), col(FormResponse.id).desc())
    )
    found: dict[int, FormResponse] = {}
    for response in rows.all():
        found.setdefault(response.form_id, response)
    return found


async def reader_fields(
    session: AsyncSession, forms: Sequence[Form], user_id: int | None
) -> dict[int, dict[str, Any]]:
    """What each form reports to this reader beside its row, for a page of
    forms at once: its current version and draft, the reader's own response,
    and how many responses they can read."""
    ids = [form.id for form in forms if form.id is not None]
    current = await current_versions(session, ids)
    draft = await drafts(session, ids)
    counts = await response_counts(session, ids)
    own = await own_responses(session, user_id, current)
    fields: dict[int, dict[str, Any]] = {}
    for form_id in ids:
        version = current.get(form_id)
        mine = own.get(form_id)
        fields[form_id] = {
            "current_version_id": version[0] if version else None,
            "current_version_number": version[1] if version else None,
            "draft_version_id": draft.get(form_id),
            "response_count": counts.get(form_id, 0),
            "my_response": (
                FormResponseBrief(
                    id=mine.id,  # type: ignore[arg-type]
                    form_version_id=mine.form_version_id,
                    submitted_at=mine.submitted_at,
                    archived_at=mine.archived_at,
                    subject=subject_of(mine),
                )
                if mine is not None
                else None
            ),
        }
    return fields


# ---------------------------------------------------------------------------
# Versions
# ---------------------------------------------------------------------------


async def get_version(
    session: AsyncSession, form_id: int, version_id: int
) -> FormVersion:
    """One of the form's versions the reader may read: a published one, or
    the draft for a writer."""
    version = (
        await session.exec(
            select(FormVersion).where(
                FormVersion.id == version_id, FormVersion.form_id == form_id
            )
        )
    ).one_or_none()
    if version is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=FormMessages.VERSION_NOT_FOUND
        )
    return version


async def current_version(session: AsyncSession, form: Form) -> FormVersion:
    """The version a response answers now; refused before the first Publish."""
    assert form.id is not None
    current = (await current_versions(session, [form.id])).get(form.id)
    if current is None:
        raise refusal(FormMessages.NOT_PUBLISHED, status.HTTP_409_CONFLICT)
    return await get_version(session, form.id, current[0])


async def _definitions(
    session: AsyncSession, version_ids: Iterable[int]
) -> dict[int, MetadataDefinition]:
    ids = sorted(set(version_ids))
    if not ids:
        return {}
    rows = await session.exec(
        select(MetadataDefinition).where(
            col(MetadataDefinition.form_version_id).in_(ids)
        )
    )
    return {defn.id: defn for defn in rows.all() if defn.id is not None}


def sections_of(version: FormVersion) -> list[FormSection]:
    """A version's sections, as it stores them."""
    return [FormSection.model_validate(section) for section in version.questions]


async def versions_of(session: AsyncSession, form_id: int) -> list[FormVersionSummary]:
    """Every version the reader may read, newest first, the draft (for a
    writer) at the top, each with how many of its responses they can read."""
    versions = (
        await session.exec(
            select(FormVersion)
            .where(FormVersion.form_id == form_id)
            .order_by(
                col(FormVersion.version_number).desc().nulls_first(),
                col(FormVersion.id).desc(),
            )
        )
    ).all()
    counts = dict(
        (
            await session.exec(
                select(FormResponse.form_version_id, func.count())
                .where(
                    FormResponse.form_id == form_id,
                    col(FormResponse.deleted_at).is_(None),
                )
                .group_by(FormResponse.form_version_id)
            )
        ).all()
    )
    return [
        FormVersionSummary.model_validate(
            {**_version_fields(v), "response_count": counts.get(v.id, 0)}
        )
        for v in versions
    ]


def _version_fields(version: FormVersion) -> dict[str, Any]:
    return {
        "id": version.id,
        "form_id": version.form_id,
        "version_number": version.version_number,
        "published_at": version.published_at,
        "published_by": version.published_by,
        "created_at": version.created_at,
        "updated_at": version.updated_at,
    }


async def read_version(session: AsyncSession, version: FormVersion) -> FormVersionRead:
    """A version with each question's definition."""
    assert version.id is not None
    definitions = await _definitions(session, [version.id])
    count = (
        await session.exec(
            select(func.count()).where(
                FormResponse.form_version_id == version.id,
                col(FormResponse.deleted_at).is_(None),
            )
        )
    ).one()
    sections = [
        FormSectionRead(
            key=section.key,
            title=section.title,
            description=section.description,
            show_when=section.show_when,
            questions=[
                FormQuestionRead(
                    key=question.key,
                    required=question.required,
                    help=question.help,
                    definition=FormQuestionDefinition.model_validate(
                        definitions[question.property_id], from_attributes=True
                    ),
                )
                for question in section.questions
                if question.property_id in definitions
            ],
        )
        for section in sections_of(version)
    ]
    return FormVersionRead(
        **_version_fields(version), response_count=count, sections=sections
    )


async def draft_of(session: AsyncSession, form_id: int) -> FormVersion | None:
    """The form's draft, where the reader may read it."""
    return (
        await session.exec(
            select(FormVersion).where(
                FormVersion.form_id == form_id,
                col(FormVersion.published_at).is_(None),
            )
        )
    ).one_or_none()


async def start_draft(
    session: AsyncSession, form: Form, from_version: FormVersion | None
) -> FormVersion:
    """A new draft, copying ``from_version`` (the current version when not
    given, or nothing before the first Publish): its sections, and a new
    definition for each question, keeping each question's key. A draft the
    form already has is replaced."""
    assert form.id is not None
    existing = await draft_of(session, form.id)
    if existing is not None:
        await session.delete(existing)
        await session.flush()
    if from_version is None:
        current = (await current_versions(session, [form.id])).get(form.id)
        if current is not None:
            from_version = await get_version(session, form.id, current[0])
    draft = FormVersion(form_id=form.id, questions=[])
    session.add(draft)
    await session.flush()
    if from_version is None:
        return draft
    assert from_version.id is not None
    definitions = await _definitions(session, [from_version.id])
    sections = sections_of(from_version)
    copies: dict[int, MetadataDefinition] = {}
    for section in sections:
        for question in section.questions:
            source = definitions.get(question.property_id)
            if source is None:
                continue
            copy = _question_definition(
                draft,
                name=source.name,
                type=source.type,
                position=source.position,
                color=source.color,
                options=source.options,
                currency=source.currency,
                counter=source.counter,
            )
            session.add(copy)
            copies[question.property_id] = copy
    await session.flush()
    draft.questions = [
        section.model_copy(
            update={
                "questions": [
                    q.model_copy(update={"property_id": copies[q.property_id].id})
                    for q in section.questions
                    if q.property_id in copies
                ]
            }
        ).model_dump(mode="json")
        for section in sections
    ]
    session.add(draft)
    return draft


def _question_definition(draft: FormVersion, **fields: Any) -> MetadataDefinition:
    return MetadataDefinition(form_version_id=draft.id, initiative_id=None, **fields)


async def save_draft(
    session: AsyncSession, form: Form, update: FormDraftUpdate
) -> FormVersion:
    """Write the whole draft as the builder holds it: each question's
    definition made or changed by its key, the ones it no longer asks
    removed, and its sections stored."""
    assert form.id is not None
    draft = await draft_of(session, form.id) or await start_draft(session, form, None)
    assert draft.id is not None
    held = {
        question.key: question.property_id
        for section in sections_of(draft)
        for question in section.questions
    }
    definitions = await _definitions(session, [draft.id])
    asked: dict[str, MetadataDefinition] = {}
    position = 0.0
    for section in update.sections:
        for question in section.questions:
            spec = question.definition
            if spec.type in _NOT_ASKED or (
                # A file answer is one of the form's initiative's files, and a
                # community form has no initiative to keep one in.
                spec.type is MetadataType.file and form.initiative_id is None
            ):
                raise refusal(FormMessages.QUESTION_TYPE_INVALID)
            fields = spec.model_dump(exclude={"position"}, mode="json")
            defn = definitions.get(held.get(question.key, -1))
            if defn is None:
                defn = _question_definition(draft, position=position, **fields)
            else:
                for name, value in fields.items():
                    setattr(defn, name, value)
                defn.position = position
                defn.updated_at = datetime.now(UTC)
            session.add(defn)
            asked[question.key] = defn
            position += 1
    _check_shown_on(update, asked)
    gone = [
        property_id
        for key, property_id in held.items()
        if key not in asked and property_id in definitions
    ]
    if gone:
        await session.exec(
            delete(MetadataDefinition).where(col(MetadataDefinition.id).in_(gone))
        )
    await session.flush()
    draft.questions = [
        FormSection(
            key=section.key,
            title=section.title,
            description=section.description,
            show_when=section.show_when,
            questions=[
                FormQuestion(
                    key=q.key,
                    property_id=asked[q.key].id,  # type: ignore[arg-type]
                    required=q.required,
                    help=q.help,
                )
                for q in section.questions
            ],
        ).model_dump(mode="json")
        for section in update.sections
    ]
    draft.updated_at = datetime.now(UTC)
    session.add(draft)
    return draft


def _check_shown_on(
    update: FormDraftUpdate, asked: dict[str, MetadataDefinition]
) -> None:
    """A section shown on an answer names a choice question, and options it
    offers."""
    for section in update.sections:
        show = section.show_when
        if show is None:
            continue
        defn = asked.get(show.question)
        offered = (
            {option.get("value") for option in (defn.options or [])} if defn else set()
        )
        if (
            defn is None
            or defn.type not in _CHOICES
            or not set(show.options) <= offered
        ):
            raise refusal(FormMessages.SHOW_WHEN_INVALID)


async def discard_draft(session: AsyncSession, form: Form) -> None:
    assert form.id is not None
    draft = await draft_of(session, form.id)
    if draft is not None:
        await session.delete(draft)


async def publish(
    session: AsyncSession, form: Form, *, user_id: int, ask_again: bool
) -> FormVersion:
    """Give the draft the next number, stamp it, and make it current. Asking
    again makes responses to earlier versions stop counting."""
    assert form.id is not None
    draft = await draft_of(session, form.id)
    if draft is None:
        raise refusal(FormMessages.NO_DRAFT, status.HTTP_409_CONFLICT)
    if not any(section.questions for section in sections_of(draft)):
        raise refusal(FormMessages.EMPTY_DRAFT)
    highest = (
        await session.exec(
            select(func.max(FormVersion.version_number)).where(
                FormVersion.form_id == form.id
            )
        )
    ).one()
    number = (highest or 0) + 1
    now = datetime.now(UTC)
    draft.version_number = number
    draft.published_at = now
    draft.published_by = user_id
    draft.updated_at = now
    session.add(draft)
    if ask_again and highest:
        form.counts_from_version = number
    form.updated_at = now
    session.add(form)
    return draft


# ---------------------------------------------------------------------------
# Responses
# ---------------------------------------------------------------------------


async def load_response(
    session: AsyncSession, response_id: int, *, populate_existing: bool = False
) -> FormResponse | None:
    """One response the reader may read, with its form as authorizing it
    reads it: their own, or any for whoever may write the form."""
    statement = (
        select(FormResponse)
        .where(FormResponse.id == response_id)
        .options(with_tool(FormResponse.form))
        .execution_options(populate_existing=populate_existing)
    )
    return (await session.exec(statement)).one_or_none()


def _shown(section: FormSection, answers: dict[str, Any]) -> bool:
    show = section.show_when
    if show is None:
        return True
    given = answers.get(show.question)
    picked = set(given) if isinstance(given, list) else {given}
    return bool(picked & set(show.options))


def _empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value is False


async def require_answered(
    session: AsyncSession, response: FormResponse, version: FormVersion
) -> None:
    """Refuse a submit while a required question of a section the answers
    show is empty."""
    assert response.id is not None
    summaries = (
        await metadata_service.summaries_by_id(
            session, "form_response", [response.id], answers=True
        )
    ).get(response.id, [])
    by_property = {summary.property_id: summary.value for summary in summaries}
    sections = sections_of(version)
    answers = {
        question.key: by_property.get(question.property_id)
        for section in sections
        for question in section.questions
    }
    for section in sections:
        if not _shown(section, answers):
            continue
        for question in section.questions:
            if question.required and _empty(answers.get(question.key)):
                raise refusal(FormMessages.REQUIRED_UNANSWERED)


def subject_of(response: FormResponse) -> FormSubject | None:
    """What a response is about, as the API carries it."""
    if response.subject_kind is None or response.subject_id is None:
        return None
    return FormSubject(kind=response.subject_kind, id=response.subject_id)


async def resolve_subject(
    session: AsyncSession, form: Form, subject: FormSubject | None
) -> FormSubject | None:
    """What a new response is about: nothing for a form answered once per
    person; otherwise the item it names, which the respondent must be able to
    read, or the initiative whose join form this is."""
    if subject is None or form.answers_per is FormAnswersPer.person:
        return None
    if subject.kind == "initiative":
        joins = (
            await session.exec(
                select(Initiative.id).where(
                    Initiative.id == subject.id, Initiative.join_form_id == form.id
                )
            )
        ).first()
        if joins is None:
            raise refusal(FormMessages.SUBJECT_INVALID)
        return subject
    if subject.kind not in CONTENT_KINDS or subject.kind in _NOT_SUBJECTS:
        raise refusal(FormMessages.SUBJECT_INVALID)
    readable = (
        await session.exec(
            select(
                func.entity_access(
                    subject.kind, subject.id, False, False, standing_arg()
                )
            )
        )
    ).one()
    if not readable:
        raise refusal(FormMessages.SUBJECT_INVALID)
    return subject


async def require_unanswered(
    session: AsyncSession,
    form: Form,
    version: FormVersion,
    user_id: int,
    subject: FormSubject | None,
) -> None:
    """Refuse a second response to this version from one person about the
    same thing, where the form takes one from each. Held for the rest of the
    transaction, so a second request waits for the first's response."""
    if not form.one_per_person:
        return
    about = f"{subject.kind}:{subject.id}" if subject else ""
    await advisory_lock(
        session,
        LockNamespace.FORM_RESPONSE,
        f"{routed_guild_id(session)}:{version.id}:{user_id}:{about}",
    )
    held = (
        await session.exec(
            select(FormResponse.id).where(
                FormResponse.form_version_id == version.id,
                FormResponse.respondent_id == user_id,
                col(FormResponse.subject_kind).is_not_distinct_from(
                    subject.kind if subject else None
                ),
                col(FormResponse.subject_id).is_not_distinct_from(
                    subject.id if subject else None
                ),
                col(FormResponse.deleted_at).is_(None),
            )
        )
    ).first()
    if held is not None:
        raise refusal(FormMessages.ALREADY_ANSWERED, status.HTTP_409_CONFLICT)


async def counting_response(
    session: AsyncSession,
    form: Form,
    user_id: int,
    subject: FormSubject | None,
) -> FormResponse | None:
    """``user_id``'s newest submitted response to ``form`` that still counts,
    about ``subject``; on a form answered once per person, any of theirs,
    whatever it is about."""
    about = (
        ()
        if form.answers_per is FormAnswersPer.person
        else (
            col(FormResponse.subject_kind).is_not_distinct_from(
                subject.kind if subject else None
            ),
            col(FormResponse.subject_id).is_not_distinct_from(
                subject.id if subject else None
            ),
        )
    )
    return (
        await session.exec(
            select(FormResponse)
            .join(FormVersion, col(FormVersion.id) == FormResponse.form_version_id)
            .where(
                FormResponse.form_id == form.id,
                FormResponse.respondent_id == user_id,
                col(FormResponse.submitted_at).is_not(None),
                col(FormResponse.deleted_at).is_(None),
                col(FormVersion.version_number) >= form.counts_from_version,
                *about,
            )
            .order_by(col(FormResponse.created_at).desc())
        )
    ).first()


async def join_form(session: AsyncSession, form_id: int | None) -> Form | None:
    """The join form an initiative asks, or the community's entry form, when
    there is one to answer: one the reader can open, published and not
    archived. A form that takes no answers, or is out of the reader's reach,
    asks nothing."""
    if form_id is None:
        return None
    form = await get_form(session, form_id)
    if form is None or form.archived_at is not None:
        return None
    return form if await current_versions(session, [form_id]) else None


async def join_response(
    session: AsyncSession, initiative: Initiative, user_id: int
) -> int | None:
    """The response ``user_id`` joins ``initiative`` with: their own,
    submitted and counting, about the initiative unless the form is answered
    once per person. ``None`` when it asks no form; refused when it asks one
    they have not answered."""
    form = await join_form(session, initiative.join_form_id)
    if form is None:
        return None
    assert initiative.id is not None
    response = await counting_response(
        session, form, user_id, FormSubject(kind="initiative", id=initiative.id)
    )
    if response is None:
        raise refusal(FormMessages.JOIN_FORM_UNANSWERED, status.HTTP_409_CONFLICT)
    return response.id


async def require_join_form(
    session: AsyncSession, form_id: int, *, auto_join: bool
) -> None:
    """Refuse setting ``form_id`` as a join form unless it is a community form
    the person setting it can open, published and not archived, on an
    initiative that does not auto-join."""
    if auto_join:
        raise refusal(FormMessages.AUTO_JOIN_WITH_FORM, status.HTTP_400_BAD_REQUEST)
    form = await join_form(session, form_id)
    if form is None or form.initiative_id is not None:
        raise refusal(FormMessages.JOIN_FORM_INVALID)


async def forms_needed_by(
    session: AsyncSession, kind: str, entity_id: int
) -> list[Form]:
    """The forms ``(kind, entity_id)`` depends on that are there to answer:
    the far ends of its live ``depends_on`` edges the reader can open,
    published and not archived."""
    edge = EntityRelationship
    return list(
        (
            await session.exec(
                select(Form)
                .join(edge, col(edge.target_id) == Form.id)
                .where(
                    edge.source_type == kind,
                    edge.source_id == entity_id,
                    edge.target_type == Tool.form.value,
                    edge.relationship_type == RelationshipType.depends_on.value,
                    col(edge.removed_at).is_(None),
                    col(Form.archived_at).is_(None),
                    exists().where(
                        FormVersion.form_id == Form.id,
                        col(FormVersion.published_at).is_not(None),
                    ),
                )
                .order_by(Form.id)
            )
        ).all()
    )


async def require_answered_before_rsvp(
    session: AsyncSession, event_ids: Sequence[int], user_id: int
) -> None:
    """Refuse going to, or maybe going to, an event that depends on a form
    until ``user_id`` has answered it: about the event that needs it (an
    occurrence, or the series it is part of), or once, as the form's
    **Answers** setting says. The refusal names the form and that event. Only
    a form holds an answer back; anything else an event depends on shows as a
    blocker and asks nothing."""
    for event_id in dict.fromkeys(event_ids):
        subject = FormSubject(kind="calendar_event", id=event_id)
        for form in await forms_needed_by(session, "calendar_event", event_id):
            if await counting_response(session, form, user_id, subject) is None:
                raise CodedError(
                    FormMessages.REQUIRED_TO_RSVP,
                    status.HTTP_409_CONFLICT,
                    params={"form_id": form.id, "subject_id": event_id},
                )


def require_editable(form: Form, response: FormResponse) -> None:
    """Refuse a change to a submitted response unless the form lets people
    edit after submitting; a writer's Reopen sends it back otherwise."""
    if response.submitted_at is not None and not form.edit_after_submit:
        raise refusal(FormMessages.SUBMITTED, status.HTTP_409_CONFLICT)


async def write_answers(
    session: AsyncSession,
    response: FormResponse,
    form: Form,
    answers: Sequence[PropertyValueInput],
    removed: Sequence[int],
) -> None:
    """Write the answers named and take away the ones ``removed`` names,
    leaving the rest: each held to the response's own version."""
    if not answers and not removed:
        return
    await metadata_service.write_values(
        session,
        response,
        answers,
        initiative_id=form.initiative_id,
        removed=removed,
        form_version_id=response.form_version_id,
    )


async def read_responses(
    session: AsyncSession, form: Form, responses: Sequence[FormResponse]
) -> list[FormResponseRead]:
    """Responses with their answers and properties, and whether each still
    counts."""
    ids = [r.id for r in responses if r.id is not None]
    answers = await metadata_service.summaries_by_id(
        session, "form_response", ids, answers=True
    )
    properties = await metadata_service.summaries_by_id(session, "form_response", ids)
    await tags_service.annotate_tags(session, responses)
    numbers = dict(
        (
            await session.exec(
                select(FormVersion.id, FormVersion.version_number).where(
                    col(FormVersion.id).in_({r.form_version_id for r in responses})
                )
            )
        ).all()
    )
    return [
        FormResponseRead(
            id=r.id,  # type: ignore[arg-type]
            form_id=r.form_id,
            form_version_id=r.form_version_id,
            version_number=numbers.get(r.form_version_id),
            respondent_id=r.respondent_id,
            subject=subject_of(r),
            submitted_at=r.submitted_at,
            archived_at=r.archived_at,
            created_at=r.created_at,
            updated_at=r.updated_at,
            counts=(numbers.get(r.form_version_id) or 0) >= form.counts_from_version,
            answers=answers.get(r.id, []),  # type: ignore[arg-type]
            properties=properties.get(r.id, []),  # type: ignore[arg-type]
            tags=annotated_tags(r),
        )
        for r in responses
    ]


async def summarize(
    session: AsyncSession, version: FormVersion
) -> tuple[int, list[tuple[FormQuestion, int, dict[str, int]]]]:
    """How the version's questions were answered across the submitted
    responses the reader can read: answers per question, and per option for a
    choice or checkbox question."""
    assert version.id is not None
    responses = select(FormResponse.id).where(
        FormResponse.form_version_id == version.id,
        col(FormResponse.submitted_at).is_not(None),
        col(FormResponse.deleted_at).is_(None),
    )
    total = (
        await session.exec(select(func.count()).select_from(responses.subquery()))
    ).one()
    definitions = await _definitions(session, [version.id])
    values = (
        await session.exec(
            select(MetadataValue).where(
                MetadataValue.entity_type == "form_response",
                col(MetadataValue.entity_id).in_(responses),
                col(MetadataValue.property_id).in_(list(definitions)),
            )
        )
    ).all()
    answered: dict[int, int] = defaultdict(int)
    options: dict[int, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for value in values:
        defn = definitions[value.property_id]
        answered[value.property_id] += 1
        if defn.type is MetadataType.checkbox:
            options[value.property_id][str(bool(value.value_boolean)).lower()] += 1
        elif defn.type is MetadataType.select and value.value_text is not None:
            options[value.property_id][value.value_text] += 1
        elif defn.type is MetadataType.multi_select:
            for picked in value.value_json or []:
                options[value.property_id][str(picked)] += 1
        elif defn.type is MetadataType.scale and value.value_number is not None:
            options[value.property_id][str(int(value.value_number))] += 1
    summary = [
        (
            question,
            answered[question.property_id],
            dict(options[question.property_id])
            if definitions[question.property_id].type in _COUNTED
            else {},
        )
        for section in sections_of(version)
        for question in section.questions
        if question.property_id in definitions
    ]
    return total, summary
