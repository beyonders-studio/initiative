"""The direct-message rule, exercised through the SQL that is its only copy.

Every case here calls ``public.dm_can_ask`` / ``dm_apparent_permission`` /
``dm_listable_in_guild`` rather than a Python restatement of them, because the
functions are the rule: a test that agreed with a mirror would prove nothing
about what the request path actually gets.
"""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db.request_context import Platform
from app.db.session import set_rls_context
from app.models.platform.contact_grant import (
    ContactGrant,
    ContactGrantKind,
    ContactGrantState,
    canonical_pair,
)
from app.models.platform.user import UserRole
from app.models.platform.user_dm_guild_optout import UserDmGuildOptout
from app.models.platform.user_dm_settings import DmPolicy, UserDmSettings
from app.models.platform.user_ignore import UserIgnore
from app.services.platform import rules
from app.testing import create_guild, create_guild_membership, create_user


async def _policy(session, user, policy: DmPolicy) -> None:
    row = await session.get(UserDmSettings, user.id)
    if row is None:
        row = UserDmSettings(user_id=user.id)
        session.add(row)
    row.dm_policy = policy
    await session.flush()


async def _grant(
    session, a, b, kind: ContactGrantKind, state=ContactGrantState.accepted
):
    low, high = canonical_pair(a.id, b.id)
    session.add(
        ContactGrant(
            user_id_low=low,
            user_id_high=high,
            kind=kind,
            state=state,
            requested_by=a.id,
        )
    )
    await session.flush()


async def _can_ask(session, frm, to) -> bool:
    return (
        await session.exec(
            text("SELECT public.dm_can_ask(:f, :t)").bindparams(f=frm.id, t=to.id)
        )
    ).scalar_one()


async def _permission(session, actor, target) -> str:
    await session.exec(
        text("SELECT set_config('app.current_user_id', :v, true)").bindparams(
            v=str(actor.id)
        )
    )
    return (
        await session.exec(
            text("SELECT public.dm_apparent_permission(:t)").bindparams(t=target.id)
        )
    ).scalar_one()


async def _listable(session, viewer, guild) -> set[int]:
    await session.exec(
        text("SELECT set_config('app.current_user_id', :v, true)").bindparams(
            v=str(viewer.id)
        )
    )
    rows = await session.exec(
        text("SELECT public.dm_listable_in_guild(:g)").bindparams(g=guild.id)
    )
    return {row[0] for row in rows}


# ---------------------------------------------------------------- can_ask ---


async def test_who_may_ask(session):
    """Anybody may ask a public account; a private one only from a
    connection, not a pending one; and an account with no settings row reads
    as private."""
    wrong = []
    for policy, connection, asked in [
        (DmPolicy.public, None, True),
        (DmPolicy.private, None, False),
        (DmPolicy.private, ContactGrantState.accepted, True),
        (DmPolicy.private, ContactGrantState.pending, False),
    ]:
        asker = await create_user(session)
        target = await create_user(session)
        await _policy(session, target, policy)
        if connection is not None:
            await _grant(
                session, asker, target, ContactGrantKind.connection, connection
            )
        if await _can_ask(session, asker, target) is not asked:
            wrong.append((policy, connection))
    assert not wrong, wrong

    asker = await create_user(session)
    target = await create_user(session)
    await session.exec(
        text("DELETE FROM public.user_dm_settings WHERE user_id = :u").bindparams(
            u=target.id
        )
    )
    assert await _can_ask(session, asker, target) is False


async def test_community_needs_a_shared_community_that_is_switched_on(session):
    """A stranger may not ask; a member of a shared community may, unless the
    target switched that community off — and another shared community still
    counts."""
    off = await create_guild(session)
    on = await create_guild(session)
    member = await create_user(session)
    target = await create_user(session)
    stranger = await create_user(session)
    await create_guild_membership(session, user=member, guild=off)
    await create_guild_membership(session, user=target, guild=off)
    await _policy(session, target, DmPolicy.community)

    assert await _can_ask(session, member, target) is True
    assert await _can_ask(session, stranger, target) is False

    session.add(UserDmGuildOptout(user_id=target.id, guild_id=off.id))
    await session.flush()
    assert await _can_ask(session, member, target) is False

    await create_guild_membership(session, user=member, guild=on)
    await create_guild_membership(session, user=target, guild=on)
    assert await _can_ask(session, member, target) is True


# ------------------------------------------------------------- permission ---


async def test_the_apparent_permission(session):
    """A connection may request, and an accepted message grant opens. The
    mutual half: a private account and a public one not connected — neither
    holds anything. Being ignored does not change the answer. An unconfirmed
    age denies in both directions, unless the deployment runs no age check.
    And the permission refuses to answer without a caller."""
    a, b, c, d = [await create_user(session) for _ in range(4)]
    await _policy(session, a, DmPolicy.private)
    await _policy(session, b, DmPolicy.private)
    await _grant(session, a, b, ContactGrantKind.connection)
    assert await _permission(session, a, b) == "may_request"
    await _grant(session, a, b, ContactGrantKind.message)
    assert await _permission(session, a, b) == "open"

    await _policy(session, c, DmPolicy.private)
    await _policy(session, d, DmPolicy.public)
    assert await _can_ask(session, c, d) is True
    assert await _can_ask(session, d, c) is False
    assert await _permission(session, c, d) == "denied"

    e, f = [await create_user(session) for _ in range(2)]
    await _policy(session, e, DmPolicy.public)
    await _policy(session, f, DmPolicy.public)
    before = await _permission(session, e, f)
    session.add(UserIgnore(user_id=f.id, ignored_user_id=e.id))
    await session.flush()
    assert before == await _permission(session, e, f) == "may_request"

    young = await create_user(session, age_confirmed_at=None)
    g = await create_user(session)
    await _policy(session, young, DmPolicy.public)
    await _policy(session, g, DmPolicy.public)
    await _grant(session, young, g, ContactGrantKind.connection)
    await _grant(session, young, g, ContactGrantKind.message)
    assert await _permission(session, young, g) == "denied"
    assert await _permission(session, g, young) == "denied"
    await rules.put(session, "community_directory_enabled", False)
    await rules.put(session, "community_age_gate_enabled", False)
    await session.commit()
    assert await _permission(session, young, g) == "open"
    assert await _permission(session, g, young) == "open"

    await session.exec(text("SELECT set_config('app.current_user_id', '', true)"))
    with pytest.raises(Exception, match="app.current_user_id"):
        await session.exec(
            text("SELECT public.dm_apparent_permission(:t)").bindparams(t=g.id)
        )


# --------------------------------------------------------------- listable ---


async def test_who_a_viewer_lists_in_a_community(session):
    """A private viewer lists nobody they are not connected to. An ignored
    account still lists the person ignoring them, and the person ignoring
    lists nobody."""
    guild = await create_guild(session)
    viewer, other, friend = [await create_user(session) for _ in range(3)]
    for user in (viewer, other, friend):
        await create_guild_membership(session, user=user, guild=guild)
        await _policy(session, user, DmPolicy.community)
    await _policy(session, viewer, DmPolicy.private)
    await _grant(session, viewer, friend, ContactGrantKind.connection)
    assert await _listable(session, viewer, guild) == {friend.id}

    elsewhere = await create_guild(session)
    ada = await create_user(session)
    bram = await create_user(session)
    for user in (ada, bram):
        await create_guild_membership(session, user=user, guild=elsewhere)
        await _policy(session, user, DmPolicy.community)
    session.add(UserIgnore(user_id=ada.id, ignored_user_id=bram.id))
    await session.flush()
    assert await _listable(session, bram, elsewhere) == {ada.id}
    assert await _listable(session, ada, elsewhere) == set()


# --------------------------------------------------------- writing a grant ---


async def _route(session, user) -> None:
    """Act as ``user`` on the platform path, where the table policies apply."""
    await set_rls_context(
        session, Platform(user_id=user.id, tier=UserRole.member.value)
    )


async def _accept(session, a, b, kind: ContactGrantKind) -> int:
    low, high = canonical_pair(a.id, b.id)
    result = await session.exec(
        text(
            "UPDATE public.contact_grants "
            "SET state = 'accepted', responded_at = now() "
            f"WHERE user_id_low = :lo AND user_id_high = :hi AND kind = '{kind.value}'"
        ).bindparams(lo=low, hi=high)
    )
    return result.rowcount


async def _write_accepted(session, a, b, kind: ContactGrantKind, requested_by) -> None:
    low, high = canonical_pair(a.id, b.id)
    await session.exec(
        text(
            "INSERT INTO public.contact_grants (user_id_low, user_id_high, kind, "
            "state, requested_by, created_at, responded_at) "
            f"VALUES (:lo, :hi, '{kind.value}', 'accepted', :by, now(), now())"
        ).bindparams(lo=low, hi=high, by=requested_by.id)
    )


async def _refused(session, write, match: str = "row-level security") -> None:
    with pytest.raises(DBAPIError, match=match):
        async with session.begin_nested():
            await write()


async def test_what_the_request_path_may_write_into_a_grant(session):
    """A request is accepted by the other party only; an answer changes only
    the state; and an accepted grant is not answered again. The message grant
    a connection opens is written accepted, by either of the pair, and nothing
    else is; it names its writer or whoever asked for the connection, and
    nobody else. Accepting a connection opens the accepter's own message
    request (what ``_open_message_grant`` writes when the accepter had
    already asked to message the other)."""
    users = [await create_user(session) for _ in range(10)]
    a, b, c, d, e, f, g, h, i, j = users
    await _grant(session, a, b, ContactGrantKind.connection, ContactGrantState.pending)
    await _grant(session, e, c, ContactGrantKind.connection)
    await _grant(session, f, g, ContactGrantKind.connection)
    await _grant(session, h, f, ContactGrantKind.connection)
    await _grant(session, i, j, ContactGrantKind.message, ContactGrantState.pending)
    await _grant(session, j, i, ContactGrantKind.connection, ContactGrantState.pending)
    low, high = canonical_pair(a.id, b.id)

    await _route(session, a)
    await _refused(session, lambda: _accept(session, a, b, ContactGrantKind.connection))
    await _route(session, b)
    await _refused(
        session,
        lambda: session.exec(
            text(
                "UPDATE public.contact_grants SET requested_by = :b "
                "WHERE user_id_low = :lo AND user_id_high = :hi"
            ).bindparams(b=b.id, lo=low, hi=high)
        ),
        match="permission denied",
    )
    assert await _accept(session, b, a, ContactGrantKind.connection) == 1
    reverted = await session.exec(
        text(
            "UPDATE public.contact_grants SET state = 'pending' "
            "WHERE user_id_low = :lo AND user_id_high = :hi"
        ).bindparams(lo=low, hi=high)
    )
    assert reverted.rowcount == 0

    await _route(session, c)
    await _refused(
        session, lambda: _write_accepted(session, c, d, ContactGrantKind.message, d)
    )
    await _refused(
        session, lambda: _write_accepted(session, c, d, ContactGrantKind.connection, d)
    )
    await _write_accepted(session, c, e, ContactGrantKind.message, c)

    await _route(session, f)
    await _refused(
        session, lambda: _write_accepted(session, f, g, ContactGrantKind.message, g)
    )
    await _write_accepted(session, f, g, ContactGrantKind.message, f)
    await _write_accepted(session, f, h, ContactGrantKind.message, h)

    await _route(session, i)
    await _refused(session, lambda: _accept(session, i, j, ContactGrantKind.message))
    assert await _accept(session, i, j, ContactGrantKind.connection) == 1
    assert await _accept(session, i, j, ContactGrantKind.message) == 1
