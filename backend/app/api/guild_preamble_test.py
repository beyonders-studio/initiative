"""What a guild request spends before its first real query.

``establish_guild_access`` (and the REST dependency chain that composes the
same two primitives) has to do two things before a handler runs: decide the
request may operate in this guild, and route the session into it. Both are
made of database calls, so the cost is round trips, and the preamble is paid
by every guild-addressed request there is.

Three rules keep it from creeping back:

- ``guild_memberships`` and ``guilds`` both live in ``public`` and are both
  keyed on the guild the request addresses, so the gate reads them together —
  and the settings singleton rides with them, because what the deployment asks
  of an account is decided in the same breath. What the community asks of the
  session is answered by the standing, not by a read of its own.
- The routing is written once. The "Full access" initiative set is the one
  value that is only knowable after the routing lands, so the statement that
  resolves it writes its own GUC and leaves the other twelve alone.
- A transaction's first routing is the one it needs. A session that began a
  transaction without a connection (attaching an account to it does) is
  routed by the replay hook when the connection comes, and not again.

The lookup stays a statement of its own, ahead of the routing into the
community, rather than folded into the standing. Which role the routing
assumes is the lookup's answer, and a reader the lookup refuses never assumes
one. A statement is also planned under the role and search path in force when
it starts, so a standing sent with the lookup would be worked out as the
platform reader rather than as the reader in the community.
"""

from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

from httpx2 import AsyncClient
from sqlalchemy import event, text
from sqlalchemy.engine import Connection, Engine
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.deps import establish_guild_access
from app.db import cohorts
from app.db.request_context import Platform
from app.db.schema_provisioning import guild_role_name
from app.db.session import set_rls_context
from app.models.platform.guild import CommunityRole
from app.services.cross_guild import gather_across_guilds, member_guild_ids


@contextmanager
def _statements(session: AsyncSession) -> Generator[list[str]]:
    """Every statement ``session`` sends while the block runs."""
    seen: list[str] = []
    engine = session.sync_session.get_bind()

    def record(conn, cursor, statement, parameters, context, executemany) -> None:
        seen.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        yield seen
    finally:
        event.remove(engine, "before_cursor_execute", record)


async def test_member_preamble_round_trips(session, role_session, acting_user):
    """A member's preamble: the gate's context (its role reset riding in the
    same statement), the gate's one read, the routing's context, and the
    statement that resolves the "Full access" set into its own GUC. Four, and
    a handler's first query is the fifth."""
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)

    s = await role_session("app_user")
    # Establish the connection first so the pool's own setup isn't counted.
    await s.exec(text("SELECT 1"))

    with _statements(s) as sent:
        await establish_guild_access(
            s, a.user, a.guild.id, satisfied_providers=frozenset()
        )

    assert len(sent) == 4, "preamble round trips:\n" + "\n".join(sent)
    # The public rows the gate needs come back together — the deployment's own
    # second-factor answer among them, rather than as a read of its own on
    # every guild request there is.
    (gate_read,) = [
        stmt
        for stmt in sent
        if "guild_memberships" in stmt and "platform_rules" in stmt
    ]
    assert "guilds" in gate_read
    assert sum("platform_rules" in stmt for stmt in sent) == 1
    # The community's sign-in rule is answered by the standing statement.
    assert sum("guild_auth_satisfied" in stmt for stmt in sent) == 1
    # ...and the "Full access" set is resolved and recorded in one statement,
    # rather than read and then written back through the whole context, which
    # is why the full context is written once and not twice.
    (override,) = [stmt for stmt in sent if "initiative_members" in stmt]
    assert "set_config(" in override
    # Three mentions, and each is one of the three steps: the gate's own
    # context, the routing, and the standing reading back the community the
    # routing just named.
    assert sum("app.current_guild_id" in stmt for stmt in sent) == 3


async def test_full_access_initiative_reaches_the_guc(
    session, role_session, acting_user
):
    """The fused statement is still the same answer: a member on a role that
    overrides sharing has that initiative in the GUC the policies read, and an
    ordinary member has an empty one."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    full = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="moderator",
        email="full@example.com",
    )
    plain = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
        email="plain@example.com",
    )

    s = await role_session("app_user")
    await establish_guild_access(
        s, full.user, a.guild.id, satisfied_providers=frozenset()
    )
    assert (
        await s.exec(text("SELECT current_setting('app.override_initiatives', true)"))
    ).scalar() == str(a.initiative.id)

    t = await role_session("app_user")
    await establish_guild_access(
        t, plain.user, a.guild.id, satisfied_providers=frozenset()
    )
    assert (
        await t.exec(text("SELECT current_setting('app.override_initiatives', true)"))
    ).scalar() == ""


@contextmanager
def _every_statement() -> Generator[list[str]]:
    """Every statement any session sends while the block runs, for work that
    opens sessions of its own."""
    seen: list[str] = []

    def record(
        conn: Connection,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: Any,
        executemany: bool,
    ) -> None:
        seen.append(statement)

    event.listen(Engine, "before_cursor_execute", record)
    try:
        yield seen
    finally:
        event.remove(Engine, "before_cursor_execute", record)


def _routings(sent: list[str]) -> int:
    return sum("set_config('role', 'none'" in stmt for stmt in sent)


def _visit(sent: list[str]) -> list[str]:
    """What ``sent`` sends from the routing that begins a visit, which makes
    its transaction read-only."""
    begins = [
        i for i, stmt in enumerate(sent) if "set_config('transaction_read_only'" in stmt
    ]
    return sent[begins[0] :]


async def test_a_visit_routes_each_step_once(
    session: AsyncSession, role_session: Any, acting_user: Any
) -> None:
    """Entering a community from a read across communities: the lookup's
    context, which makes the transaction read-only in the same statement, then
    the lookup, the routing into the community and the standing. The account
    attached to the visit's session began its transaction before any
    connection, and the routing the connection's arrival replays is not sent
    again behind it. Four, and the read after them runs in the community as
    its member.

    Where the communities were listed first (``member_guild_names``), the
    lookup's row came with the list, and the visit is the routing into the
    community and the standing: two."""
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    here = (guild_role_name(a.guild.id), str(a.guild.id), str(a.user.id))

    async def reader() -> AsyncSession:
        s = await role_session("app_user")
        cohorts.mark_request_session(s)
        await set_rls_context(s, Platform(user_id=a.user.id))
        await s.exec(text("SELECT 1"))
        return s

    landed: list[tuple] = []

    async def where_am_i(routed: AsyncSession, _guild_id: int) -> list[None]:
        landed.append(
            tuple(
                (
                    await routed.exec(
                        text(
                            "SELECT current_user, "
                            "current_setting('app.current_guild_id', true), "
                            "current_setting('app.current_user_id', true)"
                        )
                    )
                ).one()
            )
        )
        return []

    s = await reader()
    with _every_statement() as sent:
        await gather_across_guilds(s, {a.user.id: [a.guild.id]}, where_am_i)
    visit = _visit(sent)
    assert len(visit) == 5, "a visit's round trips:\n" + "\n".join(visit)
    assert _routings(visit) == 2
    assert "guild_memberships" in visit[1]
    assert visit[3].lstrip().startswith("WITH my_row")

    s = await reader()
    listed = await member_guild_ids(s, a.user.id)
    with _every_statement() as sent:
        await gather_across_guilds(s, {a.user.id: listed}, where_am_i)
    visit = _visit(sent)
    assert len(visit) == 3, "a listed visit's round trips:\n" + "\n".join(visit)
    assert _routings(visit) == 1
    assert visit[1].lstrip().startswith("WITH my_row")
    assert landed == [here, here]


async def test_a_simple_read_is_the_preamble_and_itself(
    client: AsyncClient, acting_user: Any
) -> None:
    """A ``/c/{community_id}`` read of one table: the account, the lookup's
    context, the lookup, the routing into the community, the standing, and
    the read. Six, and the first five are every guild request's."""
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    url = a.g("/initiatives/pins")
    headers = a.headers
    assert (await client.get(url, headers=headers)).status_code == 200

    with _every_statement() as sent:
        response = await client.get(url, headers=headers)
    assert response.status_code == 200, response.text

    assert len(sent) == 6, "a simple read's round trips:\n" + "\n".join(sent)
    assert sent[0].startswith("SELECT users.")
    assert _routings(sent) == 2
    assert sent[4].lstrip().startswith("WITH my_row")
    assert "initiative_pins" in sent[5]
