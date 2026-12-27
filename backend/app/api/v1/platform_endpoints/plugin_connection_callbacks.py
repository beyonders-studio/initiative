"""Where a vendor returns a person during a plug-in connection's flow.

Two addresses an operator registers with each vendor client, the same for
every plug-in on this deployment:

* ``GET /plugin-connections/callback`` — the OAuth redirect: ``state`` and
  ``code`` (or ``error``).
* ``GET /plugin-connections/setup`` — an installation-style vendor's return from
  its install page: ``state``, ``installation_id`` and ``setup_action``.

Two more finish a flow an app began, which the callback hands back to the app
rather than finishing in a browser the app holds no session in:

* ``POST /plugin-connections/finish`` — the app redeems its handback, signed in
  as the person who started the flow, with the PKCE verifier behind the
  challenge it began with.
* ``GET /plugin-connections/handback`` — the handback address itself. The app
  catches it before any browser loads it, so a browser that does load it spends
  the handback.

And two take the person's pick when the plug-in answered several accounts:

* ``GET /plugin-connections/choices`` — the accounts' labels, for the landing
  page a browser was sent to with the sealed flow (an app is given them by
  ``finish``).
* ``POST /plugin-connections/choose`` — the account picked, by its position.

What they act on is named by ``state``, which Initiative sealed when the flow
started (:mod:`app.services.tenant.connection_flow_state`). Each also reads the
person from Initiative's own session cookie, checked as every signed-in request
is (an active account, a live session), and goes on only when that person is
the one who started the flow; a community connection also needs them to still
hold its seat. The work runs on the system engine routed into the community the
state names. Each answers with a redirect: onward to the vendor, or to the
landing page with how the flow ended.

``finish``, ``choices`` and ``choose`` are part of the OpenAPI document: a
vendor or a browser sends the rest.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import RedirectResponse

from app.api.deps import (
    CREDENTIAL_SESSION,
    CurrentUser,
    SessionDep,
    get_current_active_user,
    get_current_user,
    require_first_party_session,
)
from app.api.refusals import refuses
from app.core.identify import presented_credential
from app.core.messages import (
    GuildPluginMessages,
    PluginDataMessages,
    PluginServiceMessages,
)
from app.core.rate_limit import limiter
from app.schemas.platform.plugin_service import (
    PluginConnectionChoose,
    PluginConnectionFinish,
    PluginConnectionFinished,
)
from app.services.tenant import plugin_connection_flows as flows_service
from app.services.tenant.connection_flow_state import (
    MAX_CHOICE_LENGTH,
    PluginConnectionOutcome,
)

router = APIRouter(include_in_schema=False)
#: The app's own call, which is part of the API.
app_router = APIRouter()


async def signed_in_person(request: Request, session: SessionDep) -> int | None:
    """The person signed in to Initiative in this browser, or ``None``.

    Read from the session cookie alone, and held to what every signed-in
    request is: a valid session for an active account.
    """
    presented = presented_credential(request)
    if presented is None or presented.bearer:
        return None
    try:
        user = await get_current_user(request, session)
        user = await get_current_active_user(request, session, user)
    except HTTPException:
        return None
    if getattr(request.state, "credential", None) != CREDENTIAL_SESSION:
        return None
    return user.id


SignedInDep = Annotated[int | None, Depends(signed_in_person)]


def _redirect(url: str) -> RedirectResponse:
    response = RedirectResponse(url, status_code=303)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@router.get("/setup")
@limiter.limit("30/minute")
async def connection_setup(
    request: Request,
    signed_in: SignedInDep,
    state: str | None = Query(default=None, max_length=4096),
    installation_id: str | None = Query(default=None, max_length=64),
    setup_action: str | None = Query(default=None, max_length=32),
) -> RedirectResponse:
    """The vendor's install page is done: go on to authorize, or say the
    install is waiting on somebody's approval."""
    return _redirect(
        await flows_service.complete_setup(
            state_token=state,
            installation_id=installation_id,
            setup_action=setup_action,
            signed_in=signed_in,
        )
    )


@router.get("/callback")
@limiter.limit("30/minute")
async def connection_callback(
    request: Request,
    signed_in: SignedInDep,
    state: str | None = Query(default=None, max_length=4096),
    code: str | None = Query(default=None, max_length=2048),
    error: str | None = Query(default=None, max_length=200),
) -> RedirectResponse:
    """The vendor's answer to the authorization request: exchange the code,
    store the connection, and land the person on how it went."""
    return _redirect(
        await flows_service.complete_callback(
            state_token=state, code=code, error=error, signed_in=signed_in
        )
    )


@router.get("/handback")
@limiter.limit("30/minute")
async def connection_handback(
    request: Request,
    code: str | None = Query(default=None, max_length=4096),
    outcome: str | None = Query(default=None, max_length=32),
) -> RedirectResponse:
    """A browser loaded the handback of a flow an app began: spend it, and say
    the flow finishes only in the app."""
    return _redirect(await flows_service.spend_handback(code=code, outcome=outcome))


@app_router.post(
    "/finish",
    response_model=PluginConnectionFinished,
    responses=refuses(
        {
            404: [PluginServiceMessages.NOT_FOUND],
            409: [
                GuildPluginMessages.CONNECTION_SETTING_EMPTY,
                GuildPluginMessages.CONNECTION_VENDOR_NOT_CONFIGURED,
            ],
            502: [PluginDataMessages.RESPONSE_TOO_LARGE],
        }
    ),
)
@limiter.limit("30/minute")
async def finish_plugin_connection(
    request: Request,
    payload: PluginConnectionFinish,
    current_user: CurrentUser,
    _first_party: Annotated[str, Depends(require_first_party_session)],
) -> PluginConnectionFinished:
    """Finish a connection the app began, from the handback the vendor's return
    was turned into, or say where it goes on. Only the person who started it,
    in their own session, with the verifier behind the app's challenge,
    finishes it; any answer spends the handback."""
    return _finished(
        await flows_service.finish_in_app(
            code=payload.code,
            code_verifier=payload.code_verifier,
            user_id=current_user.id,
        )
    )


@app_router.get(
    "/choices",
    response_model=PluginConnectionFinished,
)
@limiter.limit("30/minute")
async def read_plugin_connection_choices(
    request: Request,
    current_user: CurrentUser,
    _first_party: Annotated[str, Depends(require_first_party_session)],
    choice: str = Query(max_length=MAX_CHOICE_LENGTH),
) -> PluginConnectionFinished:
    """The accounts a flow is waiting for its person to pick from, for the
    person who started it."""
    return _finished(
        await flows_service.pending_choice(choice=choice, signed_in=current_user.id)
    )


@app_router.post(
    "/choose",
    response_model=PluginConnectionFinished,
    responses=refuses({404: [PluginServiceMessages.NOT_FOUND]}),
)
@limiter.limit("30/minute")
async def choose_plugin_connection(
    request: Request,
    payload: PluginConnectionChoose,
    current_user: CurrentUser,
    _first_party: Annotated[str, Depends(require_first_party_session)],
) -> PluginConnectionFinished:
    """Connect the account the person picked, as the flow connects a single
    one, and say how it ended."""
    return _finished(
        await flows_service.choose(
            choice=payload.choice,
            position=payload.position,
            signed_in=current_user.id,
        )
    )


def _finished(finished: flows_service.Finished) -> PluginConnectionFinished:
    return PluginConnectionFinished(
        outcome=PluginConnectionOutcome(finished.outcome),
        choice=finished.choice,
        labels=list(finished.labels),
        connect_url=finished.connect_url,
    )
