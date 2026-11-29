"""Tests for the dashboard endpoints — CRUD, sharing, and the authorization
gates (feature gate, role create gate, DAC levels, initiative isolation).

The dashboard-specific concern beyond the usual tool contract: sharing a
dashboard shares the canvas, never the data it displays, and no endpoint
accepts anything that would let a definition write.
"""

import pytest
from httpx2 import AsyncClient
from sqlalchemy.exc import IntegrityError
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.messages import DashboardMessages, GuildMessages, KindMessages
from app.core.tools import Tool
from app.models.platform.guild import AdminSurface, CommunityRole
from app.models.tenant.custom_role import CustomRole, CustomRoleMember
from app.models.tenant.dashboard import Dashboard
from app.models.tenant.resource_grant import ResourceAccessLevel
from app.testing import (
    create_dashboard,
    create_guild_plugin,
    create_project,
    create_resource_grant,
    route_session_to_guild,
    strip_non_owner_grants,
    switch_tools,
)


def _stat_definition() -> dict:
    return {
        "widgets": [
            {
                "id": "w1",
                "type": "stat",
                "title": "Open bugs",
                "binding": {
                    "source": "query",
                    "sql": "SELECT count(*) AS n FROM tasks",
                },
            }
        ]
    }


async def _dashboards_enabled(session: AsyncSession, initiative) -> None:
    await switch_tools(session, initiative, {Tool.dashboard: True})


async def test_canvas_retains_sql_calendar_date_kind(client, session, acting_user):
    actor = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await _dashboards_enabled(session, actor.initiative)
    await create_project(session, actor.initiative, actor.user)
    dashboard = await create_dashboard(
        session,
        actor.initiative,
        actor.user,
        definition={
            "widgets": [
                {
                    "id": "dates",
                    "type": "table",
                    "binding": {
                        "source": "query",
                        "sql": (
                            "SELECT date '2026-08-03' AS day,"
                            " timestamptz '2026-08-03T00:00:00Z' AS at"
                            " FROM projects LIMIT 1"
                        ),
                    },
                }
            ]
        },
    )
    response = await client.get(
        actor.g(f"/dashboards/{dashboard.id}/data"), headers=actor.headers
    )
    assert response.status_code == 200, response.text
    result = response.json()["widgets"]["dates"]["result"]
    assert [column["date_only"] for column in result["columns"]] == [True, False]
    assert result["rows"] == [[1785715200000, 1785715200000]]


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------


async def test_create_dashboard(client: AsyncClient, acting_user, session):
    """Creating a dashboard stores a normalized definition and seeds the
    creator's owner grant plus the default all-members read grant."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await _dashboards_enabled(session, a.initiative)

    response = await client.post(
        a.g("/dashboards/"),
        headers=a.headers,
        json={
            "name": "Delivery",
            "description": "Release health",
            "initiative_id": a.initiative.id,
            "definition": _stat_definition(),
        },
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["name"] == "Delivery"
    # Canonicalized on the way in.
    assert body["definition"]["schema_version"] == 1
    assert body["definition"]["kind"] == "dashboard"
    assert body["definition"]["widgets"][0]["type"] == "stat"
    assert body["can"]["delete"] is True
    assert body["listing_uid"] is None


async def test_create_rejects_unknown_widget_type(
    client: AsyncClient, acting_user, session
):
    """A definition naming a widget we don't render is refused, not stored."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await _dashboards_enabled(session, a.initiative)

    response = await client.post(
        a.g("/dashboards/"),
        headers=a.headers,
        json={
            "name": "Bad",
            "initiative_id": a.initiative.id,
            "definition": {
                "widgets": [
                    {
                        "type": "iframe",
                        "binding": {
                            "source": "query",
                            "sql": "SELECT count(*) AS n FROM tasks",
                        },
                    }
                ]
            },
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "DASHBOARD_WIDGET_TYPE_UNKNOWN"


async def test_create_requires_feature_enabled(
    client: AsyncClient, acting_user, session
):
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    # The factory switches every tool on, so a test about one being OFF
    # turns it off.
    await switch_tools(session, a.initiative, {Tool.dashboard: False})

    response = await client.post(
        a.g("/dashboards/"),
        headers=a.headers,
        json={"name": "Nope", "initiative_id": a.initiative.id},
    )

    assert response.status_code == 403
    assert response.json() == Tool.dashboard.disabled().body


async def test_list_and_read_dashboard(client: AsyncClient, acting_user, session):
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await _dashboards_enabled(session, a.initiative)
    dashboard = await create_dashboard(session, a.initiative, a.user, name="Ops")

    listing = await client.get(a.g("/dashboards/"), headers=a.headers)
    assert listing.status_code == 200
    assert [d["name"] for d in listing.json()["items"]] == ["Ops"]
    # The list omits the canvas body — only the detail read carries it.
    assert "definition" not in listing.json()["items"][0]
    assert listing.json()["items"][0]["preview"] is None

    # Asked for previews, the list carries each canvas for its card.
    previewed = await client.get(
        a.g("/dashboards/"), headers=a.headers, params={"include_preview": True}
    )
    preview = previewed.json()["items"][0]["preview"]
    assert preview["definition"]["widgets"][0]["type"] == "stat"
    # Its widgets draw from sample data, so the list answers none of them.
    assert set(preview) == {"definition", "config"}

    detail = await client.get(a.g(f"/dashboards/{dashboard.id}"), headers=a.headers)
    assert detail.status_code == 200
    assert detail.json()["definition"]["widgets"][0]["type"] == "stat"


async def test_update_definition_revalidates(client: AsyncClient, acting_user, session):
    """Re-authoring the canvas is the one write a dashboard has, and it goes
    through the same validator as create."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await _dashboards_enabled(session, a.initiative)
    dashboard = await create_dashboard(session, a.initiative, a.user)

    ok = await client.patch(
        a.g(f"/dashboards/{dashboard.id}"),
        headers=a.headers,
        json={
            "definition": {
                "widgets": [
                    {
                        "id": "chart1",
                        "type": "line_chart",
                        "binding": {
                            "source": "query",
                            "sql": "SELECT count(*) AS n FROM tasks",
                        },
                    }
                ]
            }
        },
    )
    assert ok.status_code == 200, ok.text
    widget = ok.json()["definition"]["widgets"][0]
    # Presets are stored resolved: the renderer only ever sees a primitive,
    # with the preset's name kept as a label.
    assert (widget["type"], widget["preset"]) == ("chart", "line_chart")
    assert widget["options"]["mark"] == "line"

    bad = await client.patch(
        a.g(f"/dashboards/{dashboard.id}"),
        headers=a.headers,
        json={
            "definition": {
                "widgets": [
                    {
                        "type": "stat",
                        "binding": {
                            "source": "query",
                            "sql": "SELECT secret FROM pg_shadow",
                        },
                    }
                ]
            }
        },
    )
    assert bad.status_code == 422
    assert bad.json()["detail"] == "QUERY_UNKNOWN_RELATION"


async def test_config_for_removed_widget_is_dropped(
    client: AsyncClient, acting_user, session
):
    """Config can't outlive the widget it configures."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await _dashboards_enabled(session, a.initiative)
    dashboard = await create_dashboard(session, a.initiative, a.user)

    response = await client.patch(
        a.g(f"/dashboards/{dashboard.id}"),
        headers=a.headers,
        json={
            "definition": {
                "widgets": [
                    {
                        "id": "kept",
                        "type": "stat",
                        "binding": {
                            "source": "query",
                            "sql": "SELECT count(*) AS n FROM tasks",
                        },
                    }
                ]
            },
            "config": {
                "widgets": {"kept": {"counter_id": 7}, "gone": {"counter_id": 9}}
            },
        },
    )

    assert response.status_code == 200, response.text
    assert response.json()["config"] == {"widgets": {"kept": {"counter_id": 7}}}


async def test_delete_dashboard(client: AsyncClient, acting_user, session):
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await _dashboards_enabled(session, a.initiative)
    dashboard = await create_dashboard(session, a.initiative, a.user)

    response = await client.delete(
        a.g(f"/dashboards/{dashboard.id}"), headers=a.headers
    )
    assert response.status_code == 204

    listing = await client.get(a.g("/dashboards/"), headers=a.headers)
    assert listing.json()["items"] == []


# ---------------------------------------------------------------------------
# Authorization
# ---------------------------------------------------------------------------


async def test_member_without_create_permission_is_refused(
    client: AsyncClient, acting_user, session
):
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await _dashboards_enabled(session, a.initiative)
    b = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )

    response = await client.post(
        b.g("/dashboards/"),
        headers=b.headers,
        json={"name": "Mine", "initiative_id": a.initiative.id},
    )

    assert response.status_code == 403


async def test_unshared_dashboard_is_invisible_to_other_members(
    client: AsyncClient, acting_user, session
):
    """DAC is the final gate: a co-member who holds no grant can neither list
    nor read it."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await _dashboards_enabled(session, a.initiative)
    dashboard = await create_dashboard(session, a.initiative, a.user)
    await strip_non_owner_grants(session, dashboard, a.user.id)

    b = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )

    listing = await client.get(b.g("/dashboards/"), headers=b.headers)
    assert listing.status_code == 200
    assert listing.json()["items"] == []

    detail = await client.get(b.g(f"/dashboards/{dashboard.id}"), headers=b.headers)
    assert detail.status_code in (403, 404)


async def test_read_grant_cannot_write(client: AsyncClient, acting_user, session):
    """A viewer may look at the canvas but not re-author it."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await _dashboards_enabled(session, a.initiative)
    dashboard = await create_dashboard(session, a.initiative, a.user)

    b = await acting_user(
        guild_role=CommunityRole.member,
        guild=a.guild,
        initiative=a.initiative,
        initiative_role="member",
    )

    assert (
        await client.get(b.g(f"/dashboards/{dashboard.id}"), headers=b.headers)
    ).status_code == 200

    response = await client.patch(
        b.g(f"/dashboards/{dashboard.id}"),
        headers=b.headers,
        json={"name": "Hijacked"},
    )
    assert response.status_code == 403


async def test_non_member_of_initiative_cannot_see_dashboard(
    client: AsyncClient, acting_user, session
):
    """Initiative isolation is the hard boundary — a guild member outside the
    initiative gets nothing, even with a guild role."""
    a = await acting_user(guild_role=CommunityRole.admin, initiative=True)
    await _dashboards_enabled(session, a.initiative)
    dashboard = await create_dashboard(session, a.initiative, a.user)

    b = await acting_user(guild_role=CommunityRole.member, guild=a.guild)

    response = await client.get(b.g(f"/dashboards/{dashboard.id}"), headers=b.headers)
    assert response.status_code in (403, 404)


# --- widget catalog --------------------------------------------------------
#
# The catalog is what stops the editor's palette from carrying a second copy of
# the widget vocabulary, so its job is to be a faithful projection of
# WIDGET_SPECS rather than a hand-maintained list.


async def test_widget_catalog_projects_the_registry(
    client: AsyncClient, acting_user
) -> None:
    from app.services.tenant.dashboard_definition import WIDGET_PRESETS, WIDGET_SPECS

    """The literal route wins over ``/{dashboard_id}``. A preset names a
    primitive the palette serves, or it would be an unrenderable entry."""
    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    response = await client.get(a.g("/dashboards/widget-catalog"), headers=a.headers)
    assert response.status_code == 200
    body = response.json()

    assert {entry["type"] for entry in body["widgets"]} == set(WIDGET_SPECS)
    assert {entry["name"] for entry in body["presets"]} == set(WIDGET_PRESETS)
    for preset in body["presets"]:
        assert preset["primitive"] in WIDGET_SPECS

    for entry in body["widgets"]:
        spec = WIDGET_SPECS[entry["type"]]
        assert (entry["min_w"], entry["min_h"]) == (spec.min_w, spec.min_h)
        assert (entry["default_w"], entry["default_h"]) == (
            spec.default_w,
            spec.default_h,
        )
        # Served in declared order, because inference walks the slots in it.
        assert [slot["name"] for slot in entry["shape"]] == [
            slot.name for slot in spec.shape
        ]
        for served, slot in zip(entry["shape"], spec.shape):
            assert set(served["types"]) == {kind.value for kind in slot.types}
            assert served["required"] is slot.required
            assert served["repeatable"] is slot.repeatable
        assert {option["key"] for option in entry["options"]} == set(spec.options)
        for option in entry["options"]:
            declared = spec.options[option["key"]]
            # Served in declared order, not sorted: a time scale reads
            # day -> quarter, and the default is stated rather than taken from
            # whichever value happens to sort first.
            assert option["values"] == list(declared.values)
            assert option["default"] == declared.default
            assert option["kind"] == declared.kind


async def test_widget_catalog_requires_guild_membership(
    client: AsyncClient, acting_user, session
) -> None:
    """Static metadata, but still addressed inside a guild — an outsider gets
    the same 403 every other dashboard route gives."""
    from app.testing import create_guild

    a = await acting_user(guild_role=CommunityRole.member, initiative=True)
    other = await create_guild(session)
    response = await client.get(
        f"/api/v1/c/{other.id}/dashboards/widget-catalog", headers=a.headers
    )
    assert response.status_code == 403


# ---------------------------------------------------------------------------
# Community dashboards
# ---------------------------------------------------------------------------


async def install_dashboards_plugin(session: AsyncSession, guild, creator):
    """The community dashboards plug-in, which holds a community's dashboards."""
    return await create_guild_plugin(
        session,
        guild,
        creator,
        definition={"plugin_kind": "tool_instance", "tool": "dashboard"},
        name="Community dashboards",
        plugin_kind="tool_instance",
    )


async def _community_dashboard(client: AsyncClient, actor, name: str = "All") -> int:
    response = await client.post(
        actor.g("/dashboards/"),
        headers=actor.headers,
        json={"name": name, "definition": _stat_definition()},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def test_a_community_dashboard_is_made_by_whoever_holds_the_job(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """With no initiative a dashboard belongs to the community: making one
    takes the Community dashboards job and the plug-in, whose install owns
    it."""
    admin = await acting_user(guild_role=CommunityRole.admin)
    member = await acting_user(guild_role=CommunityRole.member, guild=admin.guild)
    body = {"name": "Across the community", "definition": _stat_definition()}

    no_plugin = await client.post(
        admin.g("/dashboards/"), headers=admin.headers, json=body
    )
    assert no_plugin.status_code == 403
    assert no_plugin.json()["detail"] == KindMessages.COMMUNITY_PLUGIN_REQUIRED

    plugin = await install_dashboards_plugin(session, admin.guild, admin.user)
    no_job = await client.post(
        member.g("/dashboards/"), headers=member.headers, json=body
    )
    assert no_job.status_code == 403
    assert no_job.json()["detail"] == GuildMessages.COMMUNITY_ADMIN_REQUIRED

    await route_session_to_guild(session, admin.guild.id)
    role = CustomRole(
        name="Dashboards",
        base_rung=CommunityRole.member.value,
        surfaces=[AdminSurface.community_dashboards.value],
    )
    session.add(role)
    await session.flush()
    session.add(CustomRoleMember(user_id=member.user.id, role_id=role.id))
    await session.commit()

    made = await client.post(
        member.g("/dashboards/"), headers=member.headers, json=body
    )
    assert made.status_code == 201, made.text
    assert made.json()["initiative_id"] is None
    listed = await client.get(admin.g(f"/plugins/{plugin.id}"), headers=admin.headers)
    assert listed.json()["artifacts"] == [
        {"type": "dashboard", "id": made.json()["id"]}
    ]


async def test_a_community_dashboard_always_answers_as_its_viewer(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """It has no initiative to run as: the API refuses the mode, and so does
    the table."""
    admin = await acting_user(guild_role=CommunityRole.admin)
    await install_dashboards_plugin(session, admin.guild, admin.user)
    dashboard_id = await _community_dashboard(client, admin)

    read = await client.get(
        admin.g(f"/dashboards/{dashboard_id}"), headers=admin.headers
    )
    assert read.json()["can_run_as_initiative"] is False
    refused = await client.put(
        admin.g(f"/dashboards/{dashboard_id}/view-mode"),
        headers=admin.headers,
        json={"mode": "initiative"},
    )
    assert refused.status_code == 403
    assert refused.json()["detail"] == DashboardMessages.VIEW_MODE_NOT_ALLOWED

    await route_session_to_guild(session, admin.guild.id)
    row = await session.get(Dashboard, dashboard_id)
    assert row is not None
    row.view_mode = "initiative"
    session.add(row)
    with pytest.raises(IntegrityError):
        await session.commit()
    await session.rollback()


async def test_a_write_grant_changes_that_community_dashboard_alone(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A dashboard holds nothing but its canvas, so a write grant on one
    changes it, and only it."""
    admin = await acting_user(guild_role=CommunityRole.admin)
    await install_dashboards_plugin(session, admin.guild, admin.user)
    granted_id = await _community_dashboard(client, admin, "Granted")
    other_id = await _community_dashboard(client, admin, "Other")
    member = await acting_user(guild_role=CommunityRole.member, guild=admin.guild)

    await route_session_to_guild(session, admin.guild.id)
    granted = await session.get(Dashboard, granted_id)
    await create_resource_grant(
        session, granted, level=ResourceAccessLevel.write, user=member.user
    )

    changed = await client.patch(
        member.g(f"/dashboards/{granted_id}"),
        headers=member.headers,
        json={"name": "Renamed"},
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["name"] == "Renamed"
    unchanged = await client.patch(
        member.g(f"/dashboards/{other_id}"),
        headers=member.headers,
        json={"name": "Renamed"},
    )
    assert unchanged.status_code == 403
