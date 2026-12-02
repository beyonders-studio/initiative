"""The three rules the transport adds, exercised through the SQL itself.

Same shape as ``dm_rules_test``: the functions *are* the rule, so a test that
agreed with a Python restatement of them would prove nothing about what the
request path gets.
"""

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import delete, text
from sqlalchemy.exc import DBAPIError
from sqlmodel.ext.asyncio.session import AsyncSession

from app.db.request_context import Platform
from app.db.session import set_rls_context
from app.models.platform.contact_grant import (
    ContactGrant,
    ContactGrantKind,
    ContactGrantState,
    canonical_pair,
)
from app.models.platform.dm_conversation import (
    DmConversation,
    DmConversationKind,
    DmConversationMember,
    roster_key,
)
from app.models.platform.dm_device import DmDevice
from app.models.platform.dm_one_time_key import DmOneTimeKey
from app.models.platform.user import User, UserRole
from app.models.platform.user_dm_settings import DmPolicy, UserDmSettings
from app.models.platform.user_ignore import UserIgnore
from app.testing import create_user


async def _policy(session: AsyncSession, user: User, policy: DmPolicy) -> None:
    row = await session.get(UserDmSettings, user.id)
    if row is None:
        row = UserDmSettings(user_id=user.id)
        session.add(row)
    row.dm_policy = policy
    await session.flush()


async def _open_channel(session: AsyncSession, a: User, b: User) -> None:
    """The accepted message grant that makes a pair reachable."""
    low, high = canonical_pair(a.id, b.id)
    session.add(
        ContactGrant(
            user_id_low=low,
            user_id_high=high,
            kind=ContactGrantKind.message,
            state=ContactGrantState.accepted,
            requested_by=a.id,
        )
    )
    await session.flush()


async def _as(session: AsyncSession, user: User) -> None:
    await session.exec(
        text("SELECT set_config('app.current_user_id', :v, true)").bindparams(
            v=str(user.id)
        )
    )


async def _device(session: AsyncSession, user: User) -> DmDevice:
    device = DmDevice(
        user_id=user.id,
        identity_key=b"identity-" + str(user.id).encode(),
        fingerprint_key=b"fingerprint-" + str(user.id).encode(),
        signature=b"signature",
    )
    session.add(device)
    await session.flush()
    return device


async def _conversation(
    session: AsyncSession, *users: User, accepted: bool = True
) -> DmConversation:
    now = datetime.now(UTC)
    conversation = DmConversation(
        kind=(
            DmConversationKind.direct if len(users) == 2 else DmConversationKind.group
        ),
        roster_key=roster_key(user.id for user in users),
    )
    session.add(conversation)
    await session.flush()
    for user in users:
        session.add(
            DmConversationMember(
                conversation_id=conversation.id,
                user_id=user.id,
                accepted_at=now if accepted else None,
            )
        )
    await session.flush()
    return conversation


async def _in_conversation(
    session: AsyncSession, user: User, conversation: DmConversation
) -> bool:
    await _as(session, user)
    return (
        await session.exec(
            text("SELECT public.dm_in_conversation(:c)").bindparams(c=conversation.id)
        )
    ).scalar_one()


async def _deliverable(session: AsyncSession, actor: User, target: User) -> bool:
    await _as(session, actor)
    return (
        await session.exec(
            text("SELECT public.dm_deliverable(:t)").bindparams(t=target.id)
        )
    ).scalar_one()


async def _publish(session: AsyncSession, device: DmDevice, count: int) -> None:
    for index in range(count):
        session.add(
            DmOneTimeKey(
                device_id=device.id,
                key_id=f"otk-{index}",
                public_key=f"key-{index}".encode(),
                signature=b"signature",
            )
        )
    session.add(
        DmOneTimeKey(
            device_id=device.id,
            key_id="fb",
            public_key=b"fallback",
            fallback=True,
            signature=b"signature",
        )
    )
    await session.flush()


async def _claim(session: AsyncSession, actor: User, device: DmDevice) -> str | None:
    await _as(session, actor)
    row = (
        await session.exec(
            text("SELECT key_id FROM public.dm_claim_one_time_key(:d)").bindparams(
                d=device.id
            )
        )
    ).first()
    return row[0] if row else None


async def _unspent(session: AsyncSession, device: DmDevice) -> int:
    return (
        await session.exec(
            text(
                "SELECT count(*) FROM public.dm_one_time_keys "
                "WHERE device_id = :d AND fallback IS FALSE"
            ).bindparams(d=device.id)
        )
    ).scalar_one()


async def test_who_and_which_device_is_in_a_conversation(session):
    """Its members are in it and everybody else is not; an unknown
    conversation is not an error. A member's device belongs and an
    outsider's does not. Being named on a roster is not being on the
    conversation: a pending member is not in it until they answer."""
    alice = await create_user(session)
    bob = await create_user(session)
    carol = await create_user(session)
    conversation = await _conversation(session, alice, bob)

    assert await _in_conversation(session, alice, conversation) is True
    assert await _in_conversation(session, bob, conversation) is True
    assert await _in_conversation(session, carol, conversation) is False
    await _as(session, alice)
    answer = (
        await session.exec(
            text("SELECT public.dm_in_conversation(:c)").bindparams(c=uuid.uuid4())
        )
    ).scalar_one()
    assert answer is False

    for owner, belongs in ((bob, True), (carol, False)):
        device = await _device(session, owner)
        answer = (
            await session.exec(
                text("SELECT public.dm_device_in_conversation(:d, :c)").bindparams(
                    d=device.id, c=conversation.id
                )
            )
        ).scalar_one()
        assert answer is belongs, owner

    pending = await _conversation(session, alice, carol, accepted=False)
    assert await _in_conversation(session, alice, pending) is False
    await session.exec(
        text(
            "UPDATE public.dm_conversation_members SET accepted_at = now() "
            "WHERE conversation_id = :c AND user_id = :u"
        ).bindparams(c=pending.id, u=alice.id)
    )
    await session.flush()
    assert await _in_conversation(session, alice, pending) is True


async def test_an_open_pair_is_deliverable_and_an_ignore_stops_it_one_way(session):
    """Without an accepted grant a pair is not deliverable. With one, an
    ignore stops what the ignored account sends, and the other may still
    reach them. The sender is not told: ``dm_apparent_permission``, what the
    sender's own request reads, stays ``open`` — the difference lives only in
    ``dm_deliverable``, which the send path asks about somebody else and
    never returns."""
    alice, bob, carol, dave = [await create_user(session) for _ in range(4)]
    for user in (alice, bob, carol, dave):
        await _policy(session, user, DmPolicy.public)
    await _open_channel(session, alice, bob)

    assert await _deliverable(session, alice, bob) is True
    assert await _deliverable(session, carol, dave) is False

    session.add(UserIgnore(user_id=bob.id, ignored_user_id=alice.id))
    await session.flush()
    assert await _deliverable(session, alice, bob) is False
    assert await _deliverable(session, bob, alice) is True
    await _as(session, alice)
    apparent = (
        await session.exec(
            text("SELECT public.dm_apparent_permission(:t)").bindparams(t=bob.id)
        )
    ).scalar_one()
    assert apparent == "open"


async def test_a_conversation_is_its_roster_and_there_is_one_per_roster(
    session: AsyncSession,
) -> None:
    """Held by a unique key rather than by counting rows: a lookup read before
    an insert is a race two concurrent inserts both win. The same people are
    the same thread however they were typed; the key is composite with kind,
    so a pair and a group do not contend; and nothing holds a conversation to
    two."""
    users = [await create_user(session) for _ in range(4)]
    alice, bob, carol, _dave = users
    assert roster_key([carol.id, alice.id, bob.id]) == roster_key(
        [alice.id, bob.id, carol.id]
    )

    await _conversation(session, alice, bob)
    session.add(
        DmConversation(
            kind=DmConversationKind.group,
            roster_key=roster_key([alice.id, bob.id]),
        )
    )
    await session.flush()

    conversation = await _conversation(session, *users)
    rows = (
        await session.exec(
            text(
                "SELECT count(*) FROM public.dm_conversation_members "
                "WHERE conversation_id = :c"
            ).bindparams(c=conversation.id)
        )
    ).scalar_one()
    assert rows == 4

    await _conversation(session, alice, bob, carol)
    session.add(
        DmConversation(
            kind=DmConversationKind.group,
            roster_key=roster_key([alice.id, bob.id, carol.id]),
        )
    )
    with pytest.raises(Exception, match="uq_dm_conversations_roster"):
        await session.flush()
    await session.rollback()


async def _route(session: AsyncSession, user: User) -> None:
    """Act as ``user`` on the platform path, where the table policies apply."""
    await set_rls_context(
        session, Platform(user_id=user.id, tier=UserRole.member.value)
    )


async def _add_member(
    session: AsyncSession,
    conversation: DmConversation,
    user: User,
    *,
    accepted: bool,
) -> None:
    await session.exec(
        text(
            "INSERT INTO public.dm_conversation_members "
            "(conversation_id, user_id, joined_at, accepted_at) "
            "VALUES (:c, :u, now(), :at)"
        ).bindparams(
            c=conversation.id,
            u=user.id,
            at=datetime.now(UTC) if accepted else None,
        )
    )


async def _refused(session: AsyncSession, write) -> None:
    with pytest.raises(DBAPIError, match="row-level security"):
        async with session.begin_nested():
            await write()


async def test_what_the_request_path_may_write_into_a_roster(
    session: AsyncSession,
) -> None:
    """Its own row only while nobody on the conversation has accepted,
    somebody else's as an invitation, and somebody else's already accepted
    only on a pair — and only on a conversation whose roster names both of
    them. An invitation is answered once, by its owner. A member only
    releases the roster, never renames it."""
    alice, bob, carol, dave = [await create_user(session) for _ in range(4)]
    for user in (alice, carol, dave):
        await _policy(session, user, DmPolicy.public)
    await _open_channel(session, carol, dave)
    await _open_channel(session, alice, carol)
    pair = await _conversation(session, alice, bob)
    group = await _conversation(session, alice, bob, carol, dave)
    invited = await _conversation(session, alice, dave, accepted=False)
    # Carol declined the group, and is asked again.
    await session.exec(
        delete(DmConversationMember).where(
            DmConversationMember.conversation_id == group.id,
            DmConversationMember.user_id == carol.id,
        )
    )

    await _route(session, carol)
    for accepted in (True, False):
        await _refused(
            session,
            lambda accepted=accepted: _add_member(
                session, pair, dave, accepted=accepted
            ),
        )
    # Nobody joins a conversation somebody has accepted.
    await _refused(session, lambda: _add_member(session, pair, carol, accepted=True))

    await _route(session, alice)
    # A group member is invited, not added.
    await _refused(session, lambda: _add_member(session, group, carol, accepted=True))
    await _add_member(session, group, carol, accepted=False)

    answer = text(
        "UPDATE public.dm_conversation_members SET accepted_at = now() "
        "WHERE conversation_id = :c AND user_id = :u"
    )
    other = await session.exec(answer.bindparams(c=invited.id, u=dave.id))
    assert other.rowcount == 0
    first = await session.exec(answer.bindparams(c=invited.id, u=alice.id))
    assert first.rowcount == 1
    again = await session.exec(answer.bindparams(c=invited.id, u=alice.id))
    assert again.rowcount == 0

    rename = text("UPDATE public.dm_conversations SET roster_key = :key WHERE id = :c")
    await _refused(
        session,
        lambda: session.exec(
            rename.bindparams(key=roster_key([alice.id, bob.id, carol.id]), c=pair.id)
        ),
    )
    released = await session.exec(rename.bindparams(key=None, c=pair.id))
    assert released.rowcount == 1


async def test_a_claim_spends_one_key_and_only_where_allowed(
    session: AsyncSession,
) -> None:
    """Each claim spends exactly one, and the fallback answers once the pool
    is empty. An account outside the pair claims nothing. An account the
    device's owner ignores spends no keys: its claim answers with the
    reusable fallback, as an emptied pool does."""
    alice, bob, carol, dave = [await create_user(session) for _ in range(4)]
    for user in (alice, bob, carol, dave):
        await _policy(session, user, DmPolicy.public)
    await _open_channel(session, alice, bob)
    await _open_channel(session, carol, dave)
    device = await _device(session, bob)
    await _publish(session, device, 2)

    assert await _claim(session, carol, device) is None
    first = await _claim(session, alice, device)
    second = await _claim(session, alice, device)
    assert first != second
    assert await _unspent(session, device) == 0
    assert await _claim(session, alice, device) == "fb"

    ignoring = await _device(session, dave)
    await _publish(session, ignoring, 1)
    session.add(UserIgnore(user_id=dave.id, ignored_user_id=carol.id))
    await session.flush()
    assert await _claim(session, carol, ignoring) == "fb"
    assert await _unspent(session, ignoring) == 1
