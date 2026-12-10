"""Which ways in the deployment permits."""

from datetime import UTC

from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.audit_events import AuditEventType
from app.core.login_methods import LoginMethod
from app.core.rules import SignInRequirement
from app.models.platform.user import UserRole
from app.services.platform import rules
from app.testing import (
    create_auth_provider,
    create_federated_identity,
    create_guild,
    create_guild_auth_policy,
    create_guild_provider_connection,
    create_user,
    get_auth_headers,
)
from app.testing.audit import emitted

URL = "/api/v1/settings/auth/platform"


async def _owner(session: AsyncSession):
    owner = await create_user(session, role=UserRole.owner)
    return owner, get_auth_headers(owner)


async def _can_send_mail(session: AsyncSession) -> None:
    """A deployment that can send, which the emailed code asks for."""
    from app.services.platform import app_settings as app_settings_service

    row = await app_settings_service.get_app_settings(session)
    row.smtp_host = "smtp.example.com"
    row.smtp_from_address = "noreply@example.com"
    session.add(row)
    await session.commit()


async def _cannot_send_mail(session: AsyncSession) -> None:
    from app.services.platform import app_settings as app_settings_service

    row = await app_settings_service.get_app_settings(session)
    row.smtp_host = None
    session.add(row)
    await session.commit()


async def _store_passkey(session: AsyncSession, user, *, credential_id: bytes) -> None:
    """Give the account a registered credential — a way in of its own."""
    from app.services.auth import passkeys as passkey_service

    await passkey_service.store(
        session,
        user_id=user.id,
        registered=passkey_service.RegisteredCredential(
            credential_id=credential_id,
            public_key=b"public-key-bytes",
            sign_count=0,
            aaguid=None,
            user_verified=True,
            backed_up=False,
            transports=["internal"],
        ),
        name="Key",
    )
    await session.commit()


async def test_the_read_reports_every_method_and_what_a_change_would_cost(
    client: AsyncClient, session: AsyncSession
):
    """The surface needs the config capability. Every method is listed whether
    or not it is on, each with the number withdrawing it would concern, and
    both second-factor figures are on every read, so the page states the
    consequence before the write rather than after it binds anybody. Something
    that can begin a session must remain; the authenticator is nobody's only
    way in, so it goes without an acknowledgement — what it costs is that the
    factor stops being asked for, not anybody's access."""
    _, headers = await _owner(session)
    member = await create_user(session, role=UserRole.member)
    member_headers = get_auth_headers(member)

    assert (await client.get(URL, headers=member_headers)).status_code == 403
    methods = await client.patch(
        URL, headers=member_headers, json={"methods": ["password"]}
    )
    assert methods.status_code == 403

    got = await client.get(URL, headers=headers)
    assert got.status_code == 200, got.text
    body = got.json()
    assert {m["method"] for m in body["methods"]} == {
        "password",
        "sso",
        "totp",
        "passkey",
        "email_otp",
    }
    # Everything an account has to opt into is on; the emailed code, which
    # every account with an address could use at once, waits to be turned on.
    assert {m["method"] for m in body["methods"] if m["enabled"]} == {
        "password",
        "sso",
        "totp",
        "passkey",
    }
    assert body["communities_requiring_sign_in"] == 0
    assert body["second_factor_requirement"] == "nobody"
    # The owner holds nothing yet, and neither does the account beside them.
    assert body["accounts_without_factor"]["platform_roles"] >= 1
    assert (
        body["accounts_without_factor"]["everyone"]
        > body["accounts_without_factor"]["platform_roles"]
    )

    for methods, status, detail in (
        ([], 422, None),
        # An authenticator code accompanies a sign-in rather than opening one,
        # so a deployment left with only that offers no way to begin.
        (["totp"], 400, "SETTINGS_LOGIN_METHODS_NO_PRIMARY"),
    ):
        put = await client.patch(URL, headers=headers, json={"methods": methods})
        assert put.status_code == status, methods
        if detail:
            assert put.json()["detail"] == detail

    put = await client.patch(
        URL, headers=headers, json={"methods": ["password", "sso"]}
    )
    assert put.status_code == 200, put.text
    assert {m["method"] for m in put.json()["methods"] if m["enabled"]} == {
        "password",
        "sso",
    }


async def test_withdrawing_a_method_reports_who_it_strands(
    client: AsyncClient, session: AsyncSession
):
    """Withdrawing SSO while an account signs in only that way is reported with
    the count, and proceeds when the caller echoes that exact number. The
    account making the change cannot strand itself, whatever number comes
    back: it adds another way in first, and then the change goes through."""
    owner, headers = await _owner(session)
    provider = await create_auth_provider(session, slug="corp")
    member = await create_user(session, hashed_password=None)
    await create_federated_identity(session, member, provider=provider)

    refused = await client.patch(URL, headers=headers, json={"methods": ["password"]})
    assert refused.status_code == 409
    assert refused.json()["detail"] == "SETTINGS_LOGIN_METHODS_WOULD_STRAND"
    assert refused.headers["X-Affected-Count"] == "1"

    stale = await client.patch(
        URL,
        headers=headers,
        json={"methods": ["password"], "acknowledge_stranded": 99},
    )
    assert stale.status_code == 409
    assert stale.json()["detail"] == "SETTINGS_LOGIN_METHODS_STALE_ACK"

    accepted = await client.patch(
        URL,
        headers=headers,
        json={"methods": ["password"], "acknowledge_stranded": 1},
    )
    assert accepted.status_code == 200
    enabled = {m["method"] for m in accepted.json()["methods"] if m["enabled"]}
    assert enabled == {"password"}

    refused = await client.patch(URL, headers=headers, json={"methods": ["sso"]})
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == "SETTINGS_LOGIN_METHODS_WOULD_STRAND_SELF"
    assert "X-Affected-Count" not in refused.headers

    acknowledged = await client.patch(
        URL,
        headers=headers,
        json={"methods": ["sso"], "acknowledge_stranded": 1},
    )
    assert acknowledged.status_code == 409, acknowledged.text
    assert acknowledged.json()["detail"] == "SETTINGS_LOGIN_METHODS_WOULD_STRAND_SELF"

    await create_federated_identity(session, owner, provider=provider)
    put = await client.patch(URL, headers=headers, json={"methods": ["sso"]})
    assert put.status_code == 200, put.text


async def test_withdrawing_sso_waits_for_guild_requirements(
    client: AsyncClient, session: AsyncSession
):
    """A guild requiring a sign-in through a provider of its own is reported
    with its count. A requirement can name a way in rather than a provider,
    and the guard that holds single sign-on back has to see both kinds, of
    members and of guests. A requirement is enforced from its policy row and
    stands on its own, so it is lifted first and the withdrawal then goes
    through."""
    _, headers = await _owner(session)
    guild = await create_guild(session)
    provider = await create_auth_provider(session, slug="corp")
    await create_guild_provider_connection(session, guild=guild, provider=provider)
    await create_guild_auth_policy(session, guild, provider)

    refused = await client.patch(URL, headers=headers, json={"methods": ["password"]})
    assert refused.status_code == 409
    assert refused.json()["detail"] == "SETTINGS_LOGIN_METHODS_COMMUNITY_POLICIES"
    assert refused.headers["X-Affected-Count"] == "1"

    got = await client.get(URL, headers=headers)
    assert got.json()["communities_requiring_sign_in"] == 1

    await rules.put(session, "auth_policy", SignInRequirement(), guild_id=guild.id)
    await session.commit()

    for guest in (False, True):
        await create_guild_auth_policy(
            session, guild, guest=guest, methods=[LoginMethod.sso]
        )

        refused = await client.patch(
            URL, headers=headers, json={"methods": ["password"]}
        )
        assert refused.status_code == 409, (guest, refused.text)
        assert refused.json()["detail"] == "SETTINGS_LOGIN_METHODS_COMMUNITY_POLICIES"
        assert refused.headers["X-Affected-Count"] == "1", guest

        await rules.put(
            session,
            "guest_auth_policy" if guest else "auth_policy",
            SignInRequirement(),
            guild_id=guild.id,
        )
        await session.commit()

    allowed = await client.patch(URL, headers=headers, json={"methods": ["password"]})
    assert allowed.status_code == 200


async def test_a_guild_provider_is_a_way_in_that_withdrawing_sso_takes(
    client: AsyncClient, session: AsyncSession
):
    """A guild-scoped provider answers logins, so an account holding only one
    is not counted as stranded by withdrawing the password. Withdrawing single
    sign-on closes the guild-addressed login route as well as the platform
    one, so that account is one the count has to report."""
    owner, headers = await _owner(session)
    guild = await create_guild(session, creator=owner)
    provider = await create_auth_provider(session, slug="corp")
    await create_guild_provider_connection(session, guild=guild, provider=provider)

    before = await client.get(URL, headers=headers)
    baseline = next(m for m in before.json()["methods"] if m["method"] == "password")[
        "would_strand"
    ]

    member = await create_user(session, hashed_password=None)
    await create_federated_identity(session, member, provider=provider)

    after = await client.get(URL, headers=headers)
    password = next(m for m in after.json()["methods"] if m["method"] == "password")
    assert password["would_strand"] == baseline

    refused = await client.patch(URL, headers=headers, json={"methods": ["password"]})
    assert refused.status_code == 409
    assert refused.headers["X-Affected-Count"] == "1"


async def test_withdrawing_sso_closes_the_provider_routes(
    client: AsyncClient, session: AsyncSession
):
    """Server-side, not merely hidden: the listings empty and the login routes
    refuse, the guild-addressed ones with them. A method nobody signs in with
    needs no acknowledgement."""
    _, headers = await _owner(session)
    guild = await create_guild(session)
    await create_auth_provider(session, slug="corp")
    theirs = await create_auth_provider(session, slug="theirs")
    await create_guild_provider_connection(session, guild=guild, provider=theirs)

    listed = await client.get("/api/v1/auth/providers")
    assert any(p["slug"] == "corp" for p in listed.json()["providers"])
    listed = await client.get(f"/api/v1/auth/c/{guild.id}/providers")
    assert any(p["slug"] == "theirs" for p in listed.json()["providers"])

    put = await client.patch(URL, headers=headers, json={"methods": ["password"]})
    assert put.status_code == 200
    assert {m["method"] for m in put.json()["methods"] if m["enabled"]} == {"password"}

    assert (await client.get("/api/v1/auth/providers")).json()["providers"] == []
    login = await client.get("/api/v1/auth/corp/login", follow_redirects=False)
    assert login.status_code == 404
    after = await client.get(f"/api/v1/auth/c/{guild.id}/providers")
    assert after.json()["providers"] == []
    login = await client.get(
        f"/api/v1/auth/c/{guild.id}/theirs/login", follow_redirects=False
    )
    assert login.status_code == 404


async def test_withdrawing_password_closes_its_routes(
    client: AsyncClient, session: AsyncSession
):
    """The sign-in, the registration that mints one, and every half of reset.
    Sessions already open keep working; this gates opening a new one."""
    owner, headers = await _owner(session)
    provider = await create_auth_provider(session, slug="corp")
    await create_federated_identity(session, owner, provider=provider)
    member = await create_user(session, hashed_password=None)
    await create_federated_identity(session, member, provider=provider)

    put = await client.patch(URL, headers=headers, json={"methods": ["sso"]})
    assert put.status_code == 200, put.text

    token = await client.post(
        "/api/v1/auth/token",
        data={"username": "someone@example.com", "password": "whatever"},
    )
    assert token.status_code == 403
    assert token.json()["detail"] == "SETTINGS_LOGIN_METHOD_NOT_PERMITTED"

    register = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "new@example.com",
            "username": "newperson",
            "password": "a-long-enough-password-1",
        },
    )
    assert register.status_code == 403

    forgot = await client.post(
        "/api/v1/auth/password/forgot", json={"email": "someone@example.com"}
    )
    assert forgot.status_code == 403

    # An operator mailing someone a reset link is the same errand.
    mailed = await client.post(
        f"/api/v1/operator/users/{member.id}/reset-password", headers=headers
    )
    assert mailed.status_code == 403
    assert mailed.json()["detail"] == "SETTINGS_LOGIN_METHOD_NOT_PERMITTED"

    still_in = await client.get(URL, headers=headers)
    assert still_in.status_code == 200


async def test_withdrawing_passkeys_reports_who_it_strands(
    client: AsyncClient, session: AsyncSession
):
    """An account holding a credential and nothing else is one the method is
    holding up, so it is reported with the count like the others. A
    deployment may offer them and nothing else: a passkey opens a session by
    itself, which is what the rule asks for."""
    owner, headers = await _owner(session)
    await _store_passkey(session, owner, credential_id=b"owner-credential")
    holder = await create_user(session, hashed_password=None)
    await _store_passkey(session, holder, credential_id=b"stranded-credential")

    keep_the_rest = {"methods": ["password", "sso", "totp"]}
    refused = await client.patch(URL, headers=headers, json=keep_the_rest)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == "SETTINGS_LOGIN_METHODS_WOULD_STRAND"
    assert refused.headers["X-Affected-Count"] == "1"

    accepted = await client.patch(
        URL,
        headers=headers,
        json={**keep_the_rest, "acknowledge_stranded": 1},
    )
    assert accepted.status_code == 200, accepted.text
    assert {m["method"] for m in accepted.json()["methods"] if m["enabled"]} == {
        "password",
        "sso",
        "totp",
    }

    put = await client.patch(URL, headers=headers, json={"methods": ["passkey"]})
    assert put.status_code == 200, put.text
    assert {m["method"] for m in put.json()["methods"] if m["enabled"]} == {"passkey"}


async def test_withdrawing_two_ways_in_at_once_counts_them_together(
    client: AsyncClient, session: AsyncSession
):
    """An account holding a password and a credential is stranded by the two
    going together and by neither alone, so the figure it is refused with is
    taken over the whole write rather than one method at a time."""
    owner, headers = await _owner(session)
    provider = await create_auth_provider(session, slug="corp")
    await create_federated_identity(session, owner, provider=provider)
    holder = await create_user(session)
    await _store_passkey(session, holder, credential_id=b"two-ways-in")

    read = await client.get(URL, headers=headers)
    per_method = {m["method"]: m["would_strand"] for m in read.json()["methods"]}
    # Either one alone leaves them the other.
    assert per_method["passkey"] == 0

    refused = await client.patch(URL, headers=headers, json={"methods": ["sso"]})
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == "SETTINGS_LOGIN_METHODS_WOULD_STRAND"
    counted = int(refused.headers["X-Affected-Count"])
    assert counted == per_method["password"] + 1

    stale = await client.patch(
        URL,
        headers=headers,
        json={"methods": ["sso"], "acknowledge_stranded": per_method["password"]},
    )
    assert stale.status_code == 409
    assert stale.json()["detail"] == "SETTINGS_LOGIN_METHODS_STALE_ACK"

    accepted = await client.patch(
        URL,
        headers=headers,
        json={"methods": ["sso"], "acknowledge_stranded": counted},
    )
    assert accepted.status_code == 200, accepted.text
    assert {m["method"] for m in accepted.json()["methods"] if m["enabled"]} == {"sso"}


# ── What the deployment asks of an account ─────────────────────────────────


async def _enrol(session: AsyncSession, user) -> None:
    """Give the account an authenticator it has proved."""
    from datetime import datetime

    from app.models.platform.user_totp import UserTotp

    session.add(UserTotp(user_id=user.id, confirmed_at=datetime.now(UTC)))
    await session.commit()


async def test_the_emailed_code_needs_mail_and_makes_an_address_a_way_in(
    client: AsyncClient, session: AsyncSession
):
    """It is the one way in the deployment delivers itself, so it is offered
    only while the deployment can send: saved without mail, it stays on in
    the settings and opens nothing until mail is set up. With the code on, an
    account holding nothing but its address still has a way in, so
    withdrawing the others strands nobody — and taking the code back off is
    the write that costs something. An identity provider that sends no
    address leaves the account a ``{subject}@oidc.local`` placeholder, which
    no code reaches: leaving the emailed code as its only method strands
    it."""
    from sqlmodel import select

    from app.core.login_methods import LoginMethod
    from app.models.platform.user_email import UserEmail
    from app.services.auth import addresses
    from app.services.platform import auth_posture

    _, headers = await _owner(session)
    everything = ["password", "sso", "totp", "passkey", "email_otp"]

    put = await client.patch(URL, headers=headers, json={"methods": everything})
    assert put.status_code == 200, put.text
    assert "email_otp" in {m["method"] for m in put.json()["methods"] if m["enabled"]}
    assert not await auth_posture.login_method_allowed(session, LoginMethod.email_otp)

    await _can_send_mail(session)
    assert await auth_posture.login_method_allowed(session, LoginMethod.email_otp)

    await _cannot_send_mail(session)
    put = await client.patch(
        URL,
        headers=headers,
        json={"methods": ["password", "sso", "totp", "passkey"]},
    )
    assert put.status_code == 200, put.text
    assert "email_otp" not in {
        m["method"] for m in put.json()["methods"] if m["enabled"]
    }

    await _can_send_mail(session)
    await create_user(session, hashed_password=None)
    await client.patch(URL, headers=headers, json={"methods": everything})

    refused = await client.patch(
        URL,
        headers=headers,
        json={"methods": ["password", "sso", "totp", "passkey"]},
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == "SETTINGS_LOGIN_METHODS_WOULD_STRAND"
    assert refused.headers["X-Affected-Count"] == "1"

    put = await client.patch(URL, headers=headers, json={"methods": ["email_otp"]})
    assert put.status_code == 200, put.text
    assert {m["method"] for m in put.json()["methods"] if m["enabled"]} == {"email_otp"}

    provider = await create_auth_provider(session, slug="corp")
    member = await create_user(session, hashed_password=None)
    await create_federated_identity(session, member, provider=provider)
    for row in (
        await session.exec(select(UserEmail).where(UserEmail.user_id == member.id))
    ).all():
        row.source = addresses.SOURCE_SYNTHETIC
        session.add(row)
    await session.commit()
    await client.patch(URL, headers=headers, json={"methods": everything})

    refused = await client.patch(
        URL,
        headers=headers,
        json={"methods": ["password", "totp", "passkey", "email_otp"]},
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == "SETTINGS_LOGIN_METHODS_WOULD_STRAND"
    assert refused.headers["X-Affected-Count"] == "1"

    # Without mail the code reaches nobody, so it keeps nobody's way in: the
    # owner left with only the code is refused for their own account.
    await _cannot_send_mail(session)
    refused = await client.patch(URL, headers=headers, json={"methods": ["email_otp"]})
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == "SETTINGS_LOGIN_METHODS_WOULD_STRAND_SELF"


async def test_an_owner_who_holds_a_factor_may_ask_for_one(
    client: AsyncClient, session: AsyncSession, capfd
):
    """One change: the limit beside a requirement its writer does not meet is
    not written either. Once the owner holds a factor, several rules change
    together and the requirement's change is recorded. The last way to answer
    is not withdrawn from under it: lower the rule first, then withdraw the
    method — the order a community's requirement asks for too."""
    owner, headers = await _owner(session)

    refused = await client.patch(
        URL,
        headers=headers,
        json={"session_max_hours": 12, "second_factor_requirement": "everyone"},
    )
    assert refused.status_code == 400, refused.text

    read = (await client.get(URL, headers=headers)).json()
    assert read["session_max_hours"] is None
    assert read["second_factor_requirement"] == "nobody"

    await _enrol(session, owner)
    capfd.readouterr()

    written = await client.patch(
        URL,
        headers=headers,
        json={"second_factor_requirement": "everyone", "session_max_hours": 12},
    )

    assert written.status_code == 200, written.text
    assert written.json()["second_factor_requirement"] == "everyone"
    assert written.json()["session_max_hours"] == 12
    rows = emitted(capfd, AuditEventType.PLATFORM_SECOND_FACTOR_REQUIREMENT_CHANGED)
    assert [row["detail"] for row in rows] == [{"from": "nobody", "to": "everyone"}]

    refused = await client.patch(
        URL, headers=headers, json={"methods": ["password", "sso"]}
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == "SETTINGS_LOGIN_METHODS_FACTOR_REQUIRED"

    lowered = await client.patch(
        URL, headers=headers, json={"second_factor_requirement": "nobody"}
    )
    assert lowered.status_code == 200, lowered.text
    withdrawn = await client.patch(
        URL, headers=headers, json={"methods": ["password", "sso"]}
    )
    assert withdrawn.status_code == 200, withdrawn.text
