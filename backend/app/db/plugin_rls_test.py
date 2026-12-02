"""Which guild tables a plug-in reaches, checked against the models."""

from __future__ import annotations

from sqlmodel import SQLModel

from app.core.plugin_scopes import PluginScopeResource
from app.db import base  # noqa: F401  # populates SQLModel.metadata with every table
from app.db.plugin_rls import PLUGIN_TABLE_ACCESS, PluginTableKind
from app.db.tenancy import GUILD_SCOPED_TABLES


def test_every_table_named_is_a_guild_table_that_exists():
    """Every entry names a guild table the models declare."""
    for table in PLUGIN_TABLE_ACCESS:
        assert table in SQLModel.metadata.tables, table
        assert table in GUILD_SCOPED_TABLES, table


def test_each_kind_of_table_is_reached_as_it_should_be():
    """Content answers to the scope of what it belongs to, and is written;
    the initiative structure is read only; administration and personal state
    are out of reach; and side effects are never written directly."""
    for table, resource in [
        ("projects", "projects"),
        ("tasks", "projects"),
        ("task_assignees", "projects"),
        ("calendar_event_attendees", "calendars"),
        ("comments", "comments"),
        ("tags", "tags"),
    ]:
        access = PLUGIN_TABLE_ACCESS[table]
        assert access.kind is PluginTableKind.scoped, table
        assert access.resource is PluginScopeResource(resource), table
        assert access.writable, table
    for table in ("initiatives", "initiative_members"):
        assert not PLUGIN_TABLE_ACCESS[table].writable, table
    reached = {
        "guild_settings",
        "guild_plugins",
        "initiative_rules",
        "personal_items",
        "post_reads",
        "intake_cases",
    } & set(PLUGIN_TABLE_ACCESS)
    assert not reached, reached
    for table in ("event_outbox", "uploads"):
        access = PLUGIN_TABLE_ACCESS[table]
        assert access.kind is PluginTableKind.side_effect, table
        assert not access.writable, table
