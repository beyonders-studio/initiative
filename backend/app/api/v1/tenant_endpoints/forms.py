"""Form endpoints — the forms tool.

Each form is its own item with its own sharing, as a contact is: creation is
gated at the initiative level (forms_enabled + create_forms), and everything
after flows from the form's resource grants. Reading a form is filling it in
and seeing your own responses; writing it is changing it and seeing everyone's.

A form with no initiative is one of the **community's forms**, held by the
community forms plug-in's install, and made by holders of the
``community_forms`` surface: what people fill in on the way into an initiative
or the community, or to ask a team they are not in for something.

Its questions are built in a draft, which Publish numbers and makes current. A
published version never changes. A response answers the current version; the
policies narrow who reads one to its respondent and the form's writers, and
who writes its answers to its respondent.
"""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy import func
from sqlmodel import col, select

from app.api import resource_access
from app.api.actor_route import ActorRoute
from app.api.deps import (
    ActorContext,
    ActorSessionDep,
    ActorUserDep,
    plugin_scope,
)
from app.api.refusals import (
    refuses,
)
from app.core.messages import (
    CommonMessages,
    FolderMessages,
    FormMessages,
    GuildMessages,
    InitiativeMessages,
    KindMessages,
    PluginMessages,
    PropertyMessages,
    SharingMessages,
    TagMessages,
)
from app.core.tools import Tool
from app.db.query import build_paginated_response
from app.models.platform.user import User
from app.models.tenant.form import Form, FormResponse
from app.schemas.tenant.form import (
    FormAnswerSummary,
    FormCreate,
    FormDraftStart,
    FormDraftUpdate,
    FormOptionCount,
    FormPublish,
    FormQuestionAnswers,
    FormRead,
    FormResponseList,
    FormResponseRead,
    FormResponseWrite,
    FormUpdate,
    FormVersionList,
    FormVersionRead,
)
from app.schemas.tenant.tool import serialize_tool
from app.services.tenant import folders as folders_service
from app.services.tenant import forms as forms_service
from app.services.tenant import metadata as metadata_service
from app.services.tenant import ownership as ownership_service
from app.services.tenant import tags as tags_service

router = APIRouter(route_class=ActorRoute)
#: One response by its own id, as a wiki's pages are read and changed.
responses_router = APIRouter(route_class=ActorRoute)

#: The routes an installed plug-in may call, under the forms scopes.
FormsRead = Annotated[ActorContext, Depends(plugin_scope("forms:read"))]
FormsWrite = Annotated[ActorContext, Depends(plugin_scope("forms:write"))]


@router.get(
    "/{form_id}",
    response_model=FormRead,
    responses=refuses(
        {
            403: [KindMessages.NO_ACCESS, KindMessages.TOOL_NOT_ENABLED],
            404: [KindMessages.NOT_FOUND],
        }
    ),
)
async def read_form(
    form_id: int,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FormsRead,
) -> FormRead:
    """One form."""
    form = await resource_access.load_authorized(
        session, Tool.form, form_id, current_user, guild_context, hydrated=True
    )
    return await _serialize(session, form, guild_context)


@router.post(
    "",
    response_model=FormRead,
    status_code=status.HTTP_201_CREATED,
    responses=refuses(
        {
            400: [
                PropertyMessages.INVALID_VALUE_FOR_TYPE,
                PropertyMessages.OPTION_NOT_IN_DEFINITION,
                TagMessages.INVALID_TAG_IDS,
            ],
            403: [
                FormMessages.PLUGIN_INITIATIVE_REQUIRED,
                GuildMessages.COMMUNITY_ADMIN_REQUIRED,
                KindMessages.COMMUNITY_PLUGIN_REQUIRED,
                KindMessages.CREATE_PERMISSION_REQUIRED,
                KindMessages.TOOL_NOT_ENABLED,
                PluginMessages.SHARING_NOT_AVAILABLE,
                PropertyMessages.SIGNER_ONLY,
            ],
            404: [
                FolderMessages.NOT_FOUND,
                InitiativeMessages.NOT_FOUND,
                KindMessages.NOT_FOUND,
                PropertyMessages.DEFINITION_NOT_FOUND,
            ],
            422: [
                CommonMessages.PERSON_CANNOT_READ,
                CommonMessages.RESERVED_SIGIL_IN_NAME,
                KindMessages.GRANTEE_LACKS_ACCESS,
                PluginMessages.REFERENCE_UNKNOWN,
                SharingMessages.PLUGIN_INSTALL_GRANT_NOT_SET_HERE,
            ],
        }
    ),
)
async def create_form(
    form_in: FormCreate,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FormsWrite,
) -> FormRead:
    """Create a form, with an empty draft for its first questions.

    In an initiative it takes that initiative's forms switched on and the
    ``create_forms`` permission, or an administrator, and whoever makes it owns it.

    With ``initiative_id`` omitted it is one of the community's forms: it takes the
    community forms plug-in, which owns it, and the ``community_forms`` permission.
    """
    resource_access.refuse_plugin_sharing(guild_context, form_in, "grants")
    initiative_id = form_in.initiative_id
    holder: int | None = None
    if initiative_id is None:
        holder = await forms_service.community_holder(session, guild_context)
    else:
        await resource_access.prepare_create(
            session, Tool.form, initiative_id, current_user, guild_context
        )

    form = Form(
        initiative_id=initiative_id,
        **form_in.model_dump(
            include={
                "name",
                "description",
                "one_per_person",
                "edit_after_submit",
                "answers_per",
            }
        ),
    )
    session.add(form)
    await session.flush()

    if holder is None or current_user is None:
        await resource_access.grant_initial_sharing(
            session,
            guild_context,
            Tool.form,
            user=current_user,
            resource_id=form.id,
            initiative_id=initiative_id,
            payload=form_in,
            grants=form_in.grants,
        )
    else:
        await ownership_service.give_to_install(
            session,
            Tool.form,
            form,
            install_id=holder,
            guild_id=guild_context.guild_id,
            grants=form_in.grants,
            actor_user_id=current_user.id,
        )
    if form_in.tag_ids:
        await tags_service.set_entity_tags(
            session,
            tags_service.TOOL_TAG_LINKS[Tool.form],
            guild_id=guild_context.guild_id,
            entity_id=form.id,
            tag_ids=form_in.tag_ids,
        )
    await metadata_service.write_on_create(session, form, form_in.properties)
    await folders_service.write_on_create(session, form, form_in.folder_id)
    await forms_service.start_draft(session, form, None)
    await session.commit()
    return await read_after_write(session, form.id, current_user, guild_context)


@router.patch(
    "/{form_id}",
    response_model=FormRead,
    responses=refuses(
        {
            403: [
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [KindMessages.NOT_FOUND],
            422: [
                CommonMessages.FIELD_CANNOT_BE_NULL,
                CommonMessages.RESERVED_SIGIL_IN_NAME,
                PluginMessages.REFERENCE_UNKNOWN,
            ],
        }
    ),
)
async def update_form(
    form_id: int,
    form_in: FormUpdate,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FormsWrite,
) -> FormRead:
    """Change a form's name, introduction or how it takes its answers."""
    form = await resource_access.load_authorized(
        session, Tool.form, form_id, current_user, guild_context, access="write"
    )
    await forms_service.update_form(
        session, form, form_in, user=current_user, context=guild_context
    )
    await session.commit()
    return await read_after_write(session, form_id, current_user, guild_context)


# ---------------------------------------------------------------------------
# Versions
# ---------------------------------------------------------------------------


@router.get(
    "/{form_id}/versions",
    response_model=FormVersionList,
    responses=refuses(
        {
            403: [KindMessages.NO_ACCESS, KindMessages.TOOL_NOT_ENABLED],
            404: [KindMessages.NOT_FOUND],
        }
    ),
)
async def list_form_versions(
    form_id: int,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FormsRead,
) -> FormVersionList:
    """Every published version, newest first, with who published it and
    when; the draft above them for whoever may write the form."""
    await resource_access.load_authorized(
        session, Tool.form, form_id, current_user, guild_context
    )
    return FormVersionList(items=await forms_service.versions_of(session, form_id))


@router.get(
    "/{form_id}/versions/{version_id}",
    response_model=FormVersionRead,
    responses=refuses(
        {
            403: [KindMessages.NO_ACCESS, KindMessages.TOOL_NOT_ENABLED],
            404: [FormMessages.VERSION_NOT_FOUND, KindMessages.NOT_FOUND],
        }
    ),
)
async def read_form_version(
    form_id: int,
    version_id: int,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FormsRead,
) -> FormVersionRead:
    """One version's questions, as they were asked."""
    await resource_access.load_authorized(
        session, Tool.form, form_id, current_user, guild_context
    )
    version = await forms_service.get_version(session, form_id, version_id)
    return await forms_service.read_version(session, version)


@router.post(
    "/{form_id}/draft",
    response_model=FormVersionRead,
    responses=refuses(
        {
            403: [
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [FormMessages.VERSION_NOT_FOUND, KindMessages.NOT_FOUND],
            422: [FormMessages.VERSION_NOT_PUBLISHED],
        }
    ),
)
async def start_form_draft(
    form_id: int,
    start: FormDraftStart,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FormsWrite,
) -> FormVersionRead:
    """Start the draft from a published version, in place of any draft the
    form has: "Edit from this version"."""
    form = await resource_access.load_authorized(
        session, Tool.form, form_id, current_user, guild_context, access="write"
    )
    source = await forms_service.get_version(session, form_id, start.from_version_id)
    if source.published_at is None:
        raise forms_service.refusal(FormMessages.VERSION_NOT_PUBLISHED)
    draft = await forms_service.start_draft(session, form, source)
    draft_id = draft.id
    await session.commit()
    return await _read_version(session, form_id, draft_id)


@router.put(
    "/{form_id}/draft",
    response_model=FormVersionRead,
    responses=refuses(
        {
            403: [
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [FormMessages.VERSION_NOT_FOUND, KindMessages.NOT_FOUND],
            422: [
                FormMessages.DUPLICATE_KEY,
                FormMessages.QUESTION_TYPE_INVALID,
                FormMessages.SHOW_WHEN_INVALID,
                FormMessages.TOO_MANY_QUESTIONS,
                PluginMessages.REFERENCE_UNKNOWN,
                PropertyMessages.COUNTER_MIN_GREATER_THAN_MAX,
                PropertyMessages.CURRENCY_REQUIRED,
                PropertyMessages.DUPLICATE_OPTION_VALUE,
                PropertyMessages.OPTIONS_REQUIRED,
            ],
        }
    ),
)
async def save_form_draft(
    form_id: int,
    draft_in: FormDraftUpdate,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FormsWrite,
) -> FormVersionRead:
    """Save the draft whole, as the builder holds it. The first edit after a
    publish starts the draft from the current version."""
    form = await resource_access.load_authorized(
        session, Tool.form, form_id, current_user, guild_context, access="write"
    )
    draft = await forms_service.save_draft(session, form, draft_in)
    draft_id = draft.id
    await session.commit()
    return await _read_version(session, form_id, draft_id)


@router.delete(
    "/{form_id}/draft",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refuses(
        {
            403: [
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [KindMessages.NOT_FOUND],
        }
    ),
)
async def discard_form_draft(
    form_id: int,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FormsWrite,
) -> Response:
    """Throw the draft away; the current version is untouched."""
    form = await resource_access.load_authorized(
        session, Tool.form, form_id, current_user, guild_context, access="write"
    )
    await forms_service.discard_draft(session, form)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{form_id}/publish",
    response_model=FormVersionRead,
    responses=refuses(
        {
            403: [
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [FormMessages.VERSION_NOT_FOUND, KindMessages.NOT_FOUND],
            409: [FormMessages.NO_DRAFT],
            422: [FormMessages.EMPTY_DRAFT],
        }
    ),
)
async def publish_form(
    form_id: int,
    publish: FormPublish,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FormsWrite,
) -> FormVersionRead:
    """Number the draft and make it the version people fill in. With
    ``ask_again``, responses to earlier versions stop counting."""
    form = await resource_access.load_authorized(
        session, Tool.form, form_id, current_user, guild_context, access="write"
    )
    version = await forms_service.publish(
        session,
        form,
        user_id=guild_context.user_id,
        ask_again=publish.ask_again,
    )
    version_id = version.id
    await session.commit()
    return await _read_version(session, form_id, version_id)


async def _read_version(
    session: ActorSessionDep, form_id: int, version_id: int | None
) -> FormVersionRead:
    assert version_id is not None
    version = await forms_service.get_version(session, form_id, version_id)
    return await forms_service.read_version(session, version)


# ---------------------------------------------------------------------------
# Responses
# ---------------------------------------------------------------------------


@router.get(
    "/{form_id}/responses",
    response_model=FormResponseList,
    responses=refuses(
        {
            403: [KindMessages.NO_ACCESS, KindMessages.TOOL_NOT_ENABLED],
            404: [KindMessages.NOT_FOUND],
        }
    ),
)
async def list_form_responses(
    form_id: int,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FormsRead,
    version_id: int | None = Query(
        default=None, description="Only answers to this version."
    ),
    mine: bool = Query(default=False, description="Only the reader's own."),
    subject_kind: str | None = Query(
        default=None, max_length=32, description="Only those about this kind."
    ),
    subject_id: int | None = Query(
        default=None, description="Only those about this one, of ``subject_kind``."
    ),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
) -> FormResponseList:
    """Responses the reader can read, newest first: every one for whoever may
    write the form, their own and those about what they read otherwise.
    ``version_id`` narrows to one version's, ``mine`` to the reader's own,
    and ``subject_kind`` with ``subject_id`` to those about one item (what
    the item page's form part shows)."""
    await resource_access.load_authorized(
        session, Tool.form, form_id, current_user, guild_context
    )
    conditions = [
        FormResponse.form_id == form_id,
        col(FormResponse.deleted_at).is_(None),
    ]
    if version_id is not None:
        conditions.append(FormResponse.form_version_id == version_id)
    if mine:
        conditions.append(FormResponse.respondent_id == guild_context.user_id)
    if subject_kind is not None:
        conditions.append(FormResponse.subject_kind == subject_kind)
    if subject_id is not None:
        conditions.append(FormResponse.subject_id == subject_id)
    total = (
        await session.exec(
            select(func.count()).select_from(FormResponse).where(*conditions)
        )
    ).one()
    rows = (
        await session.exec(
            select(FormResponse)
            .where(*conditions)
            .order_by(col(FormResponse.created_at).desc(), col(FormResponse.id).desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()
    items = await forms_service.read_responses(session, rows)
    return FormResponseList(**build_paginated_response(items, total, page, page_size))


@router.post(
    "/{form_id}/responses",
    response_model=FormResponseRead,
    status_code=status.HTTP_201_CREATED,
    responses=refuses(
        {
            400: [
                PropertyMessages.INVALID_VALUE_FOR_TYPE,
                PropertyMessages.OPTION_NOT_IN_DEFINITION,
            ],
            403: [
                FormMessages.RESPONDENT_ONLY,
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                PropertyMessages.SIGNER_ONLY,
            ],
            404: [KindMessages.NOT_FOUND, PropertyMessages.DEFINITION_NOT_FOUND],
            409: [FormMessages.ALREADY_ANSWERED, FormMessages.NOT_PUBLISHED],
            422: [
                CommonMessages.PERSON_CANNOT_READ,
                FormMessages.REQUIRED_UNANSWERED,
                FormMessages.SUBJECT_INVALID,
            ],
        }
    ),
)
async def create_form_response(
    form_id: int,
    response_in: FormResponseWrite,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FormsWrite,
) -> FormResponseRead:
    """Answer the form's current version, as the person writing. A draft
    saves whatever is filled in; ``submit`` is refused while a required
    question is empty."""
    form = await resource_access.load_authorized(
        session, Tool.form, form_id, current_user, guild_context
    )
    user_id = guild_context.user_id
    if user_id is None:
        raise forms_service.refusal(
            FormMessages.RESPONDENT_ONLY, status.HTTP_403_FORBIDDEN
        )
    version = await forms_service.current_version(session, form)
    subject = await forms_service.resolve_subject(session, form, response_in.subject)
    await forms_service.require_unanswered(session, form, version, user_id, subject)
    response = FormResponse(
        form_id=form_id,
        form_version_id=version.id,
        respondent_id=user_id,
        subject_kind=subject.kind if subject else None,
        subject_id=subject.id if subject else None,
    )
    session.add(response)
    await session.flush()
    await forms_service.write_answers(
        session, response, form, response_in.answers, response_in.removed
    )
    if response_in.submit:
        await session.flush()
        await forms_service.settle_answers(session, response, form, version)
        response.submitted_at = datetime.now(UTC)
        session.add(response)
    response_id = response.id
    await session.commit()
    return await _read_response(session, response_id)


@responses_router.get(
    "/form-responses/{response_id}",
    response_model=FormResponseRead,
    responses=refuses(
        {403: [KindMessages.TOOL_NOT_ENABLED], 404: [KindMessages.NOT_FOUND]}
    ),
)
async def read_form_response(
    response_id: int,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FormsRead,
) -> FormResponseRead:
    """One response by its own id, which is all a link to it, a mention or a
    stored notification names."""
    return await _read_response(session, response_id)


@responses_router.patch(
    "/form-responses/{response_id}",
    response_model=FormResponseRead,
    responses=refuses(
        {
            400: [
                PropertyMessages.INVALID_VALUE_FOR_TYPE,
                PropertyMessages.OPTION_NOT_IN_DEFINITION,
                TagMessages.INVALID_TAG_IDS,
            ],
            403: [
                FormMessages.RESPONDENT_ONLY,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
                PropertyMessages.SIGNER_ONLY,
            ],
            404: [
                FormMessages.VERSION_NOT_FOUND,
                KindMessages.NOT_FOUND,
                PropertyMessages.DEFINITION_NOT_FOUND,
            ],
            409: [FormMessages.SUBMITTED],
            422: [CommonMessages.PERSON_CANNOT_READ, FormMessages.REQUIRED_UNANSWERED],
        }
    ),
)
async def update_form_response(
    response_id: int,
    response_in: FormResponseWrite,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FormsWrite,
) -> FormResponseRead:
    """Change your own answers, held to the version they answered: the
    answers named, and the ones ``removed`` names taken away. ``submit``
    sends a draft, refused while a required question is empty. A submitted
    response changes only on a form that lets people edit after submitting,
    or once a writer sends it back. What it is about never changes.

    ``tag_ids`` alone is the form's writers' to send, on anyone's response."""
    response = await resource_access.load_child(session, FormResponse, response_id)
    await forms_service.update_response(
        session, response, response_in, user=current_user, context=guild_context
    )
    await session.commit()
    return await _read_response(session, response_id)


@responses_router.post(
    "/form-responses/{response_id}/reopen",
    response_model=FormResponseRead,
    responses=refuses(
        {
            403: [KindMessages.TOOL_NOT_ENABLED, KindMessages.WRITE_ACCESS_REQUIRED],
            404: [KindMessages.NOT_FOUND],
            409: [FormMessages.NOT_SUBMITTED],
        }
    ),
)
async def reopen_form_response(
    response_id: int,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FormsWrite,
) -> FormResponseRead:
    """Send a submitted response back to its respondent as a draft, to
    correct it. Needs write on the form."""
    response = await resource_access.load_child(
        session, FormResponse, response_id, access="write"
    )
    if response.submitted_at is None:
        raise forms_service.refusal(
            FormMessages.NOT_SUBMITTED, status.HTTP_409_CONFLICT
        )
    response.submitted_at = None
    response.updated_at = datetime.now(UTC)
    session.add(response)
    await session.commit()
    return await _read_response(session, response_id)


@router.get(
    "/{form_id}/summary",
    response_model=FormAnswerSummary,
    responses=refuses(
        {
            403: [
                KindMessages.NO_ACCESS,
                KindMessages.TOOL_NOT_ENABLED,
                KindMessages.WRITE_ACCESS_REQUIRED,
            ],
            404: [FormMessages.VERSION_NOT_FOUND, KindMessages.NOT_FOUND],
            409: [CommonMessages.CONTENT_IS_FROZEN, FormMessages.NOT_PUBLISHED],
        }
    ),
)
async def summarize_form(
    form_id: int,
    session: ActorSessionDep,
    current_user: ActorUserDep,
    guild_context: FormsRead,
    version_id: int | None = Query(
        default=None, description="Only answers to this version."
    ),
) -> FormAnswerSummary:
    """How a version was answered across the submitted responses: the current
    version unless ``version_id`` names another. Needs write on the form."""
    form = await resource_access.load_authorized(
        session, Tool.form, form_id, current_user, guild_context, access="write"
    )
    version = (
        await forms_service.get_version(session, form_id, version_id)
        if version_id is not None
        else await forms_service.current_version(session, form)
    )
    total, questions = await forms_service.summarize(session, version)
    assert version.id is not None
    return FormAnswerSummary(
        form_version_id=version.id,
        responses=total,
        questions=[
            FormQuestionAnswers(
                key=question.key,
                property_id=question.property_id,
                answered=answered,
                options=None
                if options is None
                else [
                    FormOptionCount(value=value, count=count)
                    for value, count in options.items()
                ],
            )
            for question, answered, options in questions
        ],
    )


async def _read_response(
    session: ActorSessionDep, response_id: int | None
) -> FormResponseRead:
    """A response as its own route reads it, and as a write answers once it
    is committed."""
    assert response_id is not None
    response = await resource_access.load_child(session, FormResponse, response_id)
    (read,) = await forms_service.read_responses(session, [response])
    return read


async def read_after_write(
    session: ActorSessionDep,
    form_id: int,
    user: User | None,
    guild_context: ActorContext,
) -> FormRead:
    """The form a write answers with: re-read after the commit, serialized
    with what this reader sees of it.

    Registered in ``tool_lists.TOOL_LISTS`` so the shared sharing route
    (``tool_grants.py``) answers in this tool's own shape.
    """
    form = await forms_service.get_form_hydrated(
        session, form_id, populate_existing=True
    )
    if form is None:
        raise Tool.form.not_found()
    return await _serialize(session, form, guild_context)


async def _serialize(
    session: ActorSessionDep, form: Form, guild_context: ActorContext
) -> FormRead:
    """A form loaded with its tags and properties, with what this reader sees
    of it."""
    assert form.id is not None
    fields = await forms_service.reader_fields(session, [form], guild_context.user_id)
    return serialize_tool(
        FormRead,
        form,
        user_id=guild_context.user_id,
        context=guild_context,
        **fields[form.id],
    )
