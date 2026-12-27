"""The tag-value surface, proved once for every entity that carries it, and a
tool's own properties where they differ.

Every tool and sub-tool is written through ``PUT /tags/values/{target}/{id}``
with replace-all semantics, holds a value to its tag's type, keeps an
initiative's tag inside its initiative, and carries its values in its read's
``tags``. Tasks, files and calendar events also filter their list by a value.
The rules are the value engine's, which a tag and a property share; what this
file pins is that each entity surfaces them the same way. Another entity gets
the same proof by adding a ``Surface``.

What only one entity does — a task moving between initiatives and projects, a
file being copied, an event outliving its initiative — sits at the bottom
under that entity's name.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from httpx2 import AsyncClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.file_types import FileType
from app.core.tools import KINDS, Tool
from app.models.platform.guild import CommunityRole
from app.models.tenant.initiative import Initiative
from app.models.tenant.property import PropertyType, PropertyValue
from app.models.tenant.tag import TagValue
from app.models.tenant.task import Task
from app.services import audit as audit_service
from app.services.tenant.properties import PROPERTY_LINKS
from app.testing import (
    Actor,
    assign_tag,
    create_calendar,
    create_calendar_event,
    create_collection,
    create_file,
    create_guild,
    create_guild_membership,
    create_initiative,
    create_project,
    create_property_definition,
    create_resource_grant,
    create_tag,
    create_task,
    create_tool_entity,
    create_user,
    create_wiki,
    create_wiki_page,
    enable_all_tools,
    refusal_body,
    route_session_to_guild,
    switch_tools,
)

# ---------------------------------------------------------------------------
# The surfaces
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Surface:
    """One entity's tag surface, and how a test gets an entity to hit."""

    #: The target the write route names: ``/tags/values/{kind}/{id}``.
    kind: str
    #: Path segment under ``/c/{guild}/`` the entity is listed from.
    path: str
    #: Whatever ``make`` needs in place inside an initiative.
    parent: Callable[[AsyncSession, Actor, Initiative], Awaitable[Any]]
    #: One entity under that parent, by id.
    make: Callable[[AsyncSession, Actor, Any, str], Awaitable[int]]
    #: The list query keeping only entities whose value equals ``value``.
    filter_query: Callable[[Actor, Any, int, Any], str]
    #: The list that query is read from, when it is not ``path``, and the key
    #: its items come back under.
    list_path: str = ""
    list_key: str = "items"


async def _project_in(session, a, initiative):
    return await create_project(session, initiative, a.user, name="P")


async def _make_task(session, a, project, title):
    return (await create_task(session, project, title=title)).id


def _conditions(filters: list[dict]) -> list[dict]:
    """``filters``, each a ``tag_id`` or a ``property_id`` with an ``op`` and
    a ``value``, as conditions on its value."""
    conditions = []
    for entry in filters:
        key, field = (
            ("tag_id", "tag_values")
            if "tag_id" in entry
            else ("property_id", "property_values")
        )
        conditions.append(
            {
                "field": field,
                "op": entry["op"],
                "value": {key: entry[key], "value": entry["value"]},
            }
        )
    return conditions


def _conditions_filter(a, project, tag_id, value):
    conditions = [
        {"field": "project_id", "op": "eq", "value": project.id},
        *_conditions([{"tag_id": tag_id, "op": "eq", "value": value}]),
    ]
    return f"conditions={json.dumps(conditions)}"


async def _initiative_itself(session, a, initiative):
    return initiative


async def _make_file(session, a, initiative, title):
    return (await create_file(session, initiative, a.user, name=title)).id


def _list_filter(a, _parent, tag_id, value):
    conditions = _conditions([{"tag_id": tag_id, "op": "eq", "value": value}])
    return f"initiative_id={a.initiative.id}&conditions={json.dumps(conditions)}"


def _around_now() -> str:
    """The calendar-entries window around now, where the factory puts events,
    with no task markers."""
    now = datetime.now(UTC)
    return "&".join(
        (
            f"start_after={(now - timedelta(days=1)):%Y-%m-%dT%H:%M:%SZ}",
            f"start_before={(now + timedelta(days=1)):%Y-%m-%dT%H:%M:%SZ}",
            "include_tasks=false",
        )
    )


def _event_filters(a, parent, tag_id, value):
    return f"{_list_filter(a, parent, tag_id, value)}&{_around_now()}"


async def _calendar_in(session, a, initiative):
    await switch_tools(session, initiative, {Tool.calendar: True})
    return await create_calendar(session, initiative, a.user)


async def _make_event(session, a, calendar, title):
    return (await create_calendar_event(session, calendar, a.user, title=title)).id


TASKS = Surface(
    kind="task",
    path="tasks",
    parent=_project_in,
    make=_make_task,
    filter_query=_conditions_filter,
)
FILES = Surface(
    kind="file",
    path="files",
    parent=_initiative_itself,
    make=_make_file,
    filter_query=_list_filter,
)
EVENTS = Surface(
    kind="calendar_event",
    path="calendar-events",
    parent=_calendar_in,
    make=_make_event,
    filter_query=_event_filters,
    list_path="calendar-entries",
    list_key="events",
)

SURFACES = [TASKS, FILES, EVENTS]


async def _scene(surface: Surface, session, acting_user) -> tuple[Actor, Any]:
    """An initiative admin and the parent the surface's entities hang off."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    return a, await surface.parent(session, a, a.initiative)


async def _tag(session, a: Actor, type: PropertyType, **overrides: Any):
    """One of ``a``'s initiative's tags, holding a value of ``type``."""
    return await create_tag(
        session, a.guild, initiative=a.initiative, type=type, **overrides
    )


async def _write(client, a: Actor, surface: Surface, entity_id: int, tags: list):
    return await client.put(
        a.g(f"/tags/values/{surface.kind}/{entity_id}"),
        headers=a.headers,
        json={"tags": tags},
    )


async def _write_properties(
    client, a: Actor, surface: Surface, entity_id: int, values: list, **merge: Any
):
    return await client.put(
        a.g(f"/properties/{surface.kind}/{entity_id}"),
        headers=a.headers,
        json={"values": values, **merge},
    )


def _values(summaries: list) -> dict[int, Any]:
    """Each tag's value, by its id."""
    return {t["id"]: t["value"] for t in summaries}


def _property_values(summaries: list) -> dict[int, Any]:
    return {p["property_id"]: p["value"] for p in summaries}


async def _stored(session, surface: Surface, entity_id: int) -> list:
    return (
        await session.exec(
            select(TagValue).where(
                TagValue.entity_type == surface.kind,
                TagValue.entity_id == entity_id,
            )
        )
    ).all()


async def _stored_properties(session, surface: Surface, entity_id: int) -> list:
    return (
        await session.exec(
            select(PropertyValue).where(
                PropertyValue.entity_type == surface.kind,
                PropertyValue.entity_id == entity_id,
            )
        )
    ).all()


async def _listed(client, a: Actor, surface: Surface, parent, tag_id, value) -> set:
    query = surface.filter_query(a, parent, tag_id, value)
    path = surface.list_path or surface.path
    response = await client.get(a.g(f"/{path}?{query}"), headers=a.headers)
    assert response.status_code == 200, response.text
    return {item["id"] for item in response.json()[surface.list_key]}


# ---------------------------------------------------------------------------
# Every surface writes, holds and filters alike
# ---------------------------------------------------------------------------


async def test_every_surface_writes_holds_and_filters_its_values(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Each entity is written replace-all and in bulk, holds a value to its
    tag's type and options and a person to who can open it, keeps an
    initiative's tag inside its initiative and itself inside its community,
    needs write on the tool that governs it, and filters its list by a text
    value and by a selected option."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    # In the community, not in the initiative.
    outsider = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    reader = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    elsewhere = await create_initiative(session, a.guild, a.user, name="B")
    foreign = await create_tag(
        session, a.guild, initiative=elsewhere, name="Foreign", type=PropertyType.text
    )
    # Addressed through this community, an entity that lives in another is
    # nobody's. Ids count per community, so this runs before this community
    # holds any entity of its own.
    guild_b = await create_guild(session, name="B")
    await create_guild_membership(
        session, user=a.user, guild=guild_b, role=CommunityRole.admin
    )
    initiative_b = await create_initiative(session, guild_b, a.user, name="Init B")
    for surface in SURFACES:
        parent_b = await surface.parent(session, a, initiative_b)
        entity_b = await surface.make(session, a, parent_b, "B")
        foreign_entity = await _write(client, a, surface, entity_b, [])
        assert foreign_entity.status_code == 404, surface.kind
        assert foreign_entity.json() == refusal_body(KINDS[surface.kind].not_found())
    # Back in this community, its initiative is read again, in place of the
    # other community's, which has the same id.
    session.expunge(initiative_b)
    await route_session_to_guild(session, a.guild.id)
    home = await session.get(Initiative, a.initiative.id)
    assert home is not None

    async def bulk(surface: Surface, ids: list[int], tag_id: int, value: str):
        """What the single form writes, written to many at once, each keeping
        its other tags."""
        return await client.post(
            a.g("/tags/bulk"),
            headers=a.headers,
            json={
                "target_type": surface.kind,
                "target_ids": ids,
                "add_tags": [{"tag_id": tag_id, "value": value}],
            },
        )

    async def held(surface: Surface, entity_id: int) -> dict[int, Any]:
        read = await client.get(a.g(f"/{surface.path}/{entity_id}"), headers=a.headers)
        return _values(read.json()["tags"])

    for surface in SURFACES:
        parent = await surface.parent(session, a, home)
        entity = await surface.make(session, a, parent, "E")
        second = await surface.make(session, a, parent, "F")
        text, word, note, phase = [
            await _tag(session, a, PropertyType.text) for _ in range(4)
        ]
        number = await _tag(session, a, PropertyType.number)
        owner = await _tag(session, a, PropertyType.user_reference)
        labels = await _tag(
            session,
            a,
            PropertyType.multi_select,
            options=[
                {"value": "alpha", "label": "Alpha"},
                {"value": "beta", "label": "Beta"},
                {"value": "gamma", "label": "Gamma"},
            ],
        )

        response = await _write(
            client,
            a,
            surface,
            entity,
            [
                {"tag_id": text.id, "value": "alpha"},
                {"tag_id": number.id, "value": 7.5},
            ],
        )
        assert response.status_code == 200, (surface.kind, response.text)
        values = _values(response.json()["items"])
        assert values[text.id] == "alpha"
        assert float(values[number.id]) == 7.5

        for refused_values, status, detail in (
            (
                [{"tag_id": number.id, "value": "nope"}],
                400,
                "PROPERTY_INVALID_VALUE_FOR_TYPE",
            ),
            (
                [{"tag_id": labels.id, "value": ["alpha", "ghost"]}],
                400,
                "PROPERTY_OPTION_NOT_IN_DEFINITION",
            ),
            (
                [{"tag_id": owner.id, "value": outsider.user.id}],
                422,
                "PERSON_CANNOT_READ",
            ),
            ([{"tag_id": foreign.id, "value": "x"}], 400, "INVALID_TAG_IDS"),
        ):
            refused = await _write(client, a, surface, entity, refused_values)
            got = (refused.status_code, refused.json()["code"])
            assert got == (status, detail), (surface.kind, got)

        # A put of nothing clears what was there.
        response = await _write(client, a, surface, entity, [])
        assert response.status_code == 200
        assert response.json()["items"] == []
        assert await _stored(session, surface, entity) == []

        # Outside the initiative the entity is not there to write; inside it,
        # reading the tool that governs it is not enough.
        spec = PROPERTY_LINKS[surface.kind]
        await route_session_to_guild(session, a.guild.id)
        row = await session.get(spec.model, entity)
        governing = (
            row
            if spec.via is None
            else await session.get(
                PROPERTY_LINKS[spec.tool.value].model, spec.governing_id(row)
            )
        )
        await create_resource_grant(session, governing, user=reader.user)
        tagged = [{"tag_id": word.id, "value": "x"}]
        hidden = await _write(client, outsider, surface, entity, tagged)
        assert hidden.status_code == 404, surface.kind
        assert hidden.json() == refusal_body(KINDS[surface.kind].not_found())
        refused = await _write(client, reader, surface, entity, tagged)
        assert refused.status_code == 403, surface.kind
        assert await _stored(session, surface, entity) == []

        # In bulk, each keeps the tags it already had; one the writer cannot
        # reach refuses them all.
        await _write(
            client, a, surface, entity, [{"tag_id": phase.id, "value": "beta"}]
        )
        response = await bulk(surface, [entity, second], note.id, "shipped")
        assert response.status_code == 200, (surface.kind, response.text)
        assert response.json() == {"updated_count": 2}
        assert await held(surface, entity) == {note.id: "shipped", phase.id: "beta"}
        assert await held(surface, second) == {note.id: "shipped"}
        refused = await bulk(surface, [entity, second + 1000], note.id, "again")
        assert refused.status_code == 404, surface.kind
        assert refused.json() == refusal_body(KINDS[surface.kind].not_found())
        assert (await held(surface, entity))[note.id] == "shipped"

        # The list filters by a text value, and a multi-select filter is
        # containment: the option named is among those set.
        await _write(
            client,
            a,
            surface,
            entity,
            [
                {"tag_id": word.id, "value": "findme"},
                {"tag_id": labels.id, "value": ["alpha", "beta"]},
            ],
        )
        await _write(
            client,
            a,
            surface,
            second,
            [
                {"tag_id": word.id, "value": "skip"},
                {"tag_id": labels.id, "value": ["gamma"]},
            ],
        )
        for tag_id, value in ((word.id, "findme"), (labels.id, ["alpha"])):
            listed = await _listed(client, a, surface, parent, tag_id, value)
            assert entity in listed, (surface.kind, value)
            assert second not in listed, (surface.kind, value)


async def test_a_merged_write_changes_only_what_it_names(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Two people each save one property of what they read, move a task
    between options of one multi-select, or step a counter: a merged write
    names only its own properties, options and steps, so neither takes back
    the other's, and one it takes off goes alone. An option change is held
    to its definition, and only a counter steps, from its initial value, by
    its step, within its bounds. These are a tool's own properties, so a
    project's stand for them."""
    a, project = await _scene(TASKS, session, acting_user)
    saved, moved, stepped = [
        await _make_task(session, a, project, title)
        for title in ("Saved", "Moved", "Stepped")
    ]

    async def property_of(**fields: Any):
        return await create_property_definition(
            session, a.initiative, project=project, **fields
        )

    note, owner, phase = [
        await property_of(name=name, type=PropertyType.text)
        for name in ("Note", "Owner", "Phase")
    ]
    await _write_properties(
        client,
        a,
        TASKS,
        saved,
        [
            {"property_id": note.id, "value": "seed"},
            {"property_id": phase.id, "value": "beta"},
        ],
    )
    await _write_properties(
        client, a, TASKS, saved, [{"property_id": note.id, "value": "mine"}], merge=True
    )
    response = await _write_properties(
        client,
        a,
        TASKS,
        saved,
        [{"property_id": owner.id, "value": "theirs"}],
        merge=True,
        removed=[phase.id],
    )
    assert response.status_code == 200
    assert _property_values(response.json()["items"]) == {
        note.id: "mine",
        owner.id: "theirs",
    }

    sprint = await property_of(
        name="Sprint",
        type=PropertyType.multi_select,
        options=[{"value": slug, "label": slug} for slug in ("a", "b", "c")],
    )
    await _write_properties(
        client, a, TASKS, moved, [{"property_id": sprint.id, "value": ["a"]}]
    )
    await _write_properties(
        client,
        a,
        TASKS,
        moved,
        [],
        merge=True,
        options=[{"property_id": sprint.id, "add": ["b"]}],
    )
    response = await _write_properties(
        client,
        a,
        TASKS,
        moved,
        [],
        merge=True,
        options=[{"property_id": sprint.id, "add": ["c"], "remove": ["a"]}],
    )
    assert response.status_code == 200
    assert _property_values(response.json()["items"]) == {sprint.id: ["b", "c"]}

    choice = await property_of(
        name="Choice",
        type=PropertyType.select,
        options=[{"value": "a", "label": "A"}],
    )
    for defn_id, add, detail in (
        (choice.id, ["a"], "PROPERTY_INVALID_VALUE_FOR_TYPE"),
        (sprint.id, ["ghost"], "PROPERTY_OPTION_NOT_IN_DEFINITION"),
    ):
        refused = await _write_properties(
            client,
            a,
            TASKS,
            moved,
            [],
            merge=True,
            options=[{"property_id": defn_id, "add": add}],
        )
        assert refused.status_code == 400, detail
        assert refused.json()["code"] == detail

    seats = await property_of(
        name="Seats",
        type=PropertyType.counter,
        counter={"step": 2, "min": 0, "max": 5, "initial": 1},
    )
    score = await property_of(name="Score", type=PropertyType.number)

    async def step(property_id: int, up: bool) -> Any:
        return await _write_properties(
            client,
            a,
            TASKS,
            stepped,
            [],
            merge=True,
            steps=[{"property_id": property_id, "up": up}],
        )

    counted = [
        _property_values((await step(seats.id, up)).json()["items"])[seats.id]
        for up in (True, True, False, False, False, False)
    ]
    assert counted == [3, 5, 3, 1, 0, 0]
    written = await _write_properties(
        client,
        a,
        TASKS,
        stepped,
        [{"property_id": seats.id, "value": 99}],
        merge=True,
    )
    assert _property_values(written.json()["items"])[seats.id] == 5

    refused = await step(score.id, True)
    assert refused.status_code == 400
    assert refused.json()["code"] == "PROPERTY_INVALID_VALUE_FOR_TYPE"


async def test_put_holds_a_value_to_its_type(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """One surface stands for all here: the reading is the engine's. A
    select holds only an option its tag has."""
    a, parent = await _scene(FILES, session, acting_user)
    entity = await FILES.make(session, a, parent, "E")
    cases = [
        (PropertyType.text, 12345, None),
        (PropertyType.number, "3.14", 3.14),
        (PropertyType.date, "2026-04-22", "2026-04-22"),
        (PropertyType.date, "not-a-date", None),
        (PropertyType.url, "https://example.com", "https://example.com"),
        (PropertyType.url, "not a url", None),
    ]

    for type_, value, accepted in cases:
        tag = await _tag(session, a, type_)
        response = await _write(
            client, a, FILES, entity, [{"tag_id": tag.id, "value": value}]
        )
        if accepted is None:
            assert response.status_code == 400, (type_, value)
            assert response.json()["code"] == "PROPERTY_INVALID_VALUE_FOR_TYPE"
            continue
        assert response.status_code == 200, (type_, value, response.text)
        stored = _values(response.json()["items"])[tag.id]
        if type_ is PropertyType.number:
            stored = float(stored)
        assert stored == accepted, (type_, value, stored)

    choice = await _tag(
        session,
        a,
        PropertyType.select,
        options=[{"value": "a", "label": "A"}, {"value": "b", "label": "B"}],
    )
    refused = await _write(
        client, a, FILES, entity, [{"tag_id": choice.id, "value": "ghost"}]
    )
    assert refused.status_code == 400
    assert refused.json()["code"] == "PROPERTY_OPTION_NOT_IN_DEFINITION"


async def test_a_file_field_holds_what_it_names(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A file tag names a file of the item's initiative, which reads back as
    what draws it, then as its id alone once it is in the trash, and is
    emptied when the file is purged."""
    a, project = await _scene(TASKS, session, acting_user)
    task = await TASKS.make(session, a, project, "E")
    design_files = await _tag(session, a, PropertyType.file, name="Design files")
    url = "https://example.com/designs/mockup"
    design = await create_file(
        session,
        a.initiative,
        a.user,
        name="Mockup",
        file_type=FileType.url,
        content={"url": url},
    )
    elsewhere = await create_initiative(session, a.guild, a.user, name="B")
    foreign = await create_file(session, elsewhere, a.user, name="Foreign")

    refused = await _write(
        client, a, TASKS, task, [{"tag_id": design_files.id, "value": foreign.id}]
    )
    assert refused.status_code == 400
    assert refused.json()["code"] == "PROPERTY_INVALID_VALUE_FOR_TYPE"

    written = await _write(
        client, a, TASKS, task, [{"tag_id": design_files.id, "value": design.id}]
    )
    assert written.status_code == 200, written.text
    assert _values(written.json()["items"])[design_files.id] == {
        "id": design.id,
        "name": "Mockup",
        "file_type": "url",
        "smart_link_url": url,
    }

    trashed = await client.delete(a.g(f"/files/{design.id}"), headers=a.headers)
    assert trashed.status_code in (200, 204), trashed.text
    read = await client.get(a.g(f"/tasks/{task}"), headers=a.headers)
    assert _values(read.json()["tags"])[design_files.id] == {"id": design.id}

    purged = await client.delete(
        a.g(f"/trash/file/{design.id}/purge"), headers=a.headers
    )
    assert purged.status_code == 204, purged.text
    [held] = await _stored(session, TASKS, task)
    await session.refresh(held)
    assert held.value_file_id is None


async def test_a_signature_signs_as_its_writer_and_stays_until_named(
    client: AsyncClient, session: AsyncSession, acting_user, monkeypatch
):
    """Putting a signature tag on with its typed name signs it as the
    writer, now, without the item reading as updated, and records the
    signing. A replace of its tags that doesn't name it keeps it, someone
    else signing replaces it, and null clears it."""
    lines: list[dict] = []
    monkeypatch.setattr(audit_service, "_write", lines.append)
    a, project = await _scene(TASKS, session, acting_user)
    b = await acting_user(guild_role=CommunityRole.admin, guild=a.guild)
    signed_task = await TASKS.make(session, a, project, "Signed")
    signature = await _tag(session, a, PropertyType.signature, name="Approved")
    note = await _tag(session, a, PropertyType.text, name="Note")

    before = await client.get(a.g(f"/tasks/{signed_task}"), headers=a.headers)
    signed = await client.post(
        a.g("/tags/bulk"),
        headers=a.headers,
        json={
            "target_type": TASKS.kind,
            "target_ids": [signed_task],
            "add_tags": [{"tag_id": signature.id, "value": " Ada L. "}],
        },
    )
    assert signed.status_code == 200, signed.text
    after = await client.get(a.g(f"/tasks/{signed_task}"), headers=a.headers)
    value = _values(after.json()["tags"])[signature.id]
    assert (value["user"]["id"], value["name"]) == (a.user.id, "Ada L.")
    assert after.json()["updated_at"] == before.json()["updated_at"]
    assert after.json()["updated_at"] < value["signed_at"]
    [line] = [x for x in lines if x["event_type"] == "signature.signed"]
    assert (line["actor_user_id"], line["target"], line["detail"]) == (
        a.user.id,
        {"type": "task", "id": signed_task},
        {"tag_id": signature.id},
    )

    kept = await _write(
        client, a, TASKS, signed_task, [{"tag_id": note.id, "value": "x"}]
    )
    assert _values(kept.json()["items"])[signature.id] == value

    resigned = await _write(
        client, b, TASKS, signed_task, [{"tag_id": signature.id, "value": "Grace H."}]
    )
    assert _values(resigned.json()["items"])[signature.id]["user"]["id"] == b.user.id

    cleared = await _write(
        client, b, TASKS, signed_task, [{"tag_id": signature.id, "value": None}]
    )
    assert _values(cleared.json()["items"])[signature.id] is None


# ---------------------------------------------------------------------------
# A filter on a tag the reader cannot use matches nothing
# ---------------------------------------------------------------------------


def _filters_query(surface: Surface, a: Actor, parent, filters: list[dict]) -> str:
    """The list query for ``filters`` (each a ``tag_id`` or ``property_id``,
    an ``op`` and a ``value``), ALL-of."""
    conditions = _conditions(filters)
    if surface is TASKS:
        conditions.append({"field": "project_id", "op": "eq", "value": parent.id})
        return f"conditions={json.dumps(conditions)}"
    query = f"initiative_id={a.initiative.id}&conditions={json.dumps(conditions)}"
    return f"{query}&{_around_now()}" if surface is EVENTS else query


async def _listed_by(client, a: Actor, surface: Surface, parent, filters) -> set:
    query = _filters_query(surface, a, parent, filters)
    path = surface.list_path or surface.path
    response = await client.get(a.g(f"/{path}?{query}"), headers=a.headers)
    assert response.status_code == 200, response.text
    return {item["id"] for item in response.json()[surface.list_key]}


async def test_a_filter_on_a_tag_the_reader_cannot_use_matches_nothing(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """In the trash, or of an initiative the reader is not in: every list
    holds nothing rather than ignoring the filter, the two alike, whatever
    the operator, and still nothing alongside a condition every entity meets.
    A task condition on an unknown tag holds for no task, negated or not,
    while an any-of group's other conditions still match. A project's
    property, of a project the reader cannot open, lists none of the tasks
    they can see."""
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    real = await _tag(session, a, PropertyType.text, name="Stage")
    word = await _tag(session, a, PropertyType.text, name="Word")
    # A tag every entity held a value of, then put in the trash.
    gone = await _tag(session, a, PropertyType.text, name="Gone")
    scenes = []
    for surface in SURFACES:
        parent = await surface.parent(session, a, a.initiative)
        entities = [await surface.make(session, a, parent, name) for name in "AB"]
        scenes.append((surface, parent, entities))
    project, (match, other) = scenes[0][1], scenes[0][2]
    for surface, _parent, entities in scenes:
        for entity in entities:
            extra = []
            if surface is TASKS:
                extra = [
                    {
                        "tag_id": word.id,
                        "value": "findme" if entity == match else "skip",
                    }
                ]
            written = await _write(
                client,
                a,
                surface,
                entity,
                [
                    {"tag_id": real.id, "value": "on"},
                    {"tag_id": gone.id, "value": "findme"},
                    *extra,
                ],
            )
            assert written.status_code == 200, written.text
    trashed = await client.delete(a.g(f"/tags/{gone.id}"), headers=a.headers)
    assert trashed.status_code == 204, trashed.text
    # The tag of an initiative of the community the reader is not in.
    outsider = await create_user(session)
    await create_guild_membership(
        session, user=outsider, guild=a.guild, role=CommunityRole.member
    )
    elsewhere = await create_initiative(session, a.guild, outsider, name="B")
    foreign = await create_tag(
        session, a.guild, initiative=elsewhere, name="Foreign", type=PropertyType.text
    )

    matched = {"tag_id": real.id, "op": "eq", "value": "on"}
    for surface, parent, entities in scenes:
        listed = await _listed_by(client, a, surface, parent, [matched])
        assert listed >= set(entities), surface.kind
        for tag_id in (gone.id, foreign.id):
            for condition in (
                {"op": "eq", "value": "findme"},
                {"op": "is_null", "value": True},
            ):
                unused = {"tag_id": tag_id, **condition}
                for filters in ([unused], [matched, unused]):
                    listed = await _listed_by(client, a, surface, parent, filters)
                    assert listed == set(), (surface.kind, filters)

    [real_condition] = _conditions([{"tag_id": word.id, "op": "eq", "value": "findme"}])
    [unknown] = _conditions([{"tag_id": gone.id, "op": "eq", "value": "findme"}])
    for condition, want in (
        (real_condition, {match}),
        ({**unknown, "negate": True}, set()),
        ({"logic": "or", "conditions": [unknown, real_condition]}, {match}),
        ({"logic": "and", "conditions": [unknown, real_condition]}, set()),
        (
            {"logic": "and", "negate": True, "conditions": [unknown, real_condition]},
            {other},
        ),
    ):
        conditions = json.dumps(
            [{"field": "project_id", "op": "eq", "value": project.id}, condition]
        )
        response = await client.get(
            a.g(f"/tasks?conditions={conditions}"), headers=a.headers
        )
        assert response.status_code == 200, response.text
        got = {item["id"] for item in response.json()["items"]}
        assert got == want, (condition, got)

    reader = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )
    shown = await create_project(session, a.initiative, a.user, name="Shown")
    await create_resource_grant(session, shown, all_initiative_members=True)
    hidden = await create_project(session, a.initiative, a.user, name="Hidden")
    unseen = await create_property_definition(
        session, a.initiative, name="Effort", type=PropertyType.number, project=hidden
    )
    tasks = {(await create_task(session, shown, title=name)).id for name in "AB"}
    empty = {"property_id": unseen.id, "op": "is_null", "value": True}

    assert await _listed_by(client, reader, TASKS, shown, []) == tasks
    assert await _listed_by(client, reader, TASKS, shown, [empty]) == set()
    # Its owner, who sees the property, finds both tasks without a value.
    assert await _listed_by(client, a, TASKS, shown, [empty]) == tasks


# ---------------------------------------------------------------------------
# Every tool and sub-tool carries them
# ---------------------------------------------------------------------------


async def test_every_tool_and_sub_tool_carries_values_on_read_create_and_update(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Every tool and a wiki's pages are written like any other target, and
    each one's own read returns its tags' values. A create carries them in
    its own transaction: a wiki and a page in it come back holding them, and
    a task naming a person who cannot open its project is refused whole — no
    task is left without its values. A task's update does the same."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True, project=True)
    await enable_all_tools(session, a.initiative)
    note = await _tag(session, a, PropertyType.text, name="Note")
    owner = await _tag(session, a, PropertyType.user_reference, name="Owner")

    async def write(target: str, row_id: int) -> None:
        written = await client.put(
            a.g(f"/tags/values/{target}/{row_id}"),
            headers=a.headers,
            json={"tags": [{"tag_id": note.id, "value": target}]},
        )
        assert written.status_code == 200, (target, written.text)
        assert _values(written.json()["items"]) == {note.id: target}

    for tool in Tool:
        row = await create_tool_entity(session, tool, a.initiative, a.user)
        await write(tool.value, row.id)
        read = await client.get(
            a.g(f"/{tool.route_segment}/{row.id}"), headers=a.headers
        )
        assert read.status_code == 200, (tool, read.text)
        assert _values(read.json()["tags"]) == {note.id: tool.value}, tool

    page = await create_wiki_page(
        session, await create_wiki(session, a.initiative, a.user), a.user
    )
    await write("wiki_page", page.id)
    page_read = await client.get(a.g(f"/wiki-pages/{page.id}"), headers=a.headers)
    assert page_read.status_code == 200, page_read.text
    assert _values(page_read.json()["tags"]) == {note.id: "wiki_page"}

    # A collection is written as itself, not as the file of its id, and its
    # own update carries them too; its read returns them.
    file = await create_file(session, a.initiative, a.user)
    collection = await create_collection(session, a.initiative, a.user, files=[file])
    await write("collection", collection.id)
    edited = await client.patch(
        a.g(f"/collections/{collection.id}"),
        headers=a.headers,
        json={"tags": [{"tag_id": note.id, "value": "collection"}]},
    )
    assert edited.status_code == 200, edited.text
    assert _values(edited.json()["tags"]) == {note.id: "collection"}
    collection_read = await client.get(
        a.g(f"/collections/{collection.id}"), headers=a.headers
    )
    assert _values(collection_read.json()["tags"]) == {note.id: "collection"}

    wiki = await client.post(
        a.g("/wikis"),
        headers=a.headers,
        json={
            "initiative_id": a.initiative.id,
            "name": "Handbook",
            "tags": [{"tag_id": note.id, "value": "wiki"}],
        },
    )
    assert wiki.status_code == 201, wiki.text
    assert _values(wiki.json()["tags"]) == {note.id: "wiki"}
    created_page = await client.post(
        a.g(f"/wikis/{wiki.json()['id']}/pages"),
        headers=a.headers,
        json={"title": "First", "tags": [{"tag_id": note.id, "value": "page"}]},
    )
    assert created_page.status_code == 201, created_page.text
    assert _values(created_page.json()["tags"]) == {note.id: "page"}

    outsider = await create_user(session)
    await create_guild_membership(
        session, user=outsider, guild=a.guild, role=CommunityRole.member
    )
    refused = await client.post(
        a.g("/tasks"),
        headers=a.headers,
        json={
            "project_id": a.project.id,
            "title": "Named",
            "tags": [{"tag_id": owner.id, "value": outsider.id}],
        },
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "PERSON_CANNOT_READ"
    left = (await session.exec(select(Task).where(Task.title == "Named"))).all()
    assert left == []

    # An update carries them the same way: refused whole, the title unchanged.
    task = await create_task(session, a.project, title="Kept")
    edited = await client.patch(
        a.g(f"/tasks/{task.id}"),
        headers=a.headers,
        json={
            "title": "Renamed",
            "tags": [{"tag_id": owner.id, "value": outsider.id}],
        },
    )
    assert edited.status_code == 422, edited.text
    kept = await client.get(a.g(f"/tasks/{task.id}"), headers=a.headers)
    assert kept.json()["title"] == "Kept"
    edited = await client.patch(
        a.g(f"/tasks/{task.id}"),
        headers=a.headers,
        json={"title": "Renamed", "tags": [{"tag_id": note.id, "value": "task"}]},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["title"] == "Renamed"
    assert _values(edited.json()["tags"]) == {note.id: "task"}


# ---------------------------------------------------------------------------
# Tasks: an initiative's tags follow a task only within its initiative
# ---------------------------------------------------------------------------


async def test_a_task_carries_its_values_only_where_they_go(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Duplicated in its project, a task carries its tags' values but not a
    signature; moved to another initiative, it drops its initiative's tags.
    A project's properties are written beside its tags; a task moving to
    another project keeps each value whose property the new project has
    under the same name and type, on that project's, and loses the rest, and
    another project's property is not the task's to carry. A copied project
    brings its properties and values."""
    a, project = await _scene(TASKS, session, acting_user)
    word = await _tag(session, a, PropertyType.text, name="Word")
    # The copy was never signed.
    signature = await _tag(session, a, PropertyType.signature, name="Approved")
    original = await _make_task(session, a, project, "Orig")
    await _write(
        client,
        a,
        TASKS,
        original,
        [
            {"tag_id": word.id, "value": "carry"},
            {"tag_id": signature.id, "value": "Ada L."},
        ],
    )
    duplicated = await client.post(
        a.g(f"/tasks/{original}/duplicate"), headers=a.headers
    )
    assert duplicated.status_code == 201
    assert _values(duplicated.json()["tags"]).get(word.id) == "carry"
    assert len(await _stored(session, TASKS, duplicated.json()["id"])) == 1

    init_b = await create_initiative(session, a.guild, a.user, name="B")
    project_b = await create_project(session, init_b, a.user, name="PB")
    leaving = await _make_task(session, a, project, "Leaving")
    await _write(
        client, a, TASKS, leaving, [{"tag_id": word.id, "value": "beforeMove"}]
    )
    moved = await client.post(
        a.g(f"/tasks/{leaving}/move"),
        headers=a.headers,
        json={"target_project_id": project_b.id},
    )
    assert moved.status_code == 200
    assert await _stored(session, TASKS, leaving) == []

    here = await create_project(session, a.initiative, a.user, name="Here")
    there = await create_project(session, a.initiative, a.user, name="There")
    points = await create_property_definition(
        session, a.initiative, project=here, name="Points", type=PropertyType.number
    )
    phase = await create_property_definition(
        session, a.initiative, project=here, name="Phase", type=PropertyType.text
    )
    kept = await create_property_definition(
        session, a.initiative, project=there, name="points", type=PropertyType.number
    )
    await create_property_definition(
        session, a.initiative, project=there, name="Phase", type=PropertyType.date
    )
    mover = await _make_task(session, a, here, "Mover")
    elsewhere = await _write_properties(
        client, a, TASKS, mover, [{"property_id": kept.id, "value": 1}]
    )
    assert elsewhere.status_code == 404, elsewhere.text
    written = await _write_properties(
        client,
        a,
        TASKS,
        mover,
        [
            {"property_id": points.id, "value": 3},
            {"property_id": phase.id, "value": "QA"},
        ],
    )
    assert written.status_code == 200, written.text
    assert {(v["name"], v["owner_id"]) for v in written.json()["items"]} == {
        ("Points", here.id),
        ("Phase", here.id),
    }
    moved = await client.post(
        a.g(f"/tasks/{mover}/move"),
        headers=a.headers,
        json={"target_project_id": there.id},
    )
    assert moved.status_code == 200, moved.text
    assert _property_values(moved.json()["properties"]) == {kept.id: 3}

    source = await create_project(session, a.initiative, a.user, name="Source")
    effort = await create_property_definition(
        session, a.initiative, project=source, name="Effort", type=PropertyType.number
    )
    copied_task = await _make_task(session, a, source, "Copied")
    await _write_properties(
        client, a, TASKS, copied_task, [{"property_id": effort.id, "value": 5}]
    )
    copied = await client.post(
        a.g(f"/projects/{source.id}/duplicate"),
        headers=a.headers,
        json={"name": "Copy"},
    )
    assert copied.status_code == 201, copied.text
    listed = await client.get(
        a.g("/property-definitions"),
        headers=a.headers,
        params={"owner": "project", "owner_id": copied.json()["id"]},
    )
    assert listed.status_code == 200, listed.text
    (copy,) = listed.json()["items"]
    assert (copy["name"], copy["type"]) == ("Effort", "number")
    tasks = await session.exec(
        select(Task.id).where(Task.project_id == copied.json()["id"])
    )
    (task_copy,) = tasks.all()
    assert [
        (row.property_id, row.value_number)
        for row in await _stored_properties(session, TASKS, task_copy)
    ] == [(copy["id"], 5)]


# ---------------------------------------------------------------------------
# Files: their tag conditions, and copies
# ---------------------------------------------------------------------------


async def test_files_filter_by_a_number_and_carry_values_only_within_an_initiative(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """The file list filters by a number, and refuses a filter it cannot
    take — malformed, or past the five-predicate cap; the ids need not exist.
    A file duplicated in place carries its initiative's tags; one copied to
    another initiative drops them, and the original is untouched."""
    a, initiative = await _scene(FILES, session, acting_user)
    score = await _tag(session, a, PropertyType.number, name="Score")
    docs = [await _make_file(session, a, initiative, f"D{n}") for n in range(3)]
    for doc, value in zip(docs, [10, 20, 30]):
        await _write(client, a, FILES, doc, [{"tag_id": score.id, "value": value}])
    listed = await _listed(client, a, FILES, initiative, score.id, 20)
    assert listed & set(docs) == {docs[1]}

    unclear = [{"tag_id": score.id, "op": "is_null", "value": "yes"}]
    many = [{"tag_id": i, "op": "eq", "value": "x"} for i in range(1, 7)]
    for conditions in (
        "not-json",
        json.dumps(_conditions(many)),
        json.dumps(_conditions(unclear)),
    ):
        response = await client.get(
            a.g(f"/files?initiative_id={a.initiative.id}&conditions={conditions}"),
            headers=a.headers,
        )
        assert response.status_code == 400, conditions
        assert response.json()["code"] == "QUERY_INVALID_CONDITIONS"

    word = await _tag(session, a, PropertyType.text, name="Word")
    doc = await _make_file(session, a, initiative, "Src")
    await _write(client, a, FILES, doc, [{"tag_id": word.id, "value": "carryover"}])
    duplicated = await client.post(
        a.g(f"/files/{doc}/duplicate"), headers=a.headers, json={"name": "Dup"}
    )
    assert duplicated.status_code == 201
    assert _values(duplicated.json()["tags"]).get(word.id) == "carryover"
    rows = await _stored(session, FILES, duplicated.json()["id"])
    assert [row.tag_id for row in rows] == [word.id]

    init_b = await create_initiative(session, a.guild, a.user, name="B")
    copied = await client.post(
        a.g(f"/files/{doc}/duplicate"),
        headers=a.headers,
        json={"name": "Copied", "target_initiative_id": init_b.id},
    )
    assert copied.status_code == 201
    assert copied.json()["tags"] == []
    assert await _stored(session, FILES, copied.json()["id"]) == []
    # The original is untouched.
    assert len(await _stored(session, FILES, doc)) == 1


# ---------------------------------------------------------------------------
# Events: an attached-empty row, the read, ``is_null``, and the purge
# ---------------------------------------------------------------------------


async def test_an_event_keeps_reads_and_filters_its_values_until_the_purge(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A tag put on without a value keeps a row; an event's read embeds its
    values; ``is_null`` matches the unset. A soft-deleted initiative keeps
    its rows, so a restore brings everything back; the purge is what takes
    the values on its tools and sub-tools."""
    a, calendar = await _scene(EVENTS, session, acting_user)
    empty = await _tag(session, a, PropertyType.text, name="Empty")
    topic = await _tag(session, a, PropertyType.text, name="Topic")
    attached = await _make_event(session, a, calendar, "Attached")
    response = await _write(
        client, a, EVENTS, attached, [{"tag_id": empty.id, "value": None}]
    )
    assert response.status_code == 200
    assert len(await _stored(session, EVENTS, attached)) == 1

    with_value = await _make_event(session, a, calendar, "WithVal")
    without = await _make_event(session, a, calendar, "Blank")
    await _write(
        client, a, EVENTS, with_value, [{"tag_id": topic.id, "value": "onboarding"}]
    )
    read = await client.get(a.g(f"/calendar-events/{with_value}"), headers=a.headers)
    assert read.status_code == 200
    assert read.json()["tags"][0]["value"] == "onboarding"

    filters = json.dumps(
        _conditions([{"tag_id": topic.id, "op": "is_null", "value": True}])
    )
    response = await client.get(
        a.g(
            f"/calendar-entries?initiative_id={a.initiative.id}"
            f"&conditions={filters}&{_around_now()}"
        ),
        headers=a.headers,
    )
    assert response.status_code == 200, response.text
    listed = {item["id"] for item in response.json()["events"]}
    assert without in listed
    assert with_value not in listed

    wiki = await create_wiki(session, a.initiative, a.user)
    for row in (wiki, await create_wiki_page(session, wiki, a.user)):
        await assign_tag(session, row, topic, commit=True, value_text="hold")
    deleted = await client.delete(
        a.g(f"/initiatives/{a.initiative.id}"), headers=a.headers
    )
    assert deleted.status_code in (200, 204)
    assert len(await _stored(session, EVENTS, with_value)) == 1

    purged = await client.delete(
        a.g(f"/trash/initiative/{a.initiative.id}/purge"), headers=a.headers
    )
    assert purged.status_code == 204
    assert (await session.exec(select(TagValue))).all() == []
