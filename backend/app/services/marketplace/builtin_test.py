"""The listings this build ships, and which of them a deployment offers.

Two things are worth pinning down here.

The first is that every shipped manifest actually lands. Seeding logs a bad
manifest and moves on — the right call at boot, since one broken file must not
take the catalog with it, but it means a packaging mistake is silent. It was:
a listing shipped with a uid outside the alphabet and never appeared in the
catalog at all, and nothing failed. So the manifests are seeded here for real
and the result is counted.

The second is that the files are the whole truth. A listing dropped from the
build has to leave the shelf everywhere, or it lingers in the catalog of every
database that ever saw it — which is exactly what happened when the advanced
tool was removed and its listing stayed, offered, alongside its replacement.
Withdrawing has to be careful in the other direction too: a file this build
ships but cannot read or validate must never take its own listing down.
"""

import pathlib

import pytest
from sqlmodel import col, select

from app.models.platform.guild import CommunityRole
from app.models.platform.marketplace import MarketplaceListing
from app.models.tenant.calendar_event import CalendarEvent
from app.models.tenant.metadata import (
    MetadataDefinition,
    MetadataType,
    MetadataValue,
)
from app.models.tenant.task import Task, TaskType
from app.models.tenant.tool_layout import ToolLayout
from app.services.marketplace import catalog as catalog_service
from app.services.marketplace.builtin import (
    load_builtin_manifests,
    seed_builtin_listings,
)
from app.services.marketplace.definitions import (
    RESERVED_PUBLIC_ID_PREFIX,
    TOOL_LISTING_KINDS,
    normalize_listing_definition,
    normalize_publisher,
)
from app.services.query import resolve
from app.services.tenant.dashboard_definition import WIDGET_SPECS
from app.testing import route_session_to_guild, switch_tools

pytestmark = pytest.mark.always


async def _seeded(session) -> dict[str, MarketplaceListing]:
    listings = (await session.exec(select(MarketplaceListing))).all()
    return {listing.public_id: listing for listing in listings}


def _default_type(envelope: dict) -> str:
    """The type a listing's task is when it names none."""
    return next(t["name"] for t in envelope["task_types"] if t["is_default"])


def _listed_tasks(envelope: dict) -> list[tuple[str, bool, int, str]]:
    """Each task a project listing ships: its title, whether it repeats, how
    many property values it carries, and its type."""
    return sorted(
        (
            task["title"],
            task.get("recurrence") is not None,
            len(task["properties"]),
            task.get("type_name") or _default_type(envelope),
        )
        for task in envelope["tasks"]
    )


def _listed_layouts(envelope: dict) -> list[tuple[str, str | None]]:
    """Each layout a project listing ships, and the type a task page is for."""
    types = [t["name"] for t in envelope["task_types"]]
    return sorted(
        (
            layout["kind"],
            None
            if layout["kind"] != "task"
            else types[layout["task_type"] - 1]
            if layout.get("task_type")
            else _default_type(envelope),
        )
        for layout in envelope.get("layouts", [])
    )


async def _installed_tasks(session, guild_id: int, project_id: int):
    """The same of the tasks an install created."""
    await route_session_to_guild(session, guild_id)
    tasks = (
        await session.exec(select(Task).where(Task.project_id == project_id))
    ).all()
    valued = (
        await session.exec(
            select(MetadataValue.entity_id).where(
                MetadataValue.entity_type == "task",
                col(MetadataValue.entity_id).in_([task.id for task in tasks]),
            )
        )
    ).all()
    types = {
        task_type.id: task_type.name
        for task_type in (
            await session.exec(
                select(TaskType).where(TaskType.project_id == project_id)
            )
        ).all()
    }
    return sorted(
        (
            task.title,
            task.recurrence is not None,
            valued.count(task.id),
            types[task.task_type_id],
        )
        for task in tasks
    )


async def _installed_layouts(session, project_id: int):
    """The same of the layouts an install stored."""
    types = {
        task_type.id: task_type.name
        for task_type in (
            await session.exec(
                select(TaskType).where(TaskType.project_id == project_id)
            )
        ).all()
    }
    rows = await session.exec(
        select(ToolLayout.kind, ToolLayout.task_type_id).where(
            ToolLayout.tool_id == project_id
        )
    )
    return sorted(
        (kind, None if task_type_id is None else types[task_type_id])
        for kind, task_type_id in rows.all()
    )


def _listed_events(envelope: dict) -> list[tuple[str, str, bool]]:
    """Each event a calendar listing ships: its title, the day it starts and
    whether it lasts all day."""
    return sorted(
        (event["title"], event["start_at"][:10], event.get("all_day", False))
        for event in envelope["events"]
    )


async def _installed_events(session, guild_id: int, calendar_id: int):
    """The same of the events an install created."""
    await route_session_to_guild(session, guild_id)
    events = (
        await session.exec(
            select(CalendarEvent).where(CalendarEvent.calendar_id == calendar_id)
        )
    ).all()
    return sorted(
        (event.title, event.start_at.date().isoformat(), event.all_day)
        for event in events
    )


async def _initiative_metadata(session, initiative_id: int) -> list[str]:
    """The names of the initiative's own metadata."""
    rows = await session.exec(
        select(MetadataDefinition.name).where(
            MetadataDefinition.of_initiative(initiative_id)
        )
    )
    return list(rows.all())


class TestShippedManifests:
    def test_every_shipped_project_has_its_own_types_and_their_pages(self):
        """A project listing without types installs the four every new project
        starts with, which name nothing the project is for. Each type it lists
        is laid out for what it is, and the blank and the example agree."""
        for manifest in load_builtin_manifests():
            if manifest["kind"] != "project":
                continue
            envelopes = [manifest["definition"], manifest.get("example")]
            for envelope in filter(None, envelopes):
                types = envelope.get("task_types") or []
                assert types, manifest["public_id"]
                pages = {
                    layout.get("task_type")
                    for layout in envelope["layouts"]
                    if layout["kind"] == "task"
                }
                assert pages == set(range(1, len(types) + 1)), manifest["public_id"]
                names = {t["name"] for t in types}
                assert {task.get("type_name") for task in envelope["tasks"]} <= names, (
                    manifest["public_id"]
                )
            if manifest.get("example"):
                for key in ("task_types", "layouts", "task_statuses"):
                    assert manifest["definition"][key] == manifest["example"][key], (
                        manifest["public_id"],
                        key,
                    )

    async def test_every_shipped_manifest_passes_the_validator(self):
        """The manifest-level checks, on every file, with no database in the way.

        Seeding logs and skips a manifest it cannot accept, so a shipped file
        that stopped validating would be missing from the catalog rather than
        loud. This runs the same checks directly, which is also what makes the
        author requirement real for the listings we ship rather than only for
        the ones other people write.
        """
        manifests = list(load_builtin_manifests())
        assert manifests, "no manifests ship with this build"

        for manifest in manifests:
            public_id = manifest.get("public_id", "?")
            publisher = normalize_publisher(manifest.get("publisher"))
            assert publisher, f"{public_id} ships without a publisher"
            normalize_listing_definition(
                manifest.get("kind", ""), manifest.get("definition")
            )
            # Everything shipped here is, by definition, shipped here.
            assert public_id.startswith(RESERVED_PUBLIC_ID_PREFIX), (
                f"{public_id} is a built-in and should publish under "
                f"{RESERVED_PUBLIC_ID_PREFIX}*"
            )

    async def test_every_shipped_dashboard_asks_something_the_surface_runs(self):
        """The statements, and the options beside them.

        ``normalize_listing_definition`` reads a definition's shape and stops
        there: it does not check that an option is one the widget offers, and a
        widget drawing nothing because its option was invented is a tile that
        looks broken to whoever installed it. The statements it does check —
        but only in passing, and it is worth saying plainly what a shipped
        dashboard promises, because a refused one is an error on every tile in
        every guild that took it.
        """
        for manifest in load_builtin_manifests():
            if manifest.get("kind") != "dashboard":
                continue
            public_id = manifest.get("public_id", "?")
            for widget in manifest["definition"]["widgets"]:
                spec = WIDGET_SPECS[widget["type"]]
                for key, value in (widget.get("options") or {}).items():
                    offered = spec.options.get(key)
                    assert offered is not None, (
                        f"{public_id}/{widget['id']}: {widget['type']} has no "
                        f"option {key!r}"
                    )
                    # A number or a day (a target) has no list to be on.
                    assert offered.kind != "choice" or value in offered.values, (
                        f"{public_id}/{widget['id']}: {widget['type']}.{key} "
                        f"={value!r}, not one of {list(offered.values)}"
                    )
                binding = widget["binding"]
                assert binding.get("source") == "query", (
                    f"{public_id}/{widget['id']} binds to {binding.get('source')!r}, "
                    "which no shipped dashboard should"
                )
                # A tile that returns fewer columns than its widget requires
                # draws nothing at all — the table fallback, on a dashboard
                # somebody installed expecting a chart.
                required = [slot for slot in spec.shape if slot.required]
                columns = resolve(binding["sql"]).column_types
                assert len(columns) >= len(required), (
                    f"{public_id}/{widget['id']}: {widget['type']} "
                    f"needs {len(required)} columns, the statement returns "
                    f"{len(columns)}"
                )

    async def test_every_shipped_dashboard_has_the_picture_it_names(self):
        """The avatar is a file in the web build, and a listing naming one that
        is not there shows a broken image on the marketplace shelf."""
        assets = pathlib.Path(__file__).resolve().parents[4] / "frontend" / "public"
        for manifest in load_builtin_manifests():
            avatar = manifest.get("avatar_url") or ""
            if not avatar.startswith("/"):
                continue
            assert (assets / avatar.lstrip("/")).is_file(), (
                f"{manifest['public_id']} names {avatar}, which this build does "
                "not ship"
            )

    async def test_every_shipped_manifest_seeds(self, session):
        """Not "seeding did not raise" — seeding logs and skips. Every file on
        disk has to end up as a row."""
        expected = {m["public_id"] for m in load_builtin_manifests()}
        assert expected, "no manifests ship with this build"

        landed = await seed_builtin_listings(session)
        await session.commit()

        assert landed == len(expected)
        assert set((await _seeded(session)).keys()) == expected

        # A built-in ships inside the app that renders it, so there is no build
        # on which it is offered but refused: a version floor naming a release
        # that has not happened yet would put every listing in exactly that state.
        for listing in (await _seeded(session)).values():
            version = await catalog_service.resolve_installable_version(
                session, listing
            )
            assert version is not None, f"{listing.public_id} is not installable"

    async def test_every_shipped_tool_listing_installs(
        self, client, acting_user, session
    ):
        """Validating reads a listing's shape; only installing runs the
        importer, which is what places its repeat rules and select values, and
        drops one it cannot read rather than refusing the install."""
        await seed_builtin_listings(session)
        await session.commit()
        actor = await acting_user(guild_role=CommunityRole.member, initiative=True)
        await switch_tools(
            session, actor.initiative, dict.fromkeys(TOOL_LISTING_KINDS.values(), True)
        )

        for manifest in load_builtin_manifests():
            if manifest["kind"] not in TOOL_LISTING_KINDS:
                continue
            for start_from in (
                ("blank", "example") if manifest.get("example") else ("blank",)
            ):
                response = await client.post(
                    actor.g(f"/marketplace/listings/by-uid/{manifest['uid']}/install"),
                    json={
                        "initiative_id": actor.initiative.id,
                        "start_from": start_from,
                    },
                    headers=actor.headers,
                )
                assert response.status_code == 201, (
                    manifest["public_id"],
                    start_from,
                    response.text,
                )
                if manifest["kind"] == "project":
                    shipped = manifest[
                        "example" if start_from == "example" else "definition"
                    ]
                    project_id = response.json()["result"]["entity_id"]
                    installed = await _installed_tasks(
                        session, actor.guild.id, project_id
                    )
                    assert installed == _listed_tasks(shipped), (
                        manifest["public_id"],
                        start_from,
                    )
                    # An import leaves out a layout it cannot keep, so each one
                    # listed has to land, a task page on the type it is for.
                    assert await _installed_layouts(
                        session, project_id
                    ) == _listed_layouts(shipped), (manifest["public_id"], start_from)
                if manifest["kind"] == "calendar":
                    # A calendar keeps its dates: every event lands on the day
                    # the listing names, whatever day it was installed on.
                    calendar_id = response.json()["result"]["entity_id"]
                    assert await _installed_events(
                        session, actor.guild.id, calendar_id
                    ) == _listed_events(manifest["definition"]), manifest["public_id"]
        # A ready-made project's fields are its own properties: installing
        # every one adds nothing to the initiative's metadata.
        assert await _initiative_metadata(session, actor.initiative.id) == []

    async def test_a_shipped_project_brings_its_own_properties(
        self, client, acting_user, session
    ):
        """Installing a ready-made project makes its fields on the project,
        none among the initiative's metadata, with the example's values on its
        tasks, money in its currency, and its layouts naming them."""
        manifest = next(
            m
            for m in load_builtin_manifests()
            if m["public_id"] == "core.sales-pipeline"
        )
        await catalog_service.upsert_listing(session, manifest, source="builtin")
        await session.commit()
        actor = await acting_user(guild_role=CommunityRole.member, initiative=True)

        response = await client.post(
            actor.g(f"/marketplace/listings/by-uid/{manifest['uid']}/install"),
            json={"initiative_id": actor.initiative.id, "start_from": "example"},
            headers=actor.headers,
        )
        assert response.status_code == 201, response.text
        project_id = response.json()["result"]["entity_id"]

        await route_session_to_guild(session, actor.guild.id)
        made = {
            defn.name: defn
            for defn in await session.exec(
                select(MetadataDefinition).where(
                    MetadataDefinition.project_id == project_id
                )
            )
        }
        assert set(made) == {"Company", "Contact", "Value", "Next step", "Source"}
        assert await _initiative_metadata(session, actor.initiative.id) == []
        value = made["Value"]
        assert (value.type, value.currency) == (MetadataType.currency, "USD")
        deal = (
            await session.exec(
                select(Task.id).where(
                    Task.project_id == project_id, Task.title == "Copper Kettle Café"
                )
            )
        ).one()
        amounts = await session.exec(
            select(MetadataValue.value_number).where(
                MetadataValue.entity_type == "task",
                MetadataValue.entity_id == deal,
                MetadataValue.property_id == value.id,
            )
        )
        assert amounts.all() == [1200]
        table = (
            await session.exec(
                select(ToolLayout.definition).where(
                    ToolLayout.tool == "project",
                    ToolLayout.tool_id == project_id,
                    ToolLayout.kind == "table",
                )
            )
        ).one()
        assert f"property:{value.id}" in table["columns"]


class TestWithdrawingWhatIsNoLongerShipped:
    """The catalog follows the files, in both directions."""

    async def _seed_dir(self, tmp_path, manifests: list[dict]) -> None:
        import json

        for manifest in manifests:
            (tmp_path / f"{manifest['public_id']}.json").write_text(
                json.dumps(manifest), encoding="utf-8"
            )

    def _manifest(self, *, uid: str, public_id: str) -> dict:
        return {
            "uid": uid,
            "public_id": public_id,
            "kind": "plugin",
            "name": public_id,
            "publisher": "Tests",
            "description": "A shipped listing.",
            "version": "1.0.0",
            "definition": {"plugin_kind": "tool_instance", "tool": "calendar"},
        }

    async def test_a_listing_dropped_from_the_build_leaves_the_shelf(
        self, session, tmp_path
    ):
        keep = self._manifest(uid="KEEP0000000001", public_id="core.keep")
        drop = self._manifest(uid="DRPX0000000001", public_id="core.drop")
        await self._seed_dir(tmp_path, [keep, drop])
        await seed_builtin_listings(session, tmp_path)
        assert (await _seeded(session))["core.drop"].available is True

        # The next build ships only one of them.
        (tmp_path / "core.drop.json").unlink()
        await seed_builtin_listings(session, tmp_path)

        listings = await _seeded(session)
        assert listings["core.keep"].available is True
        # Withdrawn, not deleted: an install that pinned it still resolves.
        assert listings["core.drop"].available is False

    async def test_a_listing_that_fails_to_validate_is_not_withdrawn(
        self, session, tmp_path
    ):
        """A packaging bug must not become data loss. The file still ships, so
        the listing it replaces stays on the shelf while someone fixes it."""
        good = self._manifest(uid="KEEP0000000002", public_id="core.keep2")
        await self._seed_dir(tmp_path, [good])
        await seed_builtin_listings(session, tmp_path)

        broken = {**good, "definition": {"plugin_kind": "nonsense"}}
        await self._seed_dir(tmp_path, [broken])
        await seed_builtin_listings(session, tmp_path)

        assert (await _seeded(session))["core.keep2"].available is True

    async def test_an_unreadable_file_withdraws_nothing_at_all(self, session, tmp_path):
        """One corrupt file leaves no uid behind, so sweeping on what was read
        would withdraw listings this build does ship. The pass is skipped."""
        first = self._manifest(uid="KEEP0000000003", public_id="core.keep3")
        second = self._manifest(uid="KEEP0000000004", public_id="core.keep4")
        await self._seed_dir(tmp_path, [first, second])
        await seed_builtin_listings(session, tmp_path)

        (tmp_path / "core.keep4.json").write_text("{ not json", encoding="utf-8")
        await seed_builtin_listings(session, tmp_path)

        listings = await _seeded(session)
        assert listings["core.keep3"].available is True
        assert listings["core.keep4"].available is True

    def _bundling_manifest(self, *, uid: str, public_id: str, dash_uid: str) -> dict:
        """A service plug-in that ships a dashboard arranged from its own widgets."""
        endpoint = f"plugin.{public_id}.open-items"
        return {
            "uid": uid,
            "public_id": public_id,
            "kind": "plugin",
            "name": public_id,
            "publisher": "Tests",
            "description": "A shipped plug-in with a dashboard.",
            "version": "1.0.0",
            "definition": {
                "plugin_kind": "service",
                "service": {"public_id": public_id, "protocol": 1},
                "features": ["endpoints", "widgets", "dashboards"],
                "endpoints": [{"id": endpoint, "direction": "read"}],
                "widgets": [
                    {
                        "id": "open-items",
                        "meta": {"name": {"en": "Open items"}},
                        "module_source": "export default () => ({});",
                        "endpoints": [endpoint],
                    }
                ],
                "dashboards": [
                    {
                        "uid": dash_uid,
                        "public_id": f"{public_id}-overview",
                        "name": "Overview",
                        "widgets": [
                            {
                                "type": "open-items",
                                "binding": {"endpoint_id": endpoint},
                            }
                        ],
                    }
                ],
            },
        }

    async def test_a_bundled_dashboard_is_claimed_by_the_pass_that_publishes_it(
        self, session, tmp_path
    ):
        """Its uid lives inside its plug-in's manifest, so the sweep has to read the
        manifest to know the build still ships it."""
        await self._seed_dir(
            tmp_path,
            [
                self._bundling_manifest(
                    uid="BNDAPP00000001",
                    public_id="core.bundler",
                    dash_uid="DASHB0ARD00002",
                )
            ],
        )
        await seed_builtin_listings(session, tmp_path)

        listings = await _seeded(session)
        assert listings["core.bundler"].available is True
        assert listings["core.bundler-overview"].available is True

        # Dropping the bundling plug-in withdraws its dashboard with it.
        (tmp_path / "core.bundler.json").unlink()
        await seed_builtin_listings(session, tmp_path)

        listings = await _seeded(session)
        assert listings["core.bundler"].available is False
        assert listings["core.bundler-overview"].available is False

    async def test_an_operator_listing_is_not_this_build_to_withdraw(
        self, session, tmp_path
    ):
        """Only shipped listings follow the files. What an operator added is
        theirs, and a build that ships nothing must not clear their catalog."""
        theirs = self._manifest(uid="ACME0000000001", public_id="acme.theirs")
        await catalog_service.upsert_listing(session, theirs, source="operator")
        await seed_builtin_listings(session, tmp_path)

        assert (await _seeded(session))["acme.theirs"].available is True
