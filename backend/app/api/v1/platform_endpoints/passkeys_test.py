"""Registering, naming and removing a passkey — and signing in with one.

The ceremony arithmetic belongs to the library and is stood in for here: what
these cover is the surface around it — the password re-check, the challenge
that stands for exactly one ceremony, whose account a credential lands on, what
the account is told afterwards, and what a session opened by an assertion
records about how it was opened.
"""

import secrets
from unittest.mock import AsyncMock
from urllib.parse import urlsplit

import pytest
from httpx2 import AsyncClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession
from webauthn.helpers import bytes_to_base64url

from app.core.audit_events import AuditEventType
from app.core.email_i18n import email_t
from app.core.login_methods import LoginMethod
from app.core.security import (
    get_password_hash,
)
from app.models.platform.auth_challenge import AuthChallenge
from app.models.platform.auth_session import AuthSession
from app.models.platform.email_outbox import EmailOutboxItem
from app.models.platform.user import User, UserStatus
from app.models.platform.user_passkey import UserPasskey
from app.services import email as email_service
from app.services.auth import passkeys as passkey_service
from app.services.platform import email_outbox
from app.testing import (
    assertion_for,
    create_passkey,
    create_user,
    emitted,
    get_auth_headers,
    get_auth_token,
    registration_for,
    signed_in_headers,
    stub_assertion,
    stub_registration,
)

PASSWORD = "correct-horse-battery-staple"

BEGIN = "/api/v1/auth/passkeys/register/begin"
FINISH = "/api/v1/auth/passkeys/register/finish"


@pytest.fixture
def ceremony(monkeypatch):
    stub_registration(monkeypatch)


async def _account(session: AsyncSession, email: str) -> User:
    return await create_user(
        session,
        email=email,
        hashed_password=get_password_hash(PASSWORD),
        status=UserStatus.active,
        email_verified=True,
    )


async def _begin(client: AsyncClient, user: User, *, name: str = "Laptop") -> str:
    """Begin a registration and hand back the challenge the options carry."""
    response = await client.post(
        BEGIN,
        json={"current_password": PASSWORD, "name": name},
        headers=get_auth_headers(user),
    )
    assert response.status_code == 200, response.text
    return response.json()["options"]["challenge"]


async def _register(
    client: AsyncClient,
    user: User,
    *,
    name: str = "Laptop",
    credential_id: str = "credential-one",
) -> dict:
    challenge = await _begin(client, user, name=name)
    response = await client.post(
        FINISH,
        json={
            "credential": registration_for(challenge, credential_id=credential_id),
            "name": name,
        },
        headers=get_auth_headers(user),
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _seed(session: AsyncSession, user: User, count: int) -> None:
    for index in range(count):
        await passkey_service.store(
            session,
            user_id=user.id,
            registered=passkey_service.RegisteredCredential(
                credential_id=f"seeded-{user.id}-{index}".encode(),
                public_key=b"public-key-bytes",
                sign_count=0,
                aaguid=None,
                user_verified=True,
                backed_up=False,
                transports=["internal"],
            ),
            name=f"Key {index}",
        )
    await session.commit()


# ---------------------------------------------------------------------------
# What the account holds
# ---------------------------------------------------------------------------


async def test_the_list_says_what_it_would_take_and_reads_oldest_first(
    client: AsyncClient, session: AsyncSession, ceremony
):
    """An account provisioned through an identity provider has no password to
    re-check, so the form does not ask it for one."""
    user = await _account(session, "pk-empty@example.com")
    response = await client.get("/api/v1/auth/passkeys", headers=get_auth_headers(user))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["passkeys"] == []
    assert body["password_required"] is True
    assert body["limit"] == passkey_service.MAX_PASSKEYS_PER_USER
    assert body["site_supported"] is True
    assert body["offered"] is True

    await _register(client, user, name="First", credential_id="credential-one")
    await _register(client, user, name="Second", credential_id="credential-two")

    response = await client.get("/api/v1/auth/passkeys", headers=get_auth_headers(user))
    assert response.status_code == 200, response.text
    assert [row["name"] for row in response.json()["passkeys"]] == ["First", "Second"]

    provisioned = await create_user(
        session,
        email="pk-nopassword@example.com",
        hashed_password=None,
        status=UserStatus.active,
    )
    response = await client.get(
        "/api/v1/auth/passkeys", headers=get_auth_headers(provisioned)
    )
    assert response.status_code == 200, response.text
    assert response.json()["password_required"] is False


# ---------------------------------------------------------------------------
# Beginning
# ---------------------------------------------------------------------------


async def test_beginning_asks_for_the_password_a_plain_name_and_room_for_one(
    client: AsyncClient, session: AsyncSession
):
    """The same name rule the finish route holds is applied before a ceremony
    is begun, so nothing is issued for a name that will not be stored. A plain
    name begins one: its options name this deployment, ask for the person and
    not merely the device, and exclude what the account already holds, so an
    authenticator that has one says so rather than quietly making a second. An
    account at the limit cannot begin another."""
    from app.core.config import settings

    user = await _account(session, "pk-sigil@example.com")
    user_id = user.id
    headers = get_auth_headers(user)

    for password, detail in (
        (None, "USER_CURRENT_PASSWORD_REQUIRED"),
        ("not-it", "USER_CURRENT_PASSWORD_INCORRECT"),
    ):
        body = {"name": "Laptop"}
        if password is not None:
            body["current_password"] = password
        response = await client.post(BEGIN, json=body, headers=headers)
        assert response.status_code == 400, password
        assert response.json()["detail"] == detail, password

    await create_passkey(session, user)

    response = await client.post(
        BEGIN,
        json={"current_password": PASSWORD, "name": "Laptop #1"},
        headers=headers,
    )
    assert response.status_code == 422, response.text
    assert "RESERVED_SIGIL_IN_NAME" in response.text

    async def challenges() -> list[AuthChallenge]:
        session.expire_all()
        return list(
            (
                await session.exec(
                    select(AuthChallenge).where(AuthChallenge.user_id == user_id)
                )
            ).all()
        )

    assert await challenges() == []

    response = await client.post(
        BEGIN,
        json={"current_password": PASSWORD, "name": "Laptop"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert len(await challenges()) == 1
    options = response.json()["options"]
    assert options["rp"]["id"] == urlsplit(settings.APP_URL).hostname
    assert len(options["challenge"]) >= 16
    assert options["authenticatorSelection"]["userVerification"] == "required"
    assert [entry["id"] for entry in options["excludeCredentials"]] == [
        bytes_to_base64url(b"credential-one")
    ]

    full = await _account(session, "pk-limit@example.com")
    await _seed(session, full, passkey_service.MAX_PASSKEYS_PER_USER)

    response = await client.post(
        BEGIN,
        json={"current_password": PASSWORD, "name": "Laptop"},
        headers=get_auth_headers(full),
    )
    assert response.status_code == 409
    assert response.json()["detail"] == "PASSKEY_LIMIT_REACHED"


async def test_a_deployment_on_plain_http_cannot_begin_one_or_sign_in(
    client: AsyncClient, session: AsyncSession, monkeypatch
):
    """A credential is bound to a named host reached over https, so a
    deployment addressed otherwise says so instead of sending options the
    browser will not answer — for a sign-in as for a registration. The
    deployment's own address decides this, so the list answers it too rather
    than leaving the browser to."""
    from app.core.config import settings

    monkeypatch.setattr(settings, "APP_URL", "http://intranet.local")
    user = await _account(session, "pk-http@example.com")

    listed = await client.get("/api/v1/auth/passkeys", headers=get_auth_headers(user))
    assert listed.status_code == 200, listed.text
    assert listed.json()["site_supported"] is False

    response = await client.post(
        BEGIN,
        json={"current_password": PASSWORD, "name": "Laptop"},
        headers=get_auth_headers(user),
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "PASSKEY_SITE_UNSUPPORTED"

    signed_in = await client.post(SIGN_IN_BEGIN, json={})
    assert signed_in.status_code == 400
    assert signed_in.json()["detail"] == "PASSKEY_SITE_UNSUPPORTED"


# ---------------------------------------------------------------------------
# Finishing
# ---------------------------------------------------------------------------


async def test_finishing_keeps_one_credential_for_the_account_that_began_it(
    client: AsyncClient, session: AsyncSession, ceremony, monkeypatch, capfd
):
    """A challenge nobody issued is refused, and a credential lands on the
    account whose ceremony it answers, once, and on no other. The row keeps
    the domain it was made under and what the ceremony reported; the record of
    it never carries the credential or its key. The transports list arrives
    from the client and is handed back to a browser later, so what is kept is
    what the specification names. A ceremony that does not verify is
    refused."""
    user = await _account(session, "pk-keep@example.com")
    user_id = user.id
    other = await _account(session, "pk-theirs@example.com")

    unknown = await client.post(
        FINISH,
        json={"credential": registration_for("never-issued"), "name": "Laptop"},
        headers=get_auth_headers(user),
    )
    assert unknown.status_code == 400
    assert unknown.json()["detail"] == "PASSKEY_REGISTRATION_INVALID"

    challenge = await _begin(client, user)
    theirs = await client.post(
        FINISH,
        json={"credential": registration_for(challenge), "name": "Laptop"},
        headers=get_auth_headers(other),
    )
    assert theirs.status_code == 400
    assert theirs.json()["detail"] == "PASSKEY_REGISTRATION_INVALID"
    session.expire_all()
    assert (await session.exec(select(UserPasskey))).all() == []
    user = await session.get(User, user_id)
    assert user is not None

    capfd.readouterr()
    challenge = await _begin(client, user, name="Work laptop")
    credential = registration_for(challenge)
    first = await client.post(
        FINISH,
        json={"credential": credential, "name": "Work laptop"},
        headers=get_auth_headers(user),
    )
    assert first.status_code == 201, first.text
    body = first.json()
    assert body["name"] == "Work laptop"
    assert body["backed_up"] is True
    assert body["user_verified"] is True
    assert body["transports"] == ["internal", "hybrid"]

    again = await client.post(
        FINISH,
        json={"credential": credential, "name": "Laptop again"},
        headers=get_auth_headers(user),
    )
    assert again.status_code == 400
    assert again.json()["detail"] == "PASSKEY_REGISTRATION_INVALID"

    session.expire_all()
    rows = (
        await session.exec(select(UserPasskey).where(UserPasskey.user_id == user_id))
    ).all()
    assert len(rows) == 1
    assert rows[0].rp_id == passkey_service.relying_party_id()
    assert rows[0].name == "Work laptop"
    user = await session.get(User, user_id)
    assert user is not None

    events = emitted(capfd, AuditEventType.AUTH_PASSKEY_REGISTERED)
    assert [row["actor_user_id"] for row in events] == [user_id]
    detail = events[0]["detail"]
    assert detail["passkey_id"] == body["id"]
    assert detail["backed_up"] is True
    assert detail["user_verified"] is True
    assert "credential_id" not in detail
    assert "public_key" not in detail

    challenge = await _begin(client, user)
    credential = registration_for(challenge, credential_id="credential-two")
    credential["response"]["transports"] = ["usb", "nonsense", 123, "<b>x</b>"]
    response = await client.post(
        FINISH,
        json={"credential": credential, "name": "Key"},
        headers=get_auth_headers(user),
    )
    assert response.status_code == 201, response.text
    assert response.json()["transports"] == ["usb"]

    def refuse(**kwargs):
        raise ValueError("the ceremony did not verify")

    monkeypatch.setattr(
        passkey_service.webauthn, "verify_registration_response", refuse
    )
    challenge = await _begin(client, user)
    response = await client.post(
        FINISH,
        json={
            "credential": registration_for(challenge, credential_id="credential-three"),
            "name": "Laptop",
        },
        headers=get_auth_headers(user),
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "PASSKEY_REGISTRATION_INVALID"


# ---------------------------------------------------------------------------
# Naming and removing
# ---------------------------------------------------------------------------


async def test_only_the_owner_names_a_passkey_in_a_session_of_their_own(
    client: AsyncClient, session: AsyncSession, ceremony
):
    """Another account's passkey cannot be renamed or removed. Adding or naming
    a way in is done while the person is here, not through a credential
    running without them. Renaming changes only the name."""
    from app.services.platform import api_keys as api_keys_service

    owner = await _account(session, "pk-owner@example.com")
    other = await _account(session, "pk-other@example.com")
    body = await _register(client, owner, name="Laptop")

    renamed = await client.patch(
        f"/api/v1/auth/passkeys/{body['id']}",
        json={"name": "Mine now"},
        headers=get_auth_headers(other),
    )
    removed = await client.post(
        f"/api/v1/auth/passkeys/{body['id']}/remove",
        json={"current_password": PASSWORD},
        headers=get_auth_headers(other),
    )
    for response in (renamed, removed):
        assert response.status_code == 404
        assert response.json()["detail"] == "PASSKEY_NOT_FOUND"

    secret, _row = await api_keys_service.create_api_key(
        session, user=owner, name="script"
    )
    await session.commit()
    key = {"Authorization": f"Bearer {secret}"}

    began = await client.post(
        BEGIN, json={"current_password": PASSWORD, "name": "Laptop"}, headers=key
    )
    renamed = await client.patch(
        f"/api/v1/auth/passkeys/{body['id']}", json={"name": "Renamed"}, headers=key
    )
    for response in (began, renamed):
        assert response.status_code == 403
        assert response.json()["detail"] == "SESSION_REQUIRED"

    response = await client.patch(
        f"/api/v1/auth/passkeys/{body['id']}",
        json={"name": "Desk key"},
        headers=get_auth_headers(owner),
    )
    assert response.status_code == 200, response.text
    assert response.json()["name"] == "Desk key"
    assert response.json()["id"] == body["id"]


async def test_removing_asks_for_the_password_and_tells_the_account(
    client: AsyncClient, session: AsyncSession, ceremony, monkeypatch, capfd
):
    """The account is told about both changes. A letter that cannot go does
    not undo the change: a deployment with no mail configured still registers
    the credential."""
    monkeypatch.setattr(email_service, "email_configured", AsyncMock(return_value=True))

    user = await _account(session, "pk-letter@example.com")
    user_id = user.id
    body = await _register(client, user, name="Phone")
    letters = select(EmailOutboxItem).where(EmailOutboxItem.security.is_(True))
    [added] = (await session.exec(letters)).all()
    assert added.user_id == user_id
    assert added.subject == email_t("passkey.added.subject", "en", escape=False)
    assert "Phone" in added.body

    unasked = await client.post(
        f"/api/v1/auth/passkeys/{body['id']}/remove",
        json={},
        headers=get_auth_headers(user),
    )
    assert unasked.status_code == 400
    assert unasked.json()["detail"] == "USER_CURRENT_PASSWORD_REQUIRED"

    capfd.readouterr()
    response = await client.post(
        f"/api/v1/auth/passkeys/{body['id']}/remove",
        json={"current_password": PASSWORD},
        headers=await signed_in_headers(session, user, amr=["hwk"]),
    )
    assert response.status_code == 200, response.text

    session.expire_all()
    rows = (
        await session.exec(select(UserPasskey).where(UserPasskey.user_id == user_id))
    ).all()
    assert rows == []
    events = [
        row
        for row in emitted(capfd, AuditEventType.AUTH_PASSKEY_REMOVED)
        if row["actor_user_id"] == user_id
    ]
    assert len(events) == 1
    assert events[0]["detail"]["passkey_id"] == body["id"]
    *_, removed = (await session.exec(letters.order_by(EmailOutboxItem.id))).all()
    assert removed.user_id == user_id
    assert removed.subject == email_t("passkey.removed.subject", "en", escape=False)
    assert "Phone" in removed.body

    async def fail(*args, **kwargs) -> None:
        raise RuntimeError("no mail")

    monkeypatch.setattr(email_outbox, "enqueue_account_letter", fail)
    user = await session.get(User, user_id)
    assert user is not None
    body = await _register(client, user, credential_id="credential-two")

    session.expire_all()
    rows = (
        await session.exec(select(UserPasskey).where(UserPasskey.user_id == user_id))
    ).all()
    assert len(rows) == 1
    assert str(rows[0].id) == body["id"]


# ---------------------------------------------------------------------------
# Signing in with one
# ---------------------------------------------------------------------------

SIGN_IN_BEGIN = "/api/v1/auth/passkeys/authenticate/begin"
SIGN_IN_FINISH = "/api/v1/auth/passkeys/authenticate/finish"


@pytest.fixture
def assertion(monkeypatch):
    stub_assertion(monkeypatch)


async def _begin_sign_in(client: AsyncClient, **payload) -> str:
    response = await client.post(SIGN_IN_BEGIN, json=payload)
    assert response.status_code == 200, response.text
    return response.json()["options"]["challenge"]


async def _withdraw_passkeys(session: AsyncSession) -> None:
    """Leave the deployment permitting the other three."""
    from app.services.platform import rules

    await rules.put(
        session,
        "login_methods",
        frozenset({LoginMethod.password, LoginMethod.sso, LoginMethod.totp}),
    )
    await session.commit()


async def test_an_assertion_opens_one_session(
    client: AsyncClient, session: AsyncSession, assertion, monkeypatch, capfd
):
    """Beginning names no allow-list, which is what lets somebody sign in
    without typing who they are, and the challenge it stores belongs to no
    account. A device-bound key records ``hwk``, and ``mfa`` beside it because
    the ceremony proved the person as well as the device; one a password
    manager syncs between devices records ``swk``. The counter and the
    last-used stamp land in the same commit as the session, and a challenge
    answers one sign-in."""
    from app.core.config import settings

    user = await _account(session, "pk-signin@example.com")
    user_id = user.id
    row = await create_passkey(session, user)
    row_id = row.id
    capfd.readouterr()

    begun = await client.post(SIGN_IN_BEGIN, json={})
    assert begun.status_code == 200, begun.text
    options = begun.json()["options"]
    assert options["rpId"] == urlsplit(settings.APP_URL).hostname
    assert not options.get("allowCredentials")
    assert options["userVerification"] == "required"

    session.expire_all()
    challenges = (
        await session.exec(
            select(AuthChallenge).where(AuthChallenge.purpose == "passkey_sign_in")
        )
    ).all()
    assert len(challenges) == 1
    assert challenges[0].user_id is None

    credential = assertion_for(options["challenge"])
    response = await client.post(SIGN_IN_FINISH, json={"credential": credential})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["access_token"]
    assert body["token_type"] == "bearer"
    # A browser keeps its refresh token in a cookie it never reads.
    assert body["refresh_token"] is None

    session.expire_all()
    sessions = (
        await session.exec(select(AuthSession).where(AuthSession.user_id == user_id))
    ).all()
    assert len(sessions) == 1
    assert sessions[0].amr == ["hwk", "mfa"]
    stored = await session.get(UserPasskey, row_id)
    assert stored.sign_count == 1
    assert stored.last_used_at is not None

    events = [
        row
        for row in emitted(capfd, AuditEventType.AUTH_SIGNED_IN)
        if row["actor_user_id"] == user_id
    ]
    assert len(events) == 1
    assert events[0]["detail"]["method"] == "passkey"

    again = await client.post(SIGN_IN_FINISH, json={"credential": credential})
    assert again.status_code == 400
    assert again.json()["detail"] == "PASSKEY_SIGN_IN_INVALID"

    session.expire_all()
    sessions = (
        await session.exec(select(AuthSession).where(AuthSession.user_id == user_id))
    ).all()
    assert len(sessions) == 1

    client.cookies.clear()
    stub_assertion(monkeypatch, backed_up=True)
    synced = await _account(session, "pk-synced@example.com")
    synced_id = synced.id
    await create_passkey(
        session, synced, credential_id="credential-two", backed_up=True
    )

    challenge = await _begin_sign_in(client)
    response = await client.post(
        SIGN_IN_FINISH,
        json={"credential": assertion_for(challenge, credential_id="credential-two")},
    )
    assert response.status_code == 200, response.text

    session.expire_all()
    opened = (
        await session.exec(select(AuthSession).where(AuthSession.user_id == synced_id))
    ).one()
    assert opened.amr == ["swk", "mfa"]


async def test_a_refused_assertion_is_recorded_against_the_account_it_names(
    client: AsyncClient, session: AsyncSession, assertion, monkeypatch, capfd
):
    """The client is told the same thing either way; the record is not. A
    credential nobody registered names nobody. One this deployment holds names
    the account it belongs to: one made under a domain the deployment has
    since moved from, one whose account is inactive, and one that does not
    verify. An inactive account gets no session, and nothing is kept from the
    assertion."""
    holder = await _account(session, "pk-unverified@example.com")
    holder_id = holder.id
    await create_passkey(session, holder)

    moved = await _account(session, "pk-moved-domain@example.com")
    moved_id = moved.id
    row = await create_passkey(session, moved, credential_id="moved")
    row.rp_id = "before.example.org"
    session.add(row)
    await session.commit()

    gone = await _account(session, "pk-gone@example.com")
    gone_id = gone.id
    gone_key = await create_passkey(session, gone, credential_id="gone")
    gone_key_id = gone_key.id
    gone.status = UserStatus.deactivated
    session.add(gone)
    await session.commit()

    for credential_id, detail, target, reason in (
        ("never-registered", "PASSKEY_SIGN_IN_INVALID", None, "unknown"),
        ("moved", "PASSKEY_SIGN_IN_INVALID", moved_id, "wrong_rp"),
        ("gone", "INACTIVE_USER", gone_id, "inactive"),
    ):
        capfd.readouterr()
        challenge = await _begin_sign_in(client)
        response = await client.post(
            SIGN_IN_FINISH,
            json={"credential": assertion_for(challenge, credential_id=credential_id)},
        )
        assert response.status_code == 400, credential_id
        assert response.json()["detail"] == detail, credential_id

        events = emitted(capfd, AuditEventType.AUTH_SIGN_IN_FAILED)
        assert [
            (row["target_user_id"], row["detail"]["method"], row["detail"]["reason"])
            for row in events
        ] == [(target, "passkey", reason)], credential_id

    session.expire_all()
    sessions = (
        await session.exec(select(AuthSession).where(AuthSession.user_id == gone_id))
    ).all()
    assert sessions == []
    # The counter the assertion moved went back with the transaction.
    stored = await session.get(UserPasskey, gone_key_id)
    assert stored.sign_count == 0
    assert stored.last_used_at is None

    def refuse(**kwargs):
        raise ValueError("signature")

    monkeypatch.setattr(
        passkey_service.webauthn, "verify_authentication_response", refuse
    )
    capfd.readouterr()

    challenge = await _begin_sign_in(client)
    response = await client.post(
        SIGN_IN_FINISH, json={"credential": assertion_for(challenge)}
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "PASSKEY_SIGN_IN_INVALID"

    events = emitted(capfd, AuditEventType.AUTH_SIGN_IN_FAILED)
    assert len(events) == 1
    assert events[0]["target_user_id"] == holder_id
    assert events[0]["detail"]["reason"] == "invalid"


async def test_each_ceremony_answers_for_its_own_purpose(
    client: AsyncClient, session: AsyncSession, ceremony, assertion
):
    """A challenge is finished as the ceremony it was begun as, and no other."""
    user = await _account(session, "pk-crossed@example.com")
    await create_passkey(session, user)

    registration_challenge = await _begin(client, user)
    refused = await client.post(
        SIGN_IN_FINISH, json={"credential": assertion_for(registration_challenge)}
    )
    assert refused.status_code == 400
    assert refused.json()["detail"] == "PASSKEY_SIGN_IN_INVALID"

    sign_in_challenge = await _begin_sign_in(client)
    refused = await client.post(
        FINISH,
        json={
            "credential": registration_for(
                sign_in_challenge, credential_id="credential-two"
            ),
            "name": "Laptop",
        },
        headers=get_auth_headers(user),
    )
    assert refused.status_code == 400
    assert refused.json()["detail"] == "PASSKEY_REGISTRATION_INVALID"

    _id, headers = await _open_session(session, user)
    sign_in_challenge = await _begin_sign_in(client)
    refused = await client.post(
        STEP_UP_FINISH,
        json={"credential": assertion_for(sign_in_challenge)},
        headers=headers,
    )
    assert refused.status_code == 400
    assert refused.json()["detail"] == "PASSKEY_SIGN_IN_INVALID"


async def test_the_app_finishes_the_sign_in_it_began(
    client: AsyncClient, session: AsyncSession, assertion
):
    """The app begins with its S256 challenge, the prompt runs wherever it can,
    and only the verifier behind that challenge finishes the sign-in. The app
    is handed the refresh token it keeps, on a session named for the device."""
    from app.core.security import decode_session_token
    from app.services.auth.oidc.flow_state import s256

    user = await _account(session, "pk-app@example.com")
    user_id = user.id
    await create_passkey(session, user)

    verifier = secrets.token_urlsafe(48)
    challenge = await _begin_sign_in(client, code_challenge=s256(verifier))
    credential = assertion_for(challenge)
    app = {"Origin": "https://studio.beyonders.initiative"}

    for wrong in ({}, {"code_verifier": secrets.token_urlsafe(48)}):
        refused = await client.post(
            SIGN_IN_FINISH, json={"credential": credential, **wrong}, headers=app
        )
        assert refused.status_code == 400, refused.text
        assert refused.json()["detail"] == "PASSKEY_SIGN_IN_INVALID"

    response = await client.post(
        SIGN_IN_FINISH,
        json={
            "credential": credential,
            "device_name": "Pixel 9",
            "code_verifier": verifier,
        },
        headers=app,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["refresh_token"]
    assert sorted(decode_session_token(body["access_token"])["amr"]) == ["hwk", "mfa"]

    session.expire_all()
    opened = (
        await session.exec(select(AuthSession).where(AuthSession.user_id == user_id))
    ).one()
    assert opened.device_name == "Pixel 9"


# ---------------------------------------------------------------------------
# A deployment that does not offer them
# ---------------------------------------------------------------------------


async def test_a_withdrawn_method_closes_every_passkey_ceremony(
    client: AsyncClient, session: AsyncSession, assertion
):
    """Both sign-in routes, a new registration and a step-up against an open
    session all refuse. The credentials an account already holds are left
    alone; what stops is adding another."""
    user = await _account(session, "pk-withdrawn@example.com")
    await create_passkey(session, user)
    challenge = await _begin_sign_in(client)
    _id, headers = await _open_session(session, user)
    await _withdraw_passkeys(session)

    refused = [
        await client.post(SIGN_IN_BEGIN, json={}),
        await client.post(
            SIGN_IN_FINISH, json={"credential": assertion_for(challenge)}
        ),
        await client.post(
            BEGIN,
            json={"current_password": PASSWORD, "name": "Laptop"},
            headers=get_auth_headers(user),
        ),
        await client.post(STEP_UP_BEGIN, headers=headers),
        await client.post(
            STEP_UP_FINISH,
            json={"credential": assertion_for("challenge-value")},
            headers=headers,
        ),
    ]
    for response in refused:
        assert response.status_code == 403, response.text
        assert response.json()["detail"] == "SETTINGS_LOGIN_METHOD_NOT_PERMITTED"

    listed = await client.get("/api/v1/auth/passkeys", headers=get_auth_headers(user))
    assert listed.status_code == 200, listed.text
    assert listed.json()["offered"] is False
    assert len(listed.json()["passkeys"]) == 1


# ---------------------------------------------------------------------------
# Presenting one against the session already open
# ---------------------------------------------------------------------------

STEP_UP_BEGIN = "/api/v1/auth/step-up/passkey/begin"
STEP_UP_FINISH = "/api/v1/auth/step-up/passkey/finish"


async def _open_session(
    session: AsyncSession,
    user: User,
    *,
    amr: list[str] | None = None,
    satisfied_providers: list[int] | None = None,
):
    """A token naming a real session row, which is what a step-up upgrades."""
    from app.services.auth import sessions as session_service

    amr = amr or ["pwd"]
    satisfied_providers = satisfied_providers or []
    issued = await session_service.create_session(
        session,
        user_id=user.id,
        amr=amr,
        satisfied_providers=satisfied_providers,
    )
    await session.commit()
    headers = {
        "Authorization": "Bearer "
        + get_auth_token(
            user,
            session_id=issued.session.id,
            amr=amr,
            satisfied_providers=satisfied_providers,
        )
    }
    return issued.session.id, headers


async def _begin_step_up(client: AsyncClient, headers: dict) -> str:
    response = await client.post(STEP_UP_BEGIN, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["options"]["challenge"]


async def test_an_assertion_adds_the_passkey_to_the_session_once(
    client: AsyncClient, session: AsyncSession, assertion
):
    """There is already an account here, so the browser is asked for one of its
    own credentials rather than for whatever the authenticator holds. The
    session is upgraded rather than replaced: what it had proved carries
    forward, the key it just presented is added, and the old row is retired.
    A step-up challenge answers one ceremony."""
    from app.core.security import decode_session_token

    user = await _account(session, "pk-stepup@example.com")
    user_id = user.id
    await create_passkey(session, user)
    other = await _account(session, "pk-stepup-other@example.com")
    await create_passkey(session, other, credential_id="credential-two")
    prior_id, headers = await _open_session(
        session, user, amr=["pwd", "oidc:corp"], satisfied_providers=[9]
    )

    response = await client.post(STEP_UP_BEGIN, headers=headers)
    assert response.status_code == 200, response.text
    options = response.json()["options"]
    assert [entry["id"] for entry in options["allowCredentials"]] == [
        bytes_to_base64url(b"credential-one")
    ]

    session.expire_all()
    rows = (
        await session.exec(
            select(AuthChallenge).where(AuthChallenge.purpose == "passkey_step_up")
        )
    ).all()
    assert len(rows) == 1
    assert rows[0].user_id == user_id

    credential = assertion_for(options["challenge"])
    response = await client.post(
        STEP_UP_FINISH, json={"credential": credential}, headers=headers
    )
    assert response.status_code == 200, response.text
    claims = decode_session_token(response.json()["access_token"])
    assert set(claims["amr"]) >= {"pwd", "oidc:corp", "hwk", "mfa"}
    assert claims["sat"] == [9]

    session.expire_all()
    retired = await session.get(AuthSession, prior_id)
    assert retired.revoked_at is not None

    again = await client.post(
        STEP_UP_FINISH, json={"credential": credential}, headers=headers
    )
    assert again.status_code == 400
    assert again.json()["detail"] == "PASSKEY_SIGN_IN_INVALID"


async def test_a_step_up_needs_a_session_and_this_accounts_own_passkey(
    client: AsyncClient, session: AsyncSession, assertion, capfd
):
    """The step-up hands back an interactive session, so it is made by the
    person in one of their own, and nothing is stored for a request that has
    no session to add the key to. An account with nothing to present is sent
    to add one rather than opening a prompt that can only fail. The assertion
    has to name this account's own credential; the refusal is recorded
    against the account that asked, saying which it was."""
    from app.services.platform import api_keys as api_keys_service

    user = await _account(session, "pk-stepup-mine@example.com")
    user_id = user.id
    await create_passkey(session, user)
    other = await _account(session, "pk-stepup-theirs@example.com")
    await create_passkey(session, other, credential_id="credential-two")
    secret, _row = await api_keys_service.create_api_key(
        session, user=user, name="script"
    )
    await session.commit()
    _id, headers = await _open_session(session, user)

    response = await client.post(
        STEP_UP_BEGIN, headers={"Authorization": f"Bearer {secret}"}
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "SESSION_REQUIRED"

    session.expire_all()
    rows = (
        await session.exec(
            select(AuthChallenge).where(AuthChallenge.purpose == "passkey_step_up")
        )
    ).all()
    assert rows == []

    nothing = await _account(session, "pk-stepup-none@example.com")
    _id, nothing_headers = await _open_session(session, nothing)
    response = await client.post(STEP_UP_BEGIN, headers=nothing_headers)
    assert response.status_code == 400
    assert response.json()["detail"] == "PASSKEY_NOT_FOUND"

    for credential_id, reason in (
        ("credential-two", "other_account"),
        ("credential-nobody", "unknown"),
    ):
        capfd.readouterr()
        challenge = await _begin_step_up(client, headers)
        response = await client.post(
            STEP_UP_FINISH,
            json={"credential": assertion_for(challenge, credential_id=credential_id)},
            headers=headers,
        )
        assert response.status_code == 400, credential_id
        assert response.json()["detail"] == "PASSKEY_SIGN_IN_INVALID", credential_id

        events = [
            row
            for row in emitted(capfd, AuditEventType.AUTH_SECOND_FACTOR_FAILED)
            if row["actor_user_id"] == user_id
        ]
        assert [row["detail"] for row in events] == [
            {"method": "passkey", "during": "step_up", "reason": reason}
        ]


# ---------------------------------------------------------------------------
# The last way in
# ---------------------------------------------------------------------------


async def _passwordless(session: AsyncSession, email: str) -> User:
    return await create_user(
        session,
        email=email,
        hashed_password=None,
        status=UserStatus.active,
        email_verified=True,
    )


async def test_the_last_way_in_stays_until_another_is_held(
    client: AsyncClient, session: AsyncSession
):
    """Nothing else opens a session for a passwordless account holding one
    credential, so it is not somebody's to remove — and a deployment that
    stopped accepting passkeys leaves it with nothing that does either. A
    password or a second credential beside it lets it go. From a new sign-in,
    one of two goes at once; the last one waits, and stays until then."""
    alone = await _passwordless(session, "pk-last@example.com")
    alone_key = await create_passkey(session, alone, credential_id="last-one")
    alone_key_id = alone_key.id
    alone_headers = await signed_in_headers(session, alone, amr=["webauthn"])

    response = await client.post(
        f"/api/v1/auth/passkeys/{alone_key_id}/remove", json={}, headers=alone_headers
    )
    assert response.status_code == 409
    assert response.json()["detail"] == "PASSKEY_IS_LAST_METHOD"

    with_password = await _account(session, "pk-last-password@example.com")
    beside = await create_passkey(
        session, with_password, credential_id="last-with-password"
    )
    response = await client.post(
        f"/api/v1/auth/passkeys/{beside.id}/remove",
        json={"current_password": PASSWORD},
        headers=await signed_in_headers(session, with_password, amr=["hwk"]),
    )
    assert response.status_code == 200, response.text

    two_keys = await _passwordless(session, "pk-two-keys@example.com")
    first = await create_passkey(session, two_keys, credential_id="one-of-two")
    await create_passkey(session, two_keys, credential_id="two-of-two")
    response = await client.post(
        f"/api/v1/auth/passkeys/{first.id}/remove",
        json={},
        headers=await signed_in_headers(session, two_keys, amr=["webauthn"]),
    )
    assert response.status_code == 200, response.text

    held_user = await _account(session, "pk-held@example.com")
    held_first = await create_passkey(session, held_user, credential_id="held-one")
    held_last = await create_passkey(
        session, held_user, credential_id="held-two", name="Phone"
    )
    first_id, last_id = held_first.id, held_last.id
    headers = await signed_in_headers(session, held_user)

    gone = await client.post(
        f"/api/v1/auth/passkeys/{first_id}/remove",
        json={"current_password": PASSWORD},
        headers=headers,
    )
    assert gone.status_code == 200, gone.text

    held = await client.post(
        f"/api/v1/auth/passkeys/{last_id}/remove",
        json={"current_password": PASSWORD},
        headers=headers,
    )
    assert held.status_code == 202, held.text
    assert held.json()["held"]["kind"] == "last_passkey"
    assert held.json()["held"]["subject"] == "Phone"
    session.expire_all()
    assert await session.get(UserPasskey, last_id) is not None

    await _withdraw_passkeys(session)
    response = await client.post(
        f"/api/v1/auth/passkeys/{alone_key_id}/remove", json={}, headers=alone_headers
    )
    assert response.status_code == 409
    assert response.json()["detail"] == "PASSKEY_IS_LAST_METHOD"
