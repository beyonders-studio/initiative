"""Handles, end to end: picking one, being given one, and finding someone by it.

Also the two rules that decide what a guild-scoped payload says about a person:
an address never appears in one, and a name appears only where the person set
one in that guild.
"""

from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.platform.guild import CommunityRole
from app.testing import create_guild, create_guild_membership, create_user
from app.testing.factories import get_auth_headers

REGISTRATION = {
    "email": "handle-new@example.com",
    "password": "a-long-enough-password-123",
    "username": "newcomer",
}


async def test_picking_a_handle(client: AsyncClient, session: AsyncSession):
    """A new account gets the name it typed — chosen, so it never meets the
    pick screen — and the same name twice is two numbers. A name it cannot
    store is refused, and a name is required.

    The availability check shows a number and signs it; registering with that
    offer keeps it, and the offer names that name only. A reserved name says
    why, and a name somebody holds is still available: the number is what
    resolves contention. Suggestions start from what was typed, a name in use
    first among them.

    An assigned handle can be picked once, validated like any other."""
    from app.core.security import read_handle_offer

    first = await client.post("/api/v1/auth/register", json=REGISTRATION)
    second = await client.post(
        "/api/v1/auth/register",
        json={**REGISTRATION, "email": "handle-other@example.com"},
    )

    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    body = first.json()
    assert body["username"] == "newcomer"
    assert 0 <= body["discriminator"] <= 9999
    # Typed into a form, so it is chosen — this account never meets the
    # pick screen.
    assert body["username_chosen"] is True
    assert second.json()["username"] == "newcomer"
    assert first.json()["discriminator"] != second.json()["discriminator"]

    refused = {**REGISTRATION, "email": "handle-refused@example.com"}
    for username, code in (
        ("ab", "USERNAME_TOO_SHORT"),
        ("admin", "USERNAME_RESERVED"),
        ("has spaces", "USERNAME_INVALID_CHARACTERS"),
    ):
        response = await client.post(
            "/api/v1/auth/register", json={**refused, "username": username}
        )
        assert response.status_code == 422, username
        assert response.json()["detail"] == code

    nameless = {k: v for k, v in refused.items() if k != "username"}
    response = await client.post("/api/v1/auth/register", json=nameless)
    assert response.status_code == 422

    response = await client.get(
        "/api/v1/auth/username-available", params={"username": "UnclaimedName"}
    )
    shown = response.json()
    assert shown["available"] is True
    assert 0 <= shown["discriminator"] <= 9999
    assert read_handle_offer(shown["offer"], "someoneelse") is None

    registered = await client.post(
        "/api/v1/auth/register",
        json={
            **REGISTRATION,
            "email": "handle-offer@example.com",
            "username": "unclaimedname",
            "username_offer": shown["offer"],
        },
    )
    assert registered.status_code == 201
    assert registered.json()["discriminator"] == shown["discriminator"]

    response = await client.get(
        "/api/v1/auth/username-available", params={"username": "admin"}
    )
    assert response.json() == {
        "available": False,
        "reason": "USERNAME_RESERVED",
        "discriminator": None,
        "offer": None,
    }

    await create_user(session, username="popular", discriminator=1)

    response = await client.get(
        "/api/v1/auth/username-available", params={"username": "popular"}
    )
    assert response.json()["available"] is True

    response = await client.get(
        "/api/v1/auth/username-suggestions", params={"seed": "Popular"}
    )
    suggestions = response.json()["suggestions"]
    assert len(suggestions) == 4
    assert suggestions[0] == "popular"
    assert suggestions[1].startswith("popular-")

    fresh = await client.get(
        "/api/v1/auth/username-suggestions", params={"seed": "Quiet Otter"}
    )
    assert fresh.json()["suggestions"][0] == "quiet-otter"

    # A long name yields alternatives built on it that still fit.
    long_name = "a-rather-long-handle-for-a-test"
    long = await client.get(
        "/api/v1/auth/username-suggestions", params={"seed": long_name}
    )
    built_on_it = [
        s
        for s in long.json()["suggestions"]
        if s.startswith("a-rather") and s != long_name
    ]
    assert built_on_it
    assert all(len(s) <= 32 for s in built_on_it)

    assigned = await create_user(session, username_chosen=False)
    headers = get_auth_headers(assigned)

    reserved = await client.patch(
        "/api/v1/me/username", headers=headers, json={"username": "owner"}
    )
    assert reserved.status_code == 422
    assert reserved.json()["detail"] == "USERNAME_RESERVED"

    picked = await client.patch(
        "/api/v1/me/username", headers=headers, json={"username": "mine-now"}
    )
    assert picked.status_code == 200, picked.text
    assert picked.json()["username"] == "mine-now"
    assert picked.json()["username_chosen"] is True

    again = await client.patch(
        "/api/v1/me/username", headers=headers, json={"username": "second-thoughts"}
    )
    assert again.status_code == 409
    assert again.json()["detail"] == "USERNAME_ALREADY_CHOSEN"


async def test_a_guild_names_its_members_by_handle_and_finds_them_by_it(
    client: AsyncClient, session: AsyncSession
):
    """No address reaches the guild: an account is a person's, not a
    tenant's — not even on the guild's own member-management surface. Handles
    are always there, and names where set.

    A name part matches a family of handles, the whole handle pins one, the
    number renders zero-padded (so a prefix is a prefix of what is on screen),
    and a display name is searchable."""
    # The searcher is a member too, so their own handle is in the corpus.
    # Pinned rather than generated: matching is fuzzy, and a random name that
    # happens to share three letters with a search term ("Three" against
    # "ivory-thrush") would fail an assertion about somebody else.
    admin = await create_user(session, username="zeph", discriminator=9001)
    guild = await create_guild(session, creator=admin)
    await create_guild_membership(
        session, user=admin, guild=guild, role=CommunityRole.admin
    )
    for username, discriminator, display_name in [
        ("jordan", 1234, "Jordan One"),
        ("jordan", 5678, "Jordan Two"),
        ("morgan", 12, "Morgan Three"),
        ("riley", 3, None),
    ]:
        member = await create_user(
            session, username=username, discriminator=discriminator
        )
        await create_guild_membership(
            session,
            user=member,
            guild=guild,
            role=CommunityRole.member,
            display_name=display_name,
        )
    headers = get_auth_headers(admin)

    response = await client.get(f"/api/v1/c/{guild.id}/users/", headers=headers)

    assert response.status_code == 200
    assert all("email" not in row for row in response.json()["items"])
    rows = {
        (row["username"], row["discriminator"]): row for row in response.json()["items"]
    }
    assert rows[("jordan", 1234)]["display_name"] == "Jordan One"
    assert rows[("riley", 3)]["display_name"] is None

    for term, found in (
        # A name part matches a family of handles.
        ("jordan", {("jordan", 1234), ("jordan", 5678)}),
        # The whole handle pins one.
        ("jordan#5678", {("jordan", 5678)}),
        # The number renders zero-padded, so a prefix is a prefix of what
        # is on screen: ``#00`` finds ``0012``.
        ("morgan#00", {("morgan", 12)}),
        # A display name is searchable.
        ("Three", {("morgan", 12)}),
    ):
        response = await client.get(
            f"/api/v1/c/{guild.id}/users/search",
            headers=headers,
            params={"search": term},
        )
        assert response.status_code == 200, response.text
        items = response.json()["items"]
        assert {(i["username"], i["discriminator"]) for i in items} == found, term
