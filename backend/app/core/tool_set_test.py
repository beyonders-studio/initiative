"""The tool set the community's rules are rendered from."""

from dataclasses import replace

import pytest
from sqlalchemy import Column, ForeignKey, Integer, MetaData, Table
from sqlmodel import SQLModel

from app.core.tool_set import BUILTIN_TOOLS, ToolSet
from app.core.tools import (
    COMMENT_TARGETS,
    CONTENT_KINDS,
    PROPERTY_ITEM_KINDS,
    Kind,
    Tool,
)
from app.db.guild_ddl import render_guild_rls_ddl
from app.db.initiative_rls import (
    ITEM_INSIDE_FN,
    property_values_path,
    render_item_inside_fn,
)
from app.db.registry_checks import check_expression, registry_checks


@pytest.mark.always
def test_the_builtin_tools_are_the_records():
    assert [tool.kind for tool in BUILTIN_TOOLS] == [tool.value for tool in Tool]
    for tool in BUILTIN_TOOLS:
        spec = Tool(tool.kind).spec
        assert tool.table is SQLModel.metadata.tables[tool.plural]
        assert tuple(item.name for item in tool.items) == spec.item_tables
    assert BUILTIN_TOOLS.content_kinds == CONTENT_KINDS
    assert BUILTIN_TOOLS.comment_targets == COMMENT_TARGETS


@pytest.mark.always
def test_every_registry_check_over_the_builtin_tools_is_the_models():
    """A CHECK written from the tool set says, over the built-in tools, what
    the model's own expression says."""
    for _table, constraint in registry_checks():
        assert check_expression(constraint, BUILTIN_TOOLS) == str(constraint.sqltext), (
            constraint.name
        )


def test_a_tool_with_no_model_is_ruled_as_a_builtin_is():
    """The rules are rendered from the set handed in: a tool built from
    tables alone gets its policies, its gate arms and its switch."""
    metadata = MetaData()
    Table("initiatives", metadata, Column("id", Integer, primary_key=True))
    widgets = Table(
        "widgets",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("initiative_id", ForeignKey("initiatives.id")),
    )
    # Rows of its initiatives only: a tool with rows of the community's own
    # has an admin surface of its own (``guild.community_surface``), which a
    # tool made up here has not.
    dashboard = BUILTIN_TOOLS.by_kind[Tool.dashboard.value]
    widget = replace(
        dashboard,
        kind="widget",
        plural="widgets",
        spec=replace(dashboard.spec, community_rows=None),
        table=widgets,
        view_permission="widgets_enabled",
        create_permission="create_widgets",
    )
    ddl = render_guild_rls_ddl(ToolSet((*BUILTIN_TOOLS, widget)))
    assert "CREATE POLICY initiative_member_select ON widgets" in ddl
    assert "WHEN 'widget' THEN" in ddl
    assert "'widgets_enabled'" in ddl
    assert "FROM widgets WHERE id = p_resource_id" in ddl
    assert "WHEN 'widgets' THEN\n        SELECT * INTO fz FROM widgets" in ddl
    assert "widget" not in render_guild_rls_ddl(BUILTIN_TOOLS)


@pytest.mark.always
def test_a_tools_properties_go_on_the_items_inside_it():
    """A kind that takes properties carries its tool's, as a task carries its
    project's, and a value is held to an item of that tool. A form's responses
    hold their answers and tags alone, as a post does."""
    assert tuple(BUILTIN_TOOLS.property_items) == PROPERTY_ITEM_KINDS
    assert "form_response" not in PROPERTY_ITEM_KINDS
    metadata = MetaData()
    widgets = Table("widgets", metadata, Column("id", Integer, primary_key=True))
    parts = Table(
        "widget_parts",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("widget_id", ForeignKey("widgets.id")),
    )
    dashboard = BUILTIN_TOOLS.by_kind[Tool.dashboard.value]
    widget = replace(
        dashboard,
        kind="widget",
        plural="widgets",
        table=widgets,
        items=(parts,),
        children=(Kind("widget_part", 99, properties=True),),
    )
    tools = ToolSet((*BUILTIN_TOOLS, widget))
    assert tools.property_items["widget_part"] == (
        "widget",
        "widget_parts",
        "widget_id",
    )
    assert tools.item_property_owners[-2:] == ("widget", "collection")
    # Every tool holds properties of its own, the widget's among them.
    assert set(tools.by_kind) < set(tools.property_owners)
    assert f"{ITEM_INSIDE_FN}(md.owner," in property_values_path(tools).predicate(
        "mv", True
    )
    assert (
        "FROM widget_parts it WHERE it.id = p_id AND it.widget_id = p_owner_id"
        in render_item_inside_fn(tools)
    )
