"""Form source adapter: the envelope (json) every tool writes, or a
spreadsheet of the form's responses (csv, xlsx), one file per form.

A form is what it says and what each published version asked, so the
envelope carries its published versions whole, each question with its
definition, since a question is a property its version owns, and the
responses to them: each names its version by number, its respondent by handle,
what it is about by ref, and each answer by its question's ``key``, in the
flat encoding a property value takes. The draft stays behind, as an unfinished page does, and so do the
form's sharing and its links, as every tool's do.

The spreadsheet is one row per response: who gave it, the version it
answered, when it was submitted and where it stands, then one column per
question any version asked, by the question's key, headed by the question as
it was last asked. An answer reads as its type shows it.

Access rule: READ on the form (exporting is a formatted read), enforced by
the ``ToolExportAdapter.fetch`` seam at both count and build time, under the
caller's RLS session. The responses are those the caller may read, which for
anyone who may not change the form is their own.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import func
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.references import format_ref
from app.core.tools import Tool
from app.core.user_display import handle_of
from app.db.query import ids_in
from app.models.platform.user import User
from app.models.platform.user_profile_view import MemberProfile
from app.models.tenant.form import Form, FormResponse, FormVersion
from app.models.tenant.property import PropertyDefinition
from app.schemas.tenant.form import FormQuestionDraft, FormSectionDraft
from app.schemas.tenant.import_envelopes import (
    FormEnvelopeResponse,
    FormEnvelopeVersion,
)
from app.schemas.tenant.property import PropertyDefinitionBase, PropertySummary
from app.services.export import values
from app.services.export.adapters._common import (
    BuildContext,
    ToolExportAdapter,
    envelope_key,
    export_stem,
)
from app.services.export.contract import RenderItem
from app.services.export.envelope import envelope, record
from app.services.export.i18n import et, export_locale
from app.services.export.property_values import property_export_dict
from app.services.permissions import EXPORT_ACCESS
from app.services.tenant import properties as properties_service
from app.services.tenant import tags as tags_service
from app.services.tenant.forms import sections_of


@dataclass(frozen=True)
class LoadedForm:
    """A form and what its export writes: its published versions in number
    order, each question's definition by id, and the responses the exporter
    may read, with their answers and who gave them. It answers to the form's
    ``id``, ``initiative_id`` and ``name``, which an export reads off every
    tool's row."""

    form: Form
    versions: list[FormVersion]
    definitions: dict[int, PropertyDefinition]
    responses: list[FormResponse]
    answers: dict[int, list[PropertySummary]]
    #: Each respondent's handle and the name they set here, by user id. A
    #: respondent who has left the community is not in it.
    respondents: dict[int, tuple[str, str | None]]

    @property
    def id(self) -> int | None:
        return self.form.id

    @property
    def initiative_id(self) -> int | None:
        return self.form.initiative_id

    @property
    def name(self) -> str:
        return self.form.name

    def question_keys(self) -> dict[int, str]:
        """Each question's key, by the id of its definition in any version."""
        return {
            question.property_id: question.key
            for version in self.versions
            for section in sections_of(version)
            for question in section.questions
        }


class FormAdapter(ToolExportAdapter):
    tool = Tool.form

    async def fetch(
        self,
        session: AsyncSession,
        user: User,
        guild_id: int,
        form_id: int,
        /,
        *,
        access: str = EXPORT_ACCESS,
    ) -> LoadedForm:
        """The form, authorized as every tool's row is, and what its export
        writes beside it."""
        form = await super().fetch(session, user, guild_id, form_id, access=access)
        return await _load(session, form)

    async def count(
        self,
        session: AsyncSession,
        *,
        user: User,
        guild_id: int,
        params: dict,
        format: str,
    ) -> int:
        """What :meth:`rows` answers for each selected form, counted rather
        than loaded: every one authorized, as the build fetches each, then
        their responses counted in one query."""
        selection = self.selection(params)
        for form_id in selection:
            await super().fetch(session, user, guild_id, form_id)
        kept = await self.narrow(
            session, user, self.filters_of(params.get("filters")), selection
        )
        responses = dict(
            (
                await session.exec(
                    select(FormResponse.form_id, func.count())
                    .where(
                        ids_in(col(FormResponse.form_id), kept),
                        col(FormResponse.deleted_at).is_(None),
                    )
                    .group_by(col(FormResponse.form_id))
                )
            ).all()
        )
        return sum(responses.get(form_id) or 1 for form_id in kept)

    def rows(self, loaded: LoadedForm, /) -> int:
        # A form's size is its responses, not the single row naming it.
        return len(loaded.responses) or 1

    def item(self, loaded: LoadedForm, ctx: BuildContext, /) -> RenderItem:
        """The envelope, or a spreadsheet of the responses."""
        if ctx.format == "json":
            return RenderItem(
                key=envelope_key(Tool.form, loaded.name, ctx.date),
                data=envelope(Tool.form, loaded.form, **_contents(loaded)),
            )
        return RenderItem(
            key=export_stem(loaded.name, ctx.date),
            data=_table(
                loaded,
                export_locale(ctx.user),
                getattr(ctx.now.tzinfo, "key", None),
            ),
        )


async def _load(session: AsyncSession, form: Form) -> LoadedForm:
    versions = list(
        (
            await session.exec(
                select(FormVersion)
                .where(
                    FormVersion.form_id == form.id,
                    col(FormVersion.published_at).is_not(None),
                )
                .order_by(col(FormVersion.version_number))
            )
        ).all()
    )
    definitions = (
        {
            definition.id: definition
            for definition in await session.exec(
                select(PropertyDefinition).where(
                    ids_in(
                        col(PropertyDefinition.form_version_id),
                        [version.id for version in versions],
                    )
                )
            )
            if definition.id is not None
        }
        if versions
        else {}
    )
    responses = list(
        (
            await session.exec(
                select(FormResponse)
                .where(
                    FormResponse.form_id == form.id,
                    col(FormResponse.deleted_at).is_(None),
                )
                .order_by(col(FormResponse.created_at), col(FormResponse.id))
            )
        ).all()
    )
    await tags_service.annotate_tags(session, responses)
    await properties_service.annotate_properties(session, responses)
    answers = await properties_service.summaries_by_id(
        session, "form_response", [r.id for r in responses], answers=True
    )
    respondents = (
        {
            profile.id: (handle_of(profile), profile.display_name)
            for profile in await session.exec(
                select(MemberProfile).where(
                    ids_in(col(MemberProfile.id), {r.respondent_id for r in responses})
                )
            )
        }
        if responses
        else {}
    )
    return LoadedForm(form, versions, definitions, responses, answers, respondents)


def _sections(
    version: FormVersion, definitions: dict[int, PropertyDefinition]
) -> list[dict[str, Any]]:
    """A version's sections as the builder saves a draft: each question with
    what it asks written in full."""
    return [
        FormSectionDraft(
            key=section.key,
            title=section.title,
            description=section.description,
            show_when=section.show_when,
            questions=[
                FormQuestionDraft(
                    key=question.key,
                    required=question.required,
                    help=question.help,
                    definition=PropertyDefinitionBase.model_validate(
                        definitions[question.property_id], from_attributes=True
                    ),
                )
                for question in section.questions
                if question.property_id in definitions
            ],
        ).model_dump(mode="json")
        for section in sections_of(version)
    ]


def _contents(loaded: LoadedForm) -> dict[str, Any]:
    """What the envelope carries that the form's row does not hold: its
    versions and the responses to them."""
    numbers = {version.id: version.version_number for version in loaded.versions}
    keys = loaded.question_keys()

    def response_record(response: FormResponse) -> dict[str, Any]:
        handle, name = loaded.respondents.get(response.respondent_id, (None, None))
        kind, subject_id = response.subject_kind, response.subject_id
        return record(
            FormEnvelopeResponse,
            response,
            version_number=numbers[response.form_version_id],
            respondent_handle=handle,
            respondent_name=name,
            subject_ref=(
                format_ref(kind, subject_id)
                if kind is not None and subject_id is not None
                else None
            ),
            answers={
                keys[summary.property_id]: property_export_dict(summary)
                for summary in loaded.answers.get(response.id, [])
                if summary.property_id in keys
            },
        )

    return {
        "versions": [
            record(
                FormEnvelopeVersion,
                version,
                sections=_sections(version, loaded.definitions),
            )
            for version in loaded.versions
        ],
        "responses": [
            response_record(response)
            for response in loaded.responses
            if response.form_version_id in numbers
        ],
    }


def _state(response: FormResponse, form: Form, number: int | None) -> str:
    """Where a response stands: sealed, still a draft, answering a version
    people are no longer asked to have answered, or submitted."""
    if response.archived_at is not None:
        return "archived"
    if response.submitted_at is None:
        return "draft"
    if (number or 0) < form.counts_from_version:
        return "superseded"
    return "submitted"


def _table(loaded: LoadedForm, locale: str, tz: str | None) -> dict[str, Any]:
    numbers = {version.id: version.version_number for version in loaded.versions}
    keys = loaded.question_keys()
    # Every question any version asked, headed as it was last asked: the
    # newest version's in its order, then those only earlier versions asked.
    headings: dict[str, str] = {}
    for version in reversed(loaded.versions):
        for section in sections_of(version):
            for question in section.questions:
                definition = loaded.definitions.get(question.property_id)
                if definition is not None:
                    headings.setdefault(question.key, definition.name)
    answers = {
        response.id: {
            keys[summary.property_id]: summary
            for summary in loaded.answers.get(response.id, [])
            if summary.property_id in keys
        }
        for response in loaded.responses
    }
    former = et("fallback.formerMember", locale)
    columns = [
        values.Column(
            "respondent",
            et("forms.respondent", locale),
            lambda r: loaded.respondents.get(r.respondent_id, (former,))[0],
        ),
        values.Column(
            "version",
            et("forms.version", locale),
            lambda r: numbers.get(r.form_version_id),
        ),
        values.Column(
            "submitted_at",
            et("forms.submittedAt", locale),
            lambda r: values.moment(r.submitted_at, tz),
        ),
        values.Column(
            "state",
            et("forms.state", locale),
            lambda r: et(
                f"forms.states.{_state(r, loaded.form, numbers.get(r.form_version_id))}",
                locale,
            ),
        ),
        *(
            values.Column(
                f"question.{key}",
                heading,
                lambda r, key=key: values.property_value(
                    answers[r.id].get(key), locale, tz
                ),
            )
            for key, heading in headings.items()
        ),
    ]
    return {
        "title": loaded.name,
        "columns": values.head(columns),
        "rows": [values.cells(columns, response) for response in loaded.responses],
    }
