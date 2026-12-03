"""The scope vocabulary: what parses, and what a scope set lets a plug-in do."""

from __future__ import annotations

import pytest

from app.core.plugin_scopes import (
    ALL_SCOPES,
    LEVEL_SCOPES,
    MAX_PUBLIC_ID_LENGTH,
    PUBLIC_ID_CHARS,
    InstallLevel,
    PluginScopeAccess,
    PluginScopeResource,
    UnknownPluginScope,
    expand,
    is_known_scope,
    is_standing_scope,
    ordered_scopes,
    parse_scope,
    plugin_scope,
    plugin_scope_target,
    tool_resource,
    tool_scope_target,
    validate_scopes,
)
from app.core.tools import Tool


def test_a_tool_scope_parses_and_what_is_not_a_scope_is_refused():
    resource, access = parse_scope("wikis:write")
    assert resource is tool_resource(Tool.wiki)
    assert access is PluginScopeAccess.write

    for scope in (
        "members:write",
        "initiatives:write",
        "projects",
        "projects:admin",
        "project:read",
        "settings:read",
        "",
    ):
        with pytest.raises(UnknownPluginScope):
            parse_scope(scope)

    # Read-only resources have no write scope.
    assert "members:read" in ALL_SCOPES
    assert "initiatives:read" in ALL_SCOPES
    assert "members:write" not in ALL_SCOPES

    with pytest.raises(UnknownPluginScope) as refused:
        validate_scopes(["files:read", "guild:owner"])
    assert refused.value.scope == "guild:owner"


def test_each_level_has_a_standing_scope_that_names_no_resource():
    """A standing is held by exact name: it reads and writes nothing itself,
    so a grant of one alone reaches no tool. Writing implies reading."""
    assert LEVEL_SCOPES == {
        InstallLevel.moderator: "initiatives:moderate",
        InstallLevel.community_admin: "community:admin",
    }
    for scope in LEVEL_SCOPES.values():
        assert scope in ALL_SCOPES
        assert is_known_scope(scope)
        assert is_standing_scope(scope)
        with pytest.raises(UnknownPluginScope):
            parse_scope(scope)
        assert expand([scope]) == (frozenset(), frozenset())
        read, write = expand([scope, "files:read"])
        assert read == {PluginScopeResource("files")} and write == frozenset()
    assert validate_scopes(["community:admin", "files:read"]) == {
        "community:admin",
        "files:read",
    }

    read, write = expand(["files:write", "comments:read"])
    assert write == {PluginScopeResource("files")}
    assert read == {PluginScopeResource("files"), PluginScopeResource("comments")}


def test_the_plugin_kit_contract_names_the_same_scopes_and_public_ids():
    """Two sources in two repositories: the kit's contract, which an author
    requests scopes from, and this vocabulary, which grants and enforces them.
    A scope in one and not the other is either one no plug-in can ask for or one
    a plug-in can ask for and never be granted."""
    from app.services.marketplace import contract

    assert contract.enum("scope") == frozenset(ALL_SCOPES)
    assert PUBLIC_ID_CHARS == contract.charset("publicId")
    assert MAX_PUBLIC_ID_LENGTH == contract.cap("publicIdLength")


def test_a_plugin_scope_names_the_plugin_it_lets_one_call():
    """It reaches no resource, follows the vocabulary in order, and anything
    not naming a plug-in's public id is refused."""
    assert plugin_scope("acme.github") == "plugins:acme.github"
    assert plugin_scope_target("plugins:acme.github") == "acme.github"
    assert is_known_scope("plugins:acme.github")
    assert validate_scopes(["plugins:acme.github", "files:read"]) == {
        "plugins:acme.github",
        "files:read",
    }
    read, write = expand(["plugins:acme.github", "tags:read"])
    assert read == {PluginScopeResource("tags")}
    assert write == set()
    assert ordered_scopes(
        ["plugins:b.one", "tags:read", "plugins:a.two", "projects:read", "nope"]
    ) == ["projects:read", "tags:read", "plugins:a.two", "plugins:b.one"]

    for scope in (
        "plugins:",
        "plugins:github",
        "plugins:Acme.github",
        "plugins:acme github",
        "plugin:acme.github",
        "xplugins:acme.github",
        "plugins:" + "a." + "b" * MAX_PUBLIC_ID_LENGTH,
    ):
        assert plugin_scope_target(scope) is None, scope
        with pytest.raises(UnknownPluginScope):
            validate_scopes([scope])


#: A tool plug-in's kind (``app.db.plugin_tools``).
_KIND = "counter_group.tsjvtcm0s7gv2x"


def test_a_tool_plugins_scope_names_its_kind():
    assert tool_scope_target(f"{_KIND}:write") == _KIND
    assert parse_scope(f"{_KIND}:read") == (_KIND, PluginScopeAccess.read)
    assert expand([f"{_KIND}:write", "tags:read"]) == (
        {_KIND, PluginScopeResource("tags")},
        {_KIND},
    )
    assert ordered_scopes(["plugins:a.b", f"{_KIND}:read", "tags:read"]) == [
        "tags:read",
        f"{_KIND}:read",
        "plugins:a.b",
    ]

    for scope in (
        f"{_KIND}:admin",
        f"{_KIND}",
        "counter_group:read",
        "Counter_group.tsjvtcm0s7gv2x:read",
        "counter_group.TSJVTCM0S7GV2X:read",
        "counter_group.short:read",
    ):
        assert tool_scope_target(scope) is None, scope
        with pytest.raises(UnknownPluginScope):
            validate_scopes([scope])
