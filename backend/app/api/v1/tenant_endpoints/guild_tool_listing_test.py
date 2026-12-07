"""The guild home's table, asked of every tool it can show.

That table is one table — the tool only supplies the rows — so the six list
endpoints behind it have to answer the same two questions the same way: search
the guild's whole set by name, and order it by name, by initiative, or by when
it was last touched. These tests state that contract once and run it against
each tool, because the failure they exist to catch is one endpoint quietly
drifting out of it.

Search and sort are asserted against the *whole* set rather than the page in
hand: a search that only reached the twenty rows already fetched would pass a
weaker test than the one the guild home needs.
"""

import json
from datetime import UTC, datetime, timedelta

from httpx2 import AsyncClient

from app.core.messages import QueryMessages
from app.core.relationships import RelationshipType
from app.models.platform.guild import CommunityRole
from app.models.tenant.metadata import MetadataType
from app.testing import (
    create_calendar,
    create_contact,
    create_dashboard,
    create_file,
    create_initiative,
    create_project,
    create_property_definition,
    create_property_value,
    create_relationship,
    create_task,
    create_wiki,
)

# Every tool the guild home can show: its list path, and the factory that
# makes one row of it. Each factory takes (session, initiative, creator) and a
# ``name``, which is all these tests need to tell rows apart.
TOOL_LISTS = [
    ("/projects/", create_project),
    ("/files/", create_file),
    ("/wikis/", create_wiki),
    ("/calendars/", create_calendar),
    ("/dashboards/", create_dashboard),
]


async def _names(client: AsyncClient, actor, path: str, **params) -> list[str]:
    """The names a list endpoint answers with, in the order it answers."""
    response = await client.get(actor.g(path), headers=actor.headers, params=params)
    assert response.status_code == 200, response.text
    return [item["name"] for item in response.json()["items"]]


async def test_search_and_sort_answer_over_the_whole_set(
    client: AsyncClient, session, acting_user
):
    """``search`` is a case-insensitive substring of the name, and it counts.
    ``sort_by=name`` orders case-insensitively, ``initiative`` by the
    initiative's *name* — the column the table shows — not its id, and
    ``updated_at`` (``desc`` is the guild home's default) most-recently-touched
    first. A sort field nobody offers is ignored, not an error."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    # Made in the opposite order to their names, so an id ordering would fail.
    zebra = await create_initiative(session, a.guild, a.user, name="Zebra")
    aardvark = await create_initiative(session, a.guild, a.user, name="Aardvark")
    now = datetime.now(UTC)
    # Each ordering below differs from the others. The count is of what
    # matched, not of what the guild holds: the pager below the table reads it.
    want = {
        "search": (["Zulu"], 1),
        "name": ["alpha", "Mike", "Zulu"],
        "name desc": ["Zulu", "Mike", "alpha"],
        "initiative first": "Mike",
        "initiative desc last": "Mike",
        "updated_at desc": ["Mike", "Zulu", "alpha"],
        "updated_at asc": ["alpha", "Zulu", "Mike"],
        "unknown sort": ["Mike", "Zulu", "alpha"],
    }
    offenders = []
    for path, factory in TOOL_LISTS:
        for name, initiative, age in (
            ("Zulu", zebra, 1),
            ("alpha", zebra, 3),
            ("Mike", aardvark, 0),
        ):
            await factory(
                session,
                initiative,
                a.user,
                name=name,
                updated_at=now - timedelta(days=age),
            )
        searched = await client.get(
            a.g(path), headers=a.headers, params={"search": "zUL"}
        )
        assert searched.status_code == 200, searched.text
        got = {
            "search": (
                [item["name"] for item in searched.json()["items"]],
                searched.json()["total_count"],
            ),
            "name": await _names(client, a, path, sort_by="name"),
            "name desc": await _names(client, a, path, sort_by="name", sort_dir="desc"),
            "initiative first": (await _names(client, a, path, sort_by="initiative"))[
                0
            ],
            "initiative desc last": (
                await _names(client, a, path, sort_by="initiative", sort_dir="desc")
            )[-1],
            "updated_at desc": await _names(
                client, a, path, sort_by="updated_at", sort_dir="desc"
            ),
            "updated_at asc": await _names(
                client, a, path, sort_by="updated_at", sort_dir="asc"
            ),
            "unknown sort": sorted(
                await _names(client, a, path, sort_by="whatever", sort_dir="sideways")
            ),
        }
        if got != want:
            offenders.append((path, got))
    assert not offenders, offenders


async def test_conditions_narrow_by_the_columns_the_list_returns(
    client: AsyncClient, session, acting_user
):
    """Every list takes ``conditions`` on the columns it returns, with the
    operators each column's type takes, a date as its distance from now, and
    a link to another kind's item matching that kind's own conditions. A field
    it does not return, an operator its type does not take, or a kind or field
    the other end does not have, is refused rather than skipped. An empty set
    matches no row, and its negation every row."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    ada = await create_contact(session, a.initiative, a.user, name="Ada")
    now = datetime.now(UTC)
    window = [
        {
            "field": "updated_at",
            "op": "gte",
            "value": (now - timedelta(days=10)).isoformat(),
        }
    ]
    relative = [{"field": "updated_at", "op": "gte", "value": {"relative": -10}}]
    to_ada = {
        "linked": {
            "kind": "contact",
            "type": "related_to",
            "conditions": [{"field": "name", "op": "eq", "value": "Ada"}],
        }
    }
    none = [{"field": "id", "op": "in_", "value": []}]
    every = [{**none[0], "negate": True}]
    refused = [
        [{"field": "nothing", "op": "eq", "value": 1}],
        # A column of the row the list does not return.
        [{"field": "deleted_at", "op": "is_null", "value": True}],
        # An operator text does not take, inside a group.
        [{"logic": "or", "conditions": [{"field": "name", "op": "gt", "value": "M"}]}],
        [{"field": "updated_at", "op": "gte", "value": {"relative": 1.5}}],
        [{"linked": {"kind": "nothing", "type": "related_to"}}],
        # A field contacts do not have.
        [
            {
                "linked": {
                    "kind": "contact",
                    "type": "related_to",
                    "conditions": [{"field": "nothing", "op": "eq", "value": 1}],
                }
            }
        ],
    ]
    want = {
        "window": ["Recent", "Today"],
        "relative": ["Recent", "Today"],
        "linked": ["Recent"],
        "not linked": ["Old", "Today"],
        "none": [],
        "every": ["Old", "Recent", "Today"],
        "refused": [(400, QueryMessages.INVALID_CONDITIONS)] * len(refused),
    }
    offenders = []
    for path, factory in TOOL_LISTS:
        for name, age in (("Old", 30), ("Recent", 2), ("Today", 0)):
            row = await factory(
                session,
                a.initiative,
                a.user,
                name=name,
                updated_at=now - timedelta(days=age),
            )
            if name == "Recent":
                await create_relationship(
                    session,
                    a.guild,
                    source=(path.strip("/").removesuffix("s"), row.id),
                    target=("contact", ada.id),
                    relationship_type=RelationshipType.related_to,
                )
        got: dict = {
            "window": sorted(
                await _names(client, a, path, conditions=json.dumps(window))
            ),
            "relative": sorted(
                await _names(client, a, path, conditions=json.dumps(relative))
            ),
            "linked": await _names(client, a, path, conditions=json.dumps([to_ada])),
            "not linked": sorted(
                await _names(
                    client,
                    a,
                    path,
                    conditions=json.dumps([{**to_ada, "negate": True}]),
                )
            ),
            "none": await _names(client, a, path, conditions=json.dumps(none)),
            "every": sorted(
                await _names(client, a, path, conditions=json.dumps(every))
            ),
            "refused": [],
        }
        for conditions in refused:
            response = await client.get(
                a.g(path),
                headers=a.headers,
                params={"conditions": json.dumps(conditions)},
            )
            got["refused"].append((response.status_code, response.json().get("detail")))
        if got != want:
            offenders.append((path, got))
    assert not offenders, offenders


async def test_a_link_narrows_by_the_far_kinds_custom_fields(
    client: AsyncClient, session, acting_user
):
    """A linked condition in a tool's list narrows by a custom field of the
    kind at the other end, as the task list's does: the field's definition is
    loaded for it."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    idea = await create_property_definition(
        session, a.initiative, name="Idea", type=MetadataType.number
    )
    shipped = await create_task(session, a.project, title="Shipped")
    await create_property_value(session, shipped, idea, value_number=7)
    other = await create_task(session, a.project, title="Other")
    for name, task in (("Design", shipped), ("Notes", other)):
        doc = await create_file(session, a.initiative, a.user, name=name)
        await create_relationship(
            session, a.guild, source=("file", doc.id), target=("task", task.id)
        )
    by_idea = {
        "linked": {
            "kind": "task",
            "type": "attached",
            "conditions": [
                {
                    "field": "property_values",
                    "op": "eq",
                    "value": {"property_id": idea.id, "value": 7},
                }
            ],
        }
    }
    assert await _names(client, a, "/files/", conditions=json.dumps([by_idea])) == [
        "Design"
    ]
