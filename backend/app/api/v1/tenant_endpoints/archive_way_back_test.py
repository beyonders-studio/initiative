"""The way back out: that an archived thing can be found, and taken back.

The freeze itself is covered by ``archive_test`` and ``frozen_test``. What is
covered here is the pair of things a client needs before it can use any of it —
somewhere to see what has been put away, and an answer to "may I take this
back", which the capped permission level cannot give.
"""

from fastapi.routing import iter_route_contexts
from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.tools import KINDS, Tool
from app.main import app
from app.models.platform.guild import CommunityRole
from app.schemas.tenant.archive import ArchivableType
from app.testing import create_wiki

#: The wire name of every archivable tool (and the collection, a sub-tool with
#: a list of its own), paired with the list route that has to be able to show
#: it once it is archived. Read off the ``Tool`` enum, so a new tool joins this
#: by joining it.
_TOOL_LISTS = {tool.value: tool.route_segment for tool in Tool} | {
    "collection": "collections"
}


def test_every_archivable_tool_has_somewhere_to_be_found():
    """A tool nobody can list once it is archived is a tool nobody can take
    back out, so the two sets are held together here rather than by memory.

    ``ArchivableType`` carries what is not a tool as well: an initiative,
    archived from its own settings page, and an item inside a tool (a task, a
    response), which its tool's own page lists, archived or not.
    """
    inside = {
        kind.value for kind in KINDS.values() if kind.parent and not kind.standalone
    }
    archivable = {t.value for t in ArchivableType} - inside - {"initiative"}
    assert archivable == set(_TOOL_LISTS), (
        f"an archivable tool with no archived list: {archivable ^ set(_TOOL_LISTS)}"
    )

    offered = {
        route.path.rsplit("/", 2)[-2]: {p.name for p in route.dependant.query_params}
        for route in iter_route_contexts(app.routes)
        if getattr(route, "path", "").startswith("/api/v1/c/{community_id}/")
        and "GET" in (getattr(route, "methods", None) or set())
        and getattr(route, "path", "").endswith("/")
    }
    missing = [
        segment
        for segment in _TOOL_LISTS.values()
        if "archived" not in offered.get(segment, set())
    ]
    assert not missing, f"list endpoints with no archived filter: {missing}"


async def test_an_archived_tool_says_who_may_take_it_back(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """The level is capped at read — that is what turns the edit affordances
    off — so the way out is a separate answer or there is no way out. A live
    tool offers nothing to take back. Coming back out is a write, and the
    answer is the level the reader would have had if it were live — which for
    a reader is read. Something archived with its initiative carries the
    initiative's stamp, so the button belongs on the initiative: offering it
    here would be offering a write the database refuses, and a list row and
    its own page answer the same."""
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    b = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    created = await client.post(
        a.g("/files/"),
        headers=a.headers,
        json={
            "name": "Read only to the other one",
            "initiative_id": a.initiative.id,
            "grants": [{"user_id": b.user.id, "level": "read"}],
        },
    )
    file_id = created.json()["id"]

    body = (await client.get(a.g(f"/files/{file_id}"), headers=a.headers)).json()
    assert body["archived_at"] is None
    assert body["can"]["unarchive"] is False
    await client.post(a.g(f"/archive/file/{file_id}"), headers=a.headers)
    body = (await client.get(a.g(f"/files/{file_id}"), headers=a.headers)).json()
    assert body["archived_at"] is not None
    assert body["can"]["edit"] is False
    assert body["can"]["unarchive"] is True
    # An export changes nothing, so its owner still has it.
    assert body["can"]["export"] is True
    read = await client.get(a.g(f"/files/{file_id}"), headers=b.headers)
    assert read.status_code == 200
    assert read.json()["can"]["unarchive"] is False

    # The admin is in the initiative, as its creator would be, so its list
    # holds the initiative's wikis.
    admin = await acting_user(
        guild_role=CommunityRole.admin,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="project_manager",
    )
    wiki = await create_wiki(session, a.initiative, a.user)
    await client.post(
        a.g(f"/archive/initiative/{a.initiative.id}"), headers=admin.headers
    )
    body = (await client.get(a.g(f"/wikis/{wiki.id}"), headers=admin.headers)).json()
    listed = await client.get(a.g("/wikis/?archived=true"), headers=admin.headers)
    row = next(g for g in listed.json()["items"] if g["id"] == wiki.id)
    assert body["archived_at"] is not None
    assert body["can"]["unarchive"] is False
    assert row["can"]["unarchive"] is False
