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
from sqlalchemy import Integer, Text, and_, delete, exists, func, or_, union_all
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
from app.db.blocking import asks, counting, open_expr
from app.db.guild_standing import ActorContext, InstallContext
from app.db.query import ids_in
from app.db.session import routed_guild_id
from app.models.platform.user import User
from app.models.tenant.form import Form, FormAnswersPer, FormResponse, FormVersion
from app.models.tenant.initiative import Initiative
from app.models.tenant.property import (
    CHOICE_TYPES,
    PropertyDefinition,
    PropertyType,
    PropertyValue,
)
from app.models.tenant.relationship import EntityRelationship
from app.models.tenant.resource_grant import ResourceGrant
from app.schemas.tenant.form import (
    FormDraftUpdate,
    FormQuestion,
    FormQuestionDefinition,
    FormQuestionRead,
    FormResponseBrief,
    FormResponseRead,
    FormResponseWrite,
    FormSection,
    FormSectionRead,
    FormSubject,
    FormUpdate,
    FormVersionRead,
    FormVersionSummary,
)
from app.schemas.tenant.property import PropertyValueInput
from app.schemas.tenant.tag import annotated_tags
from app.services.permissions import with_tool
from app.services.tenant import guild_plugins as guild_plugins_service
from app.services.tenant import properties as properties_service
from app.services.tenant import tags as tags_service

#: What a response is never about: a form, or another response.
_NOT_SUBJECTS = frozenset({Tool.form.value, "form_response"})

#: The question types the summary counts per option.
_COUNTED = frozenset(
    {
        PropertyType.select,
        PropertyType.multi_select,
        PropertyType.checkbox,
        PropertyType.scale,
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
        undefer(Form.folder_id),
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
        await properties_service.annotate_properties(session, [form])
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
            ids_in(col(FormVersion.form_id), ids),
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
            ids_in(col(FormVersion.form_id), ids),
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
            ids_in(col(FormResponse.form_id), ids),
            col(FormResponse.deleted_at).is_(None),
        )
        .group_by(FormResponse.form_id)
    )
    return dict(rows.all())


async def own_responses(
    session: AsyncSession, user_id: int | None, form_ids: Sequence[int]
) -> dict[int, FormResponse]:
    """The reader's own newest response to each form whose version still
    counts: their answer, or the draft of one."""
    if user_id is None or not form_ids:
        return {}
    rows = await session.exec(
        select(FormResponse)
        .join(Form, col(Form.id) == FormResponse.form_id)
        .join(FormVersion, col(FormVersion.id) == FormResponse.form_version_id)
        .where(
            ids_in(col(FormResponse.form_id), form_ids),
            FormResponse.respondent_id == user_id,
            col(FormResponse.deleted_at).is_(None),
            col(FormVersion.version_number) >= Form.counts_from_version,
        )
        .ext(distinct_on(FormResponse.form_id))
        .order_by(
            FormResponse.form_id,
            col(FormResponse.created_at).desc(),
            col(FormResponse.id).desc(),
        )
    )
    return {response.form_id: response for response in rows.all()}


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
    own = await own_responses(session, user_id, ids)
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


async def current_version_or_none(
    session: AsyncSession, form_id: int
) -> FormVersion | None:
    """The form's published version with the highest number, if it has one."""
    return (
        await session.exec(
            select(FormVersion)
            .where(
                FormVersion.form_id == form_id,
                col(FormVersion.published_at).is_not(None),
            )
            .order_by(col(FormVersion.version_number).desc())
            .limit(1)
        )
    ).first()


async def current_version(session: AsyncSession, form: Form) -> FormVersion:
    """The version a response answers now; refused before the first Publish."""
    assert form.id is not None
    version = await current_version_or_none(session, form.id)
    if version is None:
        raise refusal(FormMessages.NOT_PUBLISHED, status.HTTP_409_CONFLICT)
    return version


async def _definitions(
    session: AsyncSession, version_ids: Iterable[int]
) -> dict[int, PropertyDefinition]:
    ids = sorted(set(version_ids))
    if not ids:
        return {}
    rows = await session.exec(
        select(PropertyDefinition).where(
            ids_in(col(PropertyDefinition.form_version_id), ids)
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
        **_version_fields(version),
        response_count=count,
        sections=sections,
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
        from_version = await current_version_or_none(session, form.id)
    draft = FormVersion(form_id=form.id, questions=[])
    session.add(draft)
    await session.flush()
    if from_version is None:
        return draft
    assert from_version.id is not None
    definitions = await _definitions(session, [from_version.id])
    sections = sections_of(from_version)
    copies: dict[int, PropertyDefinition] = {}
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


def _question_definition(draft: FormVersion, **fields: Any) -> PropertyDefinition:
    return PropertyDefinition(form_version_id=draft.id, initiative_id=None, **fields)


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
    asked: dict[str, PropertyDefinition] = {}
    position = 0.0
    for section in update.sections:
        for question in section.questions:
            spec = question.definition
            # A file answer is one of the form's initiative's files, and a
            # community form has no initiative to keep one in.
            if spec.type is PropertyType.file and form.initiative_id is None:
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
            delete(PropertyDefinition).where(ids_in(col(PropertyDefinition.id), gone))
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
    update: FormDraftUpdate, asked: dict[str, PropertyDefinition]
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
            or defn.type not in CHOICE_TYPES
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


async def update_form(
    session: AsyncSession,
    form: Form,
    changes: FormUpdate,
    *,
    user: User | None,
    context: ActorContext,
) -> Form:
    """Write ``changes`` to ``form``: its name, introduction or how it takes
    its answers. The caller commits."""
    data = changes.model_dump(exclude_unset=True)
    if "description" in data:
        data["description"] = data["description"] or ""
    if data:
        for field, value in data.items():
            setattr(form, field, value)
        form.updated_at = datetime.now(UTC)
        session.add(form)
    return form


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


async def settle_answers(
    session: AsyncSession, response: FormResponse, form: Form, version: FormVersion
) -> None:
    """At submit: refuse while a required question of a section the answers
    show is empty, and take away the answers in sections they no longer show.
    A section shown on an answer in a hidden section is hidden with it."""
    assert response.id is not None
    summaries = (
        await properties_service.summaries_by_id(
            session, "form_response", [response.id], answers=True
        )
    ).get(response.id, [])
    by_property = {summary.property_id: summary.value for summary in summaries}
    answers: dict[str, Any] = {}
    hidden: list[int] = []
    for section in sections_of(version):
        shown = _shown(section, answers)
        for question in section.questions:
            value = by_property.get(question.property_id)
            if not shown:
                if question.property_id in by_property:
                    hidden.append(question.property_id)
                continue
            answers[question.key] = value
            if question.required and (
                properties_service.is_empty_value(value) or value is False
            ):
                raise refusal(FormMessages.REQUIRED_UNANSWERED)
    await write_answers(session, response, form, [], hidden)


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
    """``user_id``'s newest response that answers ``form``
    (:func:`app.db.blocking.counting`), about ``subject``; on a form answered
    once per person, any of theirs, whatever it is about."""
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
            .join(Form, col(Form.id) == FormResponse.form_id)
            .where(
                *counting(Form.__table__, FormResponse.__table__),  # type: ignore[arg-type]
                FormResponse.form_id == form.id,
                FormResponse.respondent_id == user_id,
                *about,
            )
            .order_by(col(FormResponse.created_at).desc())
        )
    ).first()


def everyone_reads(form_id: Any) -> Any:
    """Whether the form's sharing reaches every member of the community,
    which is what lets it ask anybody on the way in."""
    return exists().where(
        ResourceGrant.resource_type == Tool.form,
        ResourceGrant.resource_id == form_id,
        col(ResourceGrant.all_initiative_members).is_(True),
        col(ResourceGrant.plugin_install_id).is_(None),
    )


async def asking_form(session: AsyncSession, form_id: int | None) -> Form | None:
    """The form ``form_id`` names, when it asks the reader anything: one they
    can open that :func:`app.db.blocking.asks`."""
    if form_id is None:
        return None
    return (
        await session.exec(
            select(Form).where(Form.id == form_id, asks(Form.__table__))  # type: ignore[arg-type]
        )
    ).first()


async def require_askable(session: AsyncSession, form_id: int) -> None:
    """Refuse asking ``form_id`` on the way in (an initiative's join form, the
    community's entry form) unless it is a community form that asks something
    and that everyone in the community, and so whoever sets it, can open."""
    found = (
        await session.exec(
            select(Form.id).where(
                Form.id == form_id,
                col(Form.initiative_id).is_(None),
                asks(Form.__table__),  # type: ignore[arg-type]
                everyone_reads(Form.id),
            )
        )
    ).first()
    if found is None:
        raise refusal(FormMessages.ASKED_FORM_INVALID)


async def join_response(
    session: AsyncSession, initiative: Initiative, user_id: int
) -> int | None:
    """The response ``user_id`` joins ``initiative`` with: their own, that
    answers its join form, about the initiative unless the form is answered
    once per person. ``None`` when it asks no form; refused, naming the form,
    when it asks one they have not answered."""
    form = await asking_form(session, initiative.join_form_id)
    if form is None:
        return None
    assert initiative.id is not None
    response = await counting_response(
        session, form, user_id, FormSubject(kind="initiative", id=initiative.id)
    )
    if response is None:
        raise CodedError(
            FormMessages.JOIN_FORM_UNANSWERED,
            status.HTTP_409_CONFLICT,
            params={"form_id": form.id, "subject_id": initiative.id},
        )
    return response.id


async def require_answered_before_rsvp(
    session: AsyncSession, event_ids: Sequence[int]
) -> None:
    """Refuse going to, or maybe going to, an event that depends on a form
    until the reader has answered it, as the blockers read it
    (:func:`app.db.blocking.open_expr`): about the event that needs it (an
    occurrence, or the series it is part of), or once, as the form's
    **Answers** setting says. The refusal names the form and that event. Only
    a form holds an answer back; anything else an event depends on shows as a
    blocker and asks nothing."""
    ids = list(dict.fromkeys(event_ids))
    edge = EntityRelationship.__table__
    forms = Form.__table__
    near = (edge.c.source_type, edge.c.source_id)  # type: ignore[attr-defined]
    held = dict(
        (
            await session.exec(
                select(edge.c.source_id, func.min(forms.c.id))  # type: ignore[attr-defined]
                .select_from(edge.join(forms, forms.c.id == edge.c.target_id))  # type: ignore[attr-defined]
                .where(
                    edge.c.source_type == "calendar_event",  # type: ignore[attr-defined]
                    ids_in(edge.c.source_id, ids),  # type: ignore[attr-defined]
                    edge.c.target_type == Tool.form.value,  # type: ignore[attr-defined]
                    edge.c.relationship_type  # type: ignore[attr-defined]
                    == RelationshipType.depends_on.value,
                    edge.c.removed_at.is_(None),  # type: ignore[attr-defined]
                    open_expr(forms, near).is_(True),  # type: ignore[arg-type]
                )
                .group_by(edge.c.source_id)  # type: ignore[attr-defined]
            )
        ).all()
    )
    for event_id in ids:
        if event_id in held:
            raise CodedError(
                FormMessages.REQUIRED_TO_RSVP,
                status.HTTP_409_CONFLICT,
                params={"form_id": held[event_id], "subject_id": event_id},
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
    await properties_service.write_values(
        session,
        response,
        answers,
        initiative_id=form.initiative_id,
        removed=removed,
        form_version_id=response.form_version_id,
    )


async def update_response(
    session: AsyncSession,
    response: FormResponse,
    changes: FormResponseWrite,
    *,
    user: User | None,
    context: ActorContext,
) -> FormResponse:
    """Write ``changes`` to ``response``, which the caller commits: its
    respondent's answers, held to the version they answered, and the tags its
    form's writers send on anyone's."""
    # Imported here: the access module loads its rows through this one.
    from app.api import resource_access

    form = response.form
    answering = bool(changes.answers or changes.removed or changes.submit)
    if changes.tags is not None:
        resource_access.authorize(
            Tool.form, form, user, context=context, access="write"
        )
        await tags_service.set_entity_tags(
            session,
            tags_service.EXTRA_TAG_LINKS["form_response"],
            guild_id=context.guild_id,
            entity_id=response.id,
            tags=changes.tags,
        )
        if not answering:
            response.updated_at = datetime.now(UTC)
            session.add(response)
            return response
    if response.respondent_id != context.user_id:
        raise refusal(FormMessages.RESPONDENT_ONLY, status.HTTP_403_FORBIDDEN)
    require_editable(form, response)
    await write_answers(session, response, form, changes.answers, changes.removed)
    response.updated_at = datetime.now(UTC)
    # A submitted response stays complete through every edit after it.
    if changes.submit or response.submitted_at is not None:
        await session.flush()
        version = await get_version(session, response.form_id, response.form_version_id)
        await settle_answers(session, response, form, version)
        if response.submitted_at is None:
            response.submitted_at = datetime.now(UTC)
    session.add(response)
    return response


async def read_responses(
    session: AsyncSession, responses: Sequence[FormResponse]
) -> list[FormResponseRead]:
    """Responses with their answers and properties, and whether each still
    counts."""
    ids = [r.id for r in responses if r.id is not None]
    answers = await properties_service.summaries_by_id(
        session, "form_response", ids, answers=True
    )
    properties = await properties_service.summaries_by_id(session, "form_response", ids)
    await tags_service.annotate_tags(session, responses)
    versions = {
        version_id: (number, counts_from)
        for version_id, number, counts_from in (
            await session.exec(
                select(
                    FormVersion.id, FormVersion.version_number, Form.counts_from_version
                )
                .join(Form, col(Form.id) == FormVersion.form_id)
                .where(
                    ids_in(col(FormVersion.id), {r.form_version_id for r in responses})
                )
            )
        ).all()
    }

    def read(r: FormResponse) -> FormResponseRead:
        number, counts_from = versions.get(r.form_version_id, (None, 1))
        return FormResponseRead(
            id=r.id,  # type: ignore[arg-type]
            form_id=r.form_id,
            form_version_id=r.form_version_id,
            version_number=number,
            respondent_id=r.respondent_id,
            subject=subject_of(r),
            submitted_at=r.submitted_at,
            archived_at=r.archived_at,
            created_at=r.created_at,
            updated_at=r.updated_at,
            counts=(number or 0) >= counts_from,
            answers=answers.get(r.id, []),  # type: ignore[arg-type]
            properties=properties.get(r.id, []),  # type: ignore[arg-type]
            tags=annotated_tags(r),
        )

    return [read(r) for r in responses]


#: How the summary names an option a question of each counted type was
#: answered with; a multi-select's are its picks, one by one.
_OPTION = {
    PropertyType.select: PropertyValue.value_text,
    PropertyType.checkbox: func.cast(PropertyValue.value_boolean, Text),
    PropertyType.scale: func.cast(func.cast(PropertyValue.value_number, Integer), Text),
}


async def summarize(
    session: AsyncSession, version: FormVersion
) -> tuple[int, list[tuple[FormQuestion, int, dict[str, int] | None]]]:
    """How the version's questions were answered across the submitted
    responses the reader can read: answers per question, and per option for
    a choice, checkbox or scale question (``None`` for the rest)."""
    assert version.id is not None
    submitted = select(FormResponse.id).where(
        FormResponse.form_version_id == version.id,
        col(FormResponse.submitted_at).is_not(None),
        col(FormResponse.deleted_at).is_(None),
    )
    total = (
        await session.exec(select(func.count()).select_from(submitted.subquery()))
    ).one()
    definitions = await _definitions(session, [version.id])
    value = PropertyValue
    on = (
        value.entity_type == "form_response",
        col(value.entity_id).in_(submitted),
    )
    answered: dict[int, int] = {}
    if definitions:
        answered = dict(
            (
                await session.exec(
                    select(value.property_id, func.count())
                    .where(
                        *on,
                        or_(
                            *(
                                and_(
                                    value.property_id == defn.id,
                                    properties_service.value_present(defn.type),
                                )
                                for defn in definitions.values()
                            )
                        ),
                    )
                    .group_by(value.property_id)
                )
            ).all()
        )
    by_type: dict[PropertyType, list[int]] = defaultdict(list)
    for defn in definitions.values():
        by_type[defn.type].append(defn.id)  # type: ignore[arg-type]
    picks = [
        select(value.property_id, column.label("option")).where(
            *on, ids_in(col(value.property_id), by_type[kind]), column.is_not(None)
        )
        for kind, column in _OPTION.items()
        if by_type[kind]
    ]
    if by_type[PropertyType.multi_select]:
        picks.append(
            select(
                value.property_id,
                func.jsonb_array_elements_text(value.value_json).label("option"),
            ).where(
                *on, ids_in(col(value.property_id), by_type[PropertyType.multi_select])
            )
        )
    options: dict[int, dict[str, int]] = defaultdict(dict)
    if picks:
        each = union_all(*picks).subquery()
        for property_id, option, count in (
            await session.exec(
                select(each.c.property_id, each.c.option, func.count()).group_by(
                    each.c.property_id, each.c.option
                )
            )
        ).all():
            options[property_id][option] = count
    summary = [
        (
            question,
            answered.get(question.property_id, 0),
            options[question.property_id]
            if definitions[question.property_id].type in _COUNTED
            else None,
        )
        for section in sections_of(version)
        for question in section.questions
        if question.property_id in definitions
    ]
    return total, summary
