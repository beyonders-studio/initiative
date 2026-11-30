"""``initiative-form`` importer: the form, its published versions, and the
responses to them, with the tags and properties on the form and on each
response.

Each version is written as the builder writes one: a definition for each
question, owned by the version, and its sections naming them, then published
with the number and the date it carries. ``counts_from_version`` is kept as
it was, so the responses that no longer counted still do not.

A response is placed on its respondent by handle, through the people step's
answer, else a member of the target initiative with that handle; one whose
respondent nobody here answers to is left out and its handle reported. Its
answers are written onto its version's questions by key, each held to what
its question asks. A signature is not written: a signature is given by its
signer, as they sign, and an import signs for nobody. Nor is a file, which the
envelope does not carry.

What a response is about crosses as a ref. One about an initiative is about
the initiative the form is imported into; one about anything else is about
the row its ref became earlier in the same job (a backup writes an
initiative's projects and calendars before its forms), and about nothing when
the job did not write it.

Sharing does not cross, here or in any other envelope: the importer owns the
form it creates.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.references import REF_SEPARATOR
from app.core.tools import Tool, tool_envelope_type
from app.models.platform.user import User
from app.models.tenant._mixins import ActorKind
from app.models.tenant.form import Form, FormResponse, FormVersion
from app.models.tenant.initiative import Initiative, PermissionKey
from app.models.tenant.metadata import MetadataDefinition, MetadataType, MetadataValue
from app.schemas.tenant.form import FormQuestion, FormSection
from app.schemas.tenant.import_envelopes import (
    EnvelopePropertyValue,
    FormEnvelope,
    FormEnvelopeResponse,
)
from app.services.import_engine.common import (
    decode_property_value,
    handle_key,
    load_initiative_member_handles,
    parse_datetime,
)
from app.services.import_engine.context import ImportContext
from app.services.import_engine.contract import EnvelopeImportResult
from app.services.import_engine.importers._base import (
    NamesPeopleInPassing,
    PropertyRestore,
    TagRestore,
    grant_ownership,
    parse_envelope,
)
from app.services.import_engine.people import PeopleMap, bring_in_named, quoted_account
from app.services.tenant.named_people import Governing

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.schemas.tenant.backup_export import ManifestPerson

#: The kind a response's answers are values on.
_RESPONSE = "form_response"


class FormImporter(NamesPeopleInPassing):
    envelope_type = tool_envelope_type(Tool.form)
    permission = PermissionKey(Tool.form.create_permission)

    def validate(self, envelope: dict[str, Any]) -> BaseModel:
        return parse_envelope(FormEnvelope, envelope)

    def count(self, validated: BaseModel) -> int:
        env: FormEnvelope = validated  # ty: ignore[invalid-assignment] — validate() returned this model
        return 1 + len(env.versions) + len(env.responses)

    def people(self, validated: BaseModel) -> list[ManifestPerson]:
        """Everyone who answered, and everyone a person answer, a person
        property or a mention names: the people step says who each of them
        is here."""
        from app.schemas.tenant.backup_export import ManifestPerson

        env: FormEnvelope = validated  # ty: ignore[invalid-assignment] — validate() returned this model
        listed: dict[str, ManifestPerson] = {}
        for response in env.responses:
            if response.respondent_handle and response.respondent_handle.strip():
                listed.setdefault(
                    handle_key(response.respondent_handle),
                    ManifestPerson(
                        handle=response.respondent_handle.strip(),
                        name=response.respondent_name,
                        comment_count=0,
                    ),
                )
        for person in super().people(validated):
            listed.setdefault(handle_key(person.handle), person)
        return sorted(listed.values(), key=lambda p: p.handle.lower())

    async def apply(
        self,
        session: AsyncSession,
        *,
        envelope: BaseModel,
        target_initiative: Initiative,
        importer: User,
        context: ImportContext | None = None,
    ) -> EnvelopeImportResult:
        env: FormEnvelope = envelope  # ty: ignore[invalid-assignment] — validate() returned this model
        member_handles = await load_initiative_member_handles(
            session, initiative_id=target_initiative.id
        )
        form = new_form(env, initiative_id=target_initiative.id, importer=importer)
        session.add(form)
        await session.flush()
        await grant_ownership(
            session,
            tool=Tool.form,
            entity_id=form.id,
            target_initiative=target_initiative,
            importer=importer,
        )

        tags = TagRestore(session)
        await tags.attach(form, env.tags)
        props = PropertyRestore(
            session,
            initiative_id=target_initiative.id,
            context=context,
            member_handles=member_handles,
        )
        await props.attach(form, env.properties)
        written = await write_form_contents(
            session,
            form,
            env,
            importer=importer,
            member_handles=member_handles,
            context=context,
            tags=tags,
            props=props,
        )

        await session.flush()
        gone = await bring_in_named(
            session,
            Governing.of(Tool.form, form),
            initiative_id=target_initiative.id,
            sharing_carried=context is not None and context.sharing_carried,
        )
        named = {**props.named, **written.named}
        unmatched = (
            props.unmatched
            | written.unmatched
            | {named[user_id] for user_id in gone if user_id in named}
        )
        return EnvelopeImportResult(
            entity_id=form.id,
            entity_title=form.name,
            created={
                Tool.form.plural: 1,
                "versions": written.versions,
                "responses": written.responses,
                "tags": tags.created,
                "properties": props.created,
            },
            matched={"tags": tags.matched, "properties": props.matched},
            failed={"responses": written.left_out} if written.left_out else {},
            unmatched_handles=sorted(unmatched),
            warnings=[
                f"{name}:{count}"
                for name, count in (
                    ("signatures_left_out", written.signatures),
                    ("subjects_left_out", written.subjects_left_out),
                )
                if count
            ],
        )


def new_form(env: FormEnvelope, *, initiative_id: int | None, importer: User) -> Form:
    """The form an envelope describes, made by ``importer`` in
    ``initiative_id``, or in none for one of the community's own."""
    return Form(
        initiative_id=initiative_id,
        created_by=importer.id,
        created_by_kind=ActorKind.member,
        **env.model_dump(
            include={
                "name",
                "description",
                "one_per_person",
                "edit_after_submit",
                "answers_per",
                "counts_from_version",
            }
        ),
    )


@dataclass
class Written:
    """What :func:`write_form_contents` wrote, and what it left out."""

    versions: int = 0
    responses: int = 0
    #: Responses whose respondent nobody here answers to.
    left_out: int = 0
    #: Signature answers, which an import does not give.
    signatures: int = 0
    #: Responses restored about nothing: what they were about did not come
    #: over in this import.
    subjects_left_out: int = 0
    #: Handles that placed nobody: respondents and person answers.
    unmatched: set[str] = field(default_factory=set)
    #: Person answers placed, by account, with the handle that named them.
    named: dict[int, str] = field(default_factory=dict)


async def write_form_contents(
    session: AsyncSession,
    form: Form,
    env: FormEnvelope,
    *,
    importer: User,
    member_handles: dict[str, int],
    context: ImportContext | None,
    tags: TagRestore,
    props: PropertyRestore | None,
) -> Written:
    """Write ``env``'s versions and responses into ``form``, a persisted
    form, placing people through ``context``'s people map, else
    ``member_handles``. A form of the community's own has no initiative to
    hold properties, so its responses carry none (``props`` is ``None``)."""
    people = context.people if context is not None else PeopleMap()
    written = Written()
    asked_by_number: dict[int, tuple[FormVersion, dict[str, MetadataDefinition]]] = {}
    for version_env in env.versions:
        # Written as the draft first and published after, as the builder
        # publishes one: a published version takes no new questions.
        version = FormVersion(
            form_id=form.id,
            questions=[],
            created_by=importer.id,
            created_by_kind=ActorKind.member,
        )
        session.add(version)
        await session.flush()
        asked: dict[str, MetadataDefinition] = {}
        questions = [q for section in version_env.sections for q in section.questions]
        for position, question in enumerate(questions):
            definition = MetadataDefinition(
                form_version_id=version.id,
                initiative_id=None,
                position=position,
                type=question.definition.type,
                **question.definition.model_dump(
                    exclude={"position", "type"}, mode="json"
                ),
            )
            session.add(definition)
            asked[question.key] = definition
        await session.flush()
        version.questions = [
            FormSection(
                key=section.key,
                title=section.title,
                description=section.description,
                show_when=section.show_when,
                questions=[
                    FormQuestion(
                        key=q.key,
                        property_id=asked[q.key].id,
                        required=q.required,
                        help=q.help,
                    )
                    for q in section.questions
                ],
            ).model_dump(mode="json")
            for section in version_env.sections
        ]
        published = parse_datetime(version_env.published_at)
        version.version_number = version_env.version_number
        version.published_at = published or datetime.now(UTC)
        version.published_by = importer.id
        session.add(version)
        await session.flush()
        asked_by_number[version_env.version_number] = (version, asked)
        written.versions += 1

    for response_env in env.responses:
        version, asked = asked_by_number[response_env.version_number]
        respondent = quoted_account(
            response_env.respondent_handle,
            people=people,
            member_handles=member_handles,
        )
        if respondent is None:
            if response_env.respondent_handle:
                written.unmatched.add(response_env.respondent_handle)
            written.left_out += 1
            continue
        subject = _subject(response_env.subject_ref, form, context)
        if response_env.subject_ref and subject is None:
            written.subjects_left_out += 1
        response = FormResponse(
            form_id=form.id,
            form_version_id=version.id,
            respondent_id=respondent,
            subject_kind=subject[0] if subject is not None else None,
            subject_id=subject[1] if subject is not None else None,
            submitted_at=parse_datetime(response_env.submitted_at),
            created_by=respondent,
            created_by_kind=ActorKind.member,
            **_stamps(response_env),
        )
        session.add(response)
        await session.flush()
        for key, value in response_env.answers.items():
            definition = asked.get(key)
            if definition is None:
                continue
            if definition.type is MetadataType.signature:
                written.signatures += 1
                continue
            columns = _answer_columns(value, definition, member_handles, people)
            if columns is None:
                if (
                    definition.type is MetadataType.user_reference
                    and value.value_handle
                ):
                    written.unmatched.add(value.value_handle)
                continue
            if (user_id := columns.get("value_user_id")) is not None:
                written.named.setdefault(user_id, value.value_handle or "")
            session.add(
                MetadataValue(
                    entity_type=_RESPONSE,
                    entity_id=response.id,
                    property_id=definition.id,
                    **columns,
                )
            )
        # Written now, while the import that wrote them still says so.
        await session.flush()
        await tags.attach(response, response_env.tags)
        if props is not None:
            await props.attach(response, response_env.properties)
        if context is not None:
            # A sealed response takes no writes, so it is sealed last.
            context.archive_later(
                _RESPONSE, response.id, parse_datetime(response_env.archived_at)
            )
        written.responses += 1
    return written


def _answer_columns(
    value: EnvelopePropertyValue,
    definition: MetadataDefinition,
    member_handles: dict[str, int],
    people: PeopleMap,
) -> dict[str, Any] | None:
    """An answer's typed columns under the question it answers, or ``None``
    for one the question cannot hold: of another type, a choice it does not
    offer, a person nobody here answers to, or a file."""
    if value.property_type is not definition.type:
        return None
    columns = decode_property_value(value, member_handles, people=people)
    if columns is None:
        return None
    offered = {option.get("value") for option in definition.options or ()}
    if definition.type is MetadataType.select:
        return columns if columns["value_text"] in offered else None
    if definition.type is MetadataType.multi_select:
        picked = columns["value_json"]
        if not isinstance(picked, list) or not all(
            isinstance(each, str) and each in offered for each in picked
        ):
            return None
    return columns


def _subject(
    ref: str | None, form: Form, context: ImportContext | None
) -> tuple[str, int] | None:
    """What a response is about here: for an initiative, the form's own; for
    anything else, the row its ref became earlier in this job. ``None`` when
    it names nothing the job wrote."""
    if not ref:
        return None
    if ref.partition(REF_SEPARATOR)[0] == "initiative":
        return ("initiative", form.initiative_id) if form.initiative_id else None
    endpoint = context.links.lookup(ref) if context is not None else None
    if endpoint is None:
        return None
    return str(getattr(endpoint.kind, "value", endpoint.kind)), endpoint.id


def _stamps(response_env: FormEnvelopeResponse) -> dict[str, datetime]:
    """The response's own times, where the envelope carried readable ones.
    Absent leaves the model's default: the moment of the import."""
    stamps: dict[str, datetime] = {}
    for name, raw in (
        ("created_at", response_env.created_at),
        ("updated_at", response_env.updated_at),
    ):
        if (parsed := parse_datetime(raw)) is not None:
            stamps[name] = parsed
    return stamps
