"""Tests for dashboard definition/config validation.

The validator is a capability check: it admits only widget types we render and
binding sources we fetch, and leaves each binding's parameters to the fetcher
that consumes them. These tests pin both halves of that contract — what is
rejected, and what is deliberately passed through untouched.
"""

import pytest

from app.core.messages import DashboardMessages, QueryMessages
from app.core.tool_set import BUILTIN_TOOLS
from app.core.tools import KINDS, Tool
from app.services.tenant.dashboard_definition import (
    MAX_WIDGETS,
    TABULAR_SOURCES,
    WIDGET_PRESETS,
    WIDGET_SPECS,
    WIDGET_TYPES,
    DashboardDefinitionError,
    normalize_dashboard_config,
    normalize_dashboard_definition,
    normalize_placed_widget,
    saved_controls,
)
from app.services.tenant.summaries import SUMMARY_KINDS

STATEMENT = "SELECT title FROM tasks"


def _definition(*widgets: dict) -> dict:
    return {"widgets": list(widgets)}


def _widget(widget_type: str, **overrides) -> dict:
    """A built-in widget reading a statement."""
    return {
        "type": widget_type,
        "binding": {"source": "query", "sql": STATEMENT},
        **overrides,
    }


def _refusal(definition: dict) -> str | None:
    """The code ``definition`` is refused with, or None when it is stored."""
    try:
        normalize_dashboard_definition(definition)
    except DashboardDefinitionError as error:
        return error.code
    return None


def test_the_widget_vocabulary_holds_together():
    """A slot nothing can fill is a widget nothing can drive; the table is the
    one widget with no shape, which is what makes it the fallback. Inference
    takes the first column that fits each slot in turn, so a required slot
    comes before an optional one. A preset is a named configuration of a
    first-party widget and ships no renderer, so it never shadows one and its
    options are ones its primitive allows. An option defaults to a value it
    allows, or the editor and the render fall out of step. The built-in
    vocabulary describes this build's renderers alone, not whatever some guild
    has installed."""
    offenders = []
    for widget_type, spec in WIDGET_SPECS.items():
        names = [slot.name for slot in spec.shape]
        if len(names) != len(set(names)):
            offenders.append(f"{widget_type} repeats a slot")
        offenders += [
            f"{widget_type}.{slot.name} accepts no type"
            for slot in spec.shape
            if not slot.types
        ]
        required = [slot.required for slot in spec.shape]
        if required != sorted(required, reverse=True):
            offenders.append(f"{widget_type} asks for an optional slot first")
        for key, option in spec.options.items():
            if option.kind != "choice":
                # A number or a day of its own: nothing to offer, unset by default.
                if (option.values, option.default) != ((), ""):
                    offenders.append(f"{widget_type}.{key} offers a value")
            elif option.default not in option.values or len(set(option.values)) != len(
                option.values
            ):
                offenders.append(f"{widget_type}.{key} bad values or default")
    for name, preset in WIDGET_PRESETS.items():
        spec = WIDGET_SPECS[preset.primitive]
        offenders += [
            f"{name}: bad option {key}={value}"
            for key, value in preset.options.items()
            if value not in spec.options[key]
        ]
    assert not offenders, offenders

    assert WIDGET_SPECS["table"].shape == ()
    assert WIDGET_TYPES == set(WIDGET_SPECS) | set(WIDGET_PRESETS)
    assert not (set(WIDGET_SPECS) & set(WIDGET_PRESETS))
    assert "plugin" not in TABULAR_SOURCES
    assert not any(name.startswith("plugin:") for name in WIDGET_TYPES)


def test_a_definition_is_stored_in_its_canonical_shape():
    """Titles are trimmed and ids assigned, unique; a layout can't squeeze a
    widget below what it can legibly render, nor past the grid's edge; keys the
    vocabulary does not know are dropped, structural and option alike."""
    result = normalize_dashboard_definition(
        _definition(
            _widget(
                "gantt",
                id="w1",
                title="  Delivery  ",
                grid={"x": 0, "y": 0, "w": 12, "h": 6},
            )
        )
    )
    assert result["schema_version"] == 1
    assert result["kind"] == "dashboard"
    assert result["layout"] == {"columns": 12}
    assert result["widgets"][0]["title"] == "Delivery"
    assert result["widgets"][0]["grid"] == {"x": 0, "y": 0, "w": 12, "h": 6}

    result = normalize_dashboard_definition(
        _definition(_widget("stat"), _widget("stat"))
    )
    assert [w["id"] for w in result["widgets"]] == ["w1", "w2"]

    result = normalize_dashboard_definition(
        _definition(_widget("gantt", grid={"w": 1, "h": 1}))
    )
    grid = result["widgets"][0]["grid"]
    assert (grid["w"], grid["h"]) == (
        WIDGET_SPECS["gantt"].min_w,
        WIDGET_SPECS["gantt"].min_h,
    )

    result = normalize_dashboard_definition(
        _definition(_widget("gantt", grid={"x": 9, "y": 0, "w": 12, "h": 6}))
    )
    grid = result["widgets"][0]["grid"]
    assert grid["x"] + grid["w"] <= 12

    result = normalize_dashboard_definition(
        {
            "widgets": [
                _widget(
                    "chart",
                    options={"mark": "line", "onClick": "steal"},
                    onClick={"action": "delete_everything"},
                )
            ],
            "scripts": ["alert(1)"],
        }
    )
    assert "scripts" not in result
    assert "onClick" not in result["widgets"][0]
    assert result["widgets"][0]["options"] == {"mark": "line"}

    too_many = [_widget("stat", id=f"w{i}") for i in range(MAX_WIDGETS + 1)]
    for definition, code in (
        (
            _definition(_widget("stat", id="same"), _widget("stat", id="same")),
            DashboardMessages.WIDGET_ID_DUPLICATE,
        ),
        ({"widgets": [{"type": "stat"}]}, DashboardMessages.BINDING_INVALID),
        ({"widgets": "nope"}, DashboardMessages.DEFINITION_INVALID),
        (
            {"schema_version": 99, "widgets": []},
            DashboardMessages.DEFINITION_VERSION_UNSUPPORTED,
        ),
        ({"widgets": too_many}, DashboardMessages.TOO_MANY_WIDGETS),
    ):
        got = _refusal(definition)
        assert got == code, (code, got)


def test_an_option_is_stored_only_as_its_widget_allows():
    """A preset's own options are its identity — a bar_chart stays a bar. A
    target is stored as a plain number and day, and what was stored saves
    again unchanged: past exact whole numbers, the shortest form that reads
    back the same; left empty, there is no target. Anything else is refused."""
    result = normalize_dashboard_definition(
        _definition(_widget("bar_chart", options={"mark": "pie"}))
    )
    assert result["widgets"][0]["options"]["mark"] == "bar"

    for given, stored in (
        (
            {"target": 50, "target_date": "2026-06-30"},
            {"target": "50", "target_date": "2026-06-30"},
        ),
        ({"target": "2.5"}, {"target": "2.5"}),
        ({"target": "1e32"}, {"target": "1e+32"}),
        ({"target": 123456789012345678}, {"target": "1.2345678901234568e+17"}),
        ({"target": "", "target_date": ""}, {}),
    ):
        result = normalize_dashboard_definition(
            _definition(_widget("chart", options=given))
        )
        again = normalize_dashboard_definition(result)
        got = (
            result["widgets"][0].get("options", {}),
            again["widgets"][0].get("options", {}),
        )
        assert got == (stored, stored), (given, got)

    for given in (
        {"mark": "hologram"},
        {"target": True},
        {"target": "nan"},
        {"target": "1e400"},
        {"target": "fifty"},
        {"target_date": "20260630"},
        {"target_date": "2026-02-30"},
    ):
        got = _refusal(_definition(_widget("chart", options=given)))
        assert got == DashboardMessages.WIDGET_OPTION_INVALID, (given, got)


def test_a_query_binding_is_a_statement_read_before_it_is_stored():
    """The closed source vocabulary keeps a URL out of a definition: no source
    carries one. Scope comes from the row the dashboard lives on, so a binding
    naming its own initiative or guild loses them; its other parameters belong
    to the fetcher (the filter DSL enforces its own limits and RLS authorizes
    ids at fetch time) and are stored as given. A widget is placed before it is
    pointed anywhere, so a binding may have no statement yet, and a built-in
    widget reads a plug-in through its statement. A statement that cannot be
    fetched is refused naming the word that has to change. A mapping names the
    widget's own slots, and only a repeatable slot takes several columns — a
    funnel draws one measure."""
    conditions = {
        "logic": "and",
        "conditions": [{"field": "priority", "op": "eq", "value": "high"}],
    }
    result = normalize_dashboard_definition(
        _definition(
            _widget(
                "gantt",
                binding={
                    "source": "query",
                    "sql": STATEMENT,
                    "conditions": conditions,
                    "group_by": "project",
                    "initiative_id": 999,
                    "guild_id": 42,
                    "project_id": 7,
                },
            )
        )
    )
    binding = result["widgets"][0]["binding"]
    assert binding["conditions"] == conditions
    assert binding["group_by"] == "project"
    assert "initiative_id" not in binding
    assert "guild_id" not in binding
    # A project is still the author's to choose; the fetcher scopes it.
    assert binding["project_id"] == 7

    result = normalize_dashboard_definition(
        _definition({"type": "stat", "binding": {"source": "query"}})
    )
    assert result["widgets"][0]["binding"] == {"source": "query"}

    statement = "SELECT o.shop FROM plugin('acme.shop', 'orders', range => '30d') AS o"
    result = normalize_dashboard_definition(
        _definition(_widget("stat", binding={"source": "query", "sql": statement}))
    )
    assert result["widgets"][0]["binding"] == {"source": "query", "sql": statement}

    result = normalize_dashboard_definition(
        _definition(_widget("chart", mapping={"label": 0, "value": [1, 2]}))
    )
    assert result["widgets"][0]["mapping"] == {"label": [0], "value": [1, 2]}

    for definition, code in (
        *(
            (
                _definition({"type": "stat", "binding": {"source": candidate}}),
                DashboardMessages.BINDING_SOURCE_UNKNOWN,
            )
            for candidate in (
                "https://evil.test/steal",
                "//evil.test",
                "file:///etc/passwd",
            )
        ),
        (
            _definition(
                _widget(
                    "stat", binding={"source": "query", "sql": "SELECT nope FROM tasks"}
                )
            ),
            QueryMessages.UNKNOWN_FIELD,
        ),
        (
            _definition({"type": "stat", "binding": {"source": "query", "sql": 7}}),
            DashboardMessages.BINDING_SQL_MISSING,
        ),
        (
            _definition(_widget("chart", mapping={"nonsense": 0})),
            DashboardMessages.WIDGET_MAPPING_INVALID,
        ),
        (
            _definition(_widget("funnel", mapping={"value": [1, 2]})),
            DashboardMessages.WIDGET_MAPPING_INVALID,
        ),
    ):
        got = _refusal(definition)
        assert got == code, (definition, got)


# ---------------------------------------------------------------------------
# Plug-in widgets and the `plugin` binding source
# ---------------------------------------------------------------------------
#
# A service plug-in's widget is a *separate* vocabulary from the built-ins, and the
# separation is what these pin. A plug-in widget is namespaced, binds only `plugin`,
# and binds only its own plug-in's sources — so a definition can never point one
# vendor's module at another vendor's data, and never resolve a plug-in's widget to
# a built-in renderer.
#
# What a source *is* — its parameters, its credentials, its freshness — lives in
# the installed plug-in's pinned definition and is enforced when the data is
# fetched. The validator's job here is shape, not authority.

PLUGIN_UID = "SHPAPP00000001"
OTHER_UID = "OTHERAPP000001"
ORDERS = {
    "source": "plugin",
    "plugin_uid": PLUGIN_UID,
    "endpoint_id": "plugin.acme.shop.orders",
}


def _plugin_widget(**overrides) -> dict:
    return {
        "id": "w1",
        "type": f"plugin:{PLUGIN_UID}:summary",
        "binding": {
            "source": "plugin",
            "plugin_uid": PLUGIN_UID,
            "endpoint_id": "plugin.acme.shop.orders-summary",
        },
        **overrides,
    }


def test_a_summary_binding_names_one_thing_and_a_part_of_it():
    """A summary reads one thing, of any tool but a dashboard: a reference,
    and a page's section, by its heading's words and which heading of those
    words it is, or a spreadsheet's sheet. It reads nothing else, and nothing
    else reads a thing."""

    def summary(**binding) -> dict:
        return {"type": "summary", "binding": {"source": "item", **binding}}

    stored = normalize_dashboard_definition(
        _definition(
            summary(ref="task:12", extra=1),
            summary(ref="file:3", section={"heading": " Plan ", "occurrence": 2}),
            summary(ref="file:4", section={"sheet": "Q1"}),
            summary(),
        )
    )
    assert [widget["binding"] for widget in stored["widgets"]] == [
        {"source": "item", "ref": "task:12"},
        {
            "source": "item",
            "ref": "file:3",
            "section": {"heading": "Plan", "occurrence": 2},
        },
        {"source": "item", "ref": "file:4", "section": {"sheet": "Q1"}},
        {"source": "item"},
    ]
    for refused in (
        summary(ref="dashboard:1"),
        summary(ref="task"),
        summary(ref="task:1", section={"heading": "x" * 201}),
        summary(ref="task:1", section={"heading": "A", "occurrence": 0}),
        summary(ref="task:1", section={"heading": "A", "sheet": "B"}),
    ):
        assert _refusal(_definition(refused)) == DashboardMessages.BINDING_INVALID
    for refused in (
        _widget("summary"),
        {"type": "stat", "binding": {"source": "item"}},
    ):
        assert (
            _refusal(_definition(refused))
            == DashboardMessages.BINDING_SOURCE_NOT_ALLOWED
        )
    assert {KINDS[kind].tool for kind in SUMMARY_KINDS} == set(Tool) - {Tool.dashboard}


def test_a_number_written_in_is_stored_a_day_at_a_time():
    """A stat, chart or progress widget's number may be written in rather than
    queried: each value with its day, stored the way a target is, earliest
    first and one a day. It keeps nothing else, not even a mapping left from
    the query it replaced, and nothing else is one."""

    def written(values, widget_type="stat") -> dict:
        binding = {"source": "values", "values": values, "sql": STATEMENT}
        return {"type": widget_type, "binding": binding, "mapping": {"value": [0]}}

    stored = normalize_dashboard_definition(
        _definition(
            written(
                [
                    {"day": "2026-12-20", "value": "2.5"},
                    {"day": "2026-12-01", "value": 40},
                ],
                "chart",
            ),
            written(None, "progress"),
        )
    )
    assert not any("mapping" in widget for widget in stored["widgets"])
    assert [widget["binding"] for widget in stored["widgets"]] == [
        {
            "source": "values",
            "values": [
                {"day": "2026-12-01", "value": "40"},
                {"day": "2026-12-20", "value": "2.5"},
            ],
        },
        {"source": "values", "values": []},
    ]
    for refused in (
        "40",
        [40],
        [{"day": "2026-12-01"}],
        [{"day": "2026-02-30", "value": 1}],
        [{"day": "2026-12-01", "value": True}],
        [{"day": "2026-12-01", "value": 1}, {"day": "2026-12-01", "value": 2}],
    ):
        got = _refusal(_definition(written(refused)))
        assert got == DashboardMessages.BINDING_INVALID, (refused, got)
    assert (
        _refusal(_definition(written([], "table")))
        == DashboardMessages.BINDING_SOURCE_NOT_ALLOWED
    )


def test_a_plugin_widget_is_stored_by_its_shape_alone():
    """A plug-in widget keeps its namespaced type and its binding, with a grid
    from the plug-in widget floor rather than a primitive's. The check is
    shape, never an install lookup: a stored dashboard is the guild's, so
    re-normalizing it keeps its plug-in widgets whether or not the plug-in is
    still installed, and the client renders the not-installed state. Declared
    parameters keep the scalars they are — the source's params_schema declares
    the type, and coercing here would satisfy a check the fetch path is meant
    to refuse — and a parameter may hold several values. A binding names
    capabilities, never hosts: where the plug-in lives comes from the
    deployment's registration."""
    first = normalize_dashboard_definition(_definition(_plugin_widget()))
    widget = first["widgets"][0]
    assert widget["type"] == f"plugin:{PLUGIN_UID}:summary"
    assert widget["binding"] == {
        "source": "plugin",
        "plugin_uid": PLUGIN_UID,
        "endpoint_id": "plugin.acme.shop.orders-summary",
    }
    assert widget["grid"]["w"] >= 2 and widget["grid"]["h"] >= 2
    assert normalize_dashboard_definition(first) == first

    for params in (
        {"range": "30d", "limit": 5, "detailed": True},
        {"labels": ["bug", "regression"], "state": "open"},
    ):
        result = normalize_dashboard_definition(
            _definition(_plugin_widget(binding={**ORDERS, "params": dict(params)}))
        )
        assert result["widgets"][0]["binding"]["params"] == params, params

    result = normalize_dashboard_definition(
        _definition(
            _plugin_widget(
                binding={
                    **ORDERS,
                    "url": "https://evil.test/steal",
                    "base_url": "https://evil.test",
                }
            )
        )
    )
    assert set(result["widgets"][0]["binding"]) == {
        "source",
        "plugin_uid",
        "endpoint_id",
    }


def test_a_plugin_widget_binds_only_its_own_plugins_sources():
    """A plug-in widget binds only the ``plugin`` source and only its own
    plug-in's data; the plug-in source is its own widgets', never a built-in
    widget's. A malformed type or binding is refused, and values inside a list
    are held to the same shapes, up to the length a definition may carry."""
    refused = [
        *(
            _plugin_widget(type=widget_type)
            for widget_type in (
                "plugin:",
                "plugin:SHPAPP00000001",  # no widget id
                "plugin:SHPAPP00000001:",  # empty widget id
                "plugin:short:summary",  # uid is the wrong length
                "plugin:SHOPAPP000000!:summary",  # outside the uid alphabet
                "plugin:SHPAPP00000001:Summary!",  # outside the identifier set
            )
        ),
        *(
            _plugin_widget(binding=binding)
            for binding in (
                {"source": "plugin", "endpoint_id": "plugin.acme.shop.orders"},
                {"source": "plugin", "plugin_uid": PLUGIN_UID},
                {
                    "source": "plugin",
                    "plugin_uid": PLUGIN_UID,
                    "endpoint_id": "Orders!",
                },
                {**ORDERS, "params": []},
                {**ORDERS, "params": {"range": {"nested": 1}}},
                {**ORDERS, "params": {"bad key": "x"}},
                {**ORDERS, "params": {"labels": [{"nested": "object"}]}},
                {**ORDERS, "params": {"labels": ["x"] * 65}},
                {**ORDERS, "plugin_uid": OTHER_UID},
                *({"source": source} for source in sorted(TABULAR_SOURCES)),
            )
        ),
        {
            "id": "w1",
            "type": "stat",
            "binding": {**ORDERS, "sql": "SELECT shop FROM rows"},
        },
    ]
    admitted = [widget for widget in refused if _refusal(_definition(widget)) is None]
    assert not admitted, admitted


def test_config_fills_only_what_the_definition_left_open():
    """Config carries parameter values. What the widget reads — its source,
    statement, plug-in and endpoint — and any value the definition already set
    stay the definition's, and a plug-in widget's parameters are checked like a
    binding's."""
    definition = normalize_dashboard_definition(
        _definition(
            _widget(
                "table",
                id="w1",
                binding={
                    "source": "query",
                    "sql": STATEMENT,
                    "spec": {"dataset": "tasks"},
                },
            )
        )
    )
    config = normalize_dashboard_config(
        {
            "widgets": {
                "w1": {
                    "counter_id": 9,
                    "spec": {"dataset": "projects"},
                    "source": "plugin",
                    "sql": "SELECT name FROM projects",
                    "initiative_id": 5,
                }
            }
        },
        definition,
    )
    assert config == {"widgets": {"w1": {"counter_id": 9}}}

    definition = normalize_dashboard_definition(_definition(_plugin_widget()))
    config = normalize_dashboard_config(
        {
            "widgets": {
                "w1": {
                    "plugin_uid": OTHER_UID,
                    "endpoint_id": "plugin.other.orders",
                    "params": {"range": "30d"},
                }
            }
        },
        definition,
    )
    assert config == {"widgets": {"w1": {"params": {"range": "30d"}}}}
    with pytest.raises(DashboardDefinitionError):
        normalize_dashboard_config(
            {"widgets": {"w1": {"params": {"range": {"nested": True}}}}}, definition
        )


def test_a_dashboard_holds_one_of_each_control():
    """Controls are stored beside the widgets with their starting values, one
    of each and one Filter of each kind, and only on a dashboard."""
    stored = normalize_dashboard_definition(
        {
            "widgets": [_widget("table", id="w1")],
            "controls": [
                {"type": "date_range", "options": {"range": "quarter-to-date"}},
                {"type": "filter", "options": {"field": "tasks.project_id"}},
                {"type": "filter", "options": {"field": "tasks.created_by"}},
                {"type": "date_grouping", "id": "grouping"},
            ],
        }
    )
    assert stored["controls"] == [
        {
            "id": "c1",
            "type": "date_range",
            "options": {"range": "quarter-to-date", "compare": "none"},
        },
        {"id": "c2", "type": "filter", "options": {"field": "tasks.project_id"}},
        {"id": "c3", "type": "filter", "options": {"field": "tasks.created_by"}},
        {"id": "grouping", "type": "date_grouping", "options": {"grain": "week"}},
    ]
    assert saved_controls(stored, BUILTIN_TOOLS) == (
        {
            "date_range": {"range": "quarter-to-date", "compare": "none"},
            "date_grouping": {"grain": "week"},
        },
        {
            "c1": "dates",
            "c2": "filter:project",
            "c3": "filter:member",
            "grouping": "grain",
        },
    )
    assert "controls" not in normalize_dashboard_definition(_definition())

    def controls(*entries: dict) -> dict:
        return {"widgets": [], "controls": list(entries)}

    project = {"type": "filter", "options": {"field": "tasks.project_id"}}
    cases = [
        (
            controls({"type": "date_grouping"}, {"type": "date_grouping"}),
            DashboardMessages.CONTROL_DUPLICATE,
        ),
        (
            # Another field of the same kind is the same Filter.
            controls(
                project,
                {"type": "filter", "options": {"field": "task_statuses.project_id"}},
            ),
            DashboardMessages.CONTROL_DUPLICATE,
        ),
        (
            controls({"type": "filter", "options": {"field": "tasks.title"}}),
            DashboardMessages.CONTROL_INVALID,
        ),
        (
            controls({"type": "date_range", "options": {"range": "next-fortnight"}}),
            DashboardMessages.CONTROL_INVALID,
        ),
        (
            controls({"type": "date_grouping", "options": {"grain": "decade"}}),
            DashboardMessages.CONTROL_INVALID,
        ),
        (controls({"type": "slider"}), DashboardMessages.WIDGET_TYPE_UNKNOWN),
        (
            {"widgets": [_widget("table", id="c1")], "controls": [project]},
            DashboardMessages.WIDGET_ID_DUPLICATE,
        ),
    ]
    wrong = [(case, got) for case, code in cases if (got := _refusal(case)) != code]
    assert not wrong, wrong

    with pytest.raises(DashboardDefinitionError) as refused:
        normalize_placed_widget({"id": "x", "type": "date_range"}, BUILTIN_TOOLS)
    assert refused.value.code == DashboardMessages.WIDGET_TYPE_UNKNOWN
