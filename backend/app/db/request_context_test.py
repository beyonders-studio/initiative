"""What a routing shape refuses to be built as.

The combinations the keyword form had to refuse at the call — a grant carrying
a membership's community, a narrowing with nothing to narrow — cannot be
written with the shapes. What is left is checked when a shape is built.
"""

import pytest

from app.db import gucs
from app.db.guild_standing import GuildContext, InstallContext
from app.db.request_context import (
    ContentGrantee,
    ContextShapeError,
    Install,
    Member,
    SettingsGrantee,
)
from app.db.schema_provisioning import GuildRoleKind, guild_role_name


def test_a_person_in_a_community_takes_the_standing_the_seam_computes():
    for shape in (Member, SettingsGrantee):
        with pytest.raises(ContextShapeError):
            shape(guild_id=3, user_id=7, standing=None)
    # The grant lookup routes before any standing exists.
    assert ContentGrantee(guild_id=3, user_id=7).standing is None
    standing = GuildContext(guild=None, user_id=7, guild_id=3)
    assert Member(guild_id=3, user_id=7, standing=standing).guild_id == 3


def test_the_query_flag_and_an_install_route_only_as_their_roles():
    """The query surface's own policies name its role alone, and an installed
    plug-in's name the plug-in role (``query_base``, ``plugin_install_base``),
    so a routing carrying either takes that role and no other."""
    standing = GuildContext(guild=None, user_id=7, guild_id=3)
    for shape in (
        Member(guild_id=3, user_id=7, standing=standing, query=True),
        Member(guild_id=3, user_id=7, standing=standing, query=True, read_only=True),
        ContentGrantee(guild_id=3, user_id=7, query=True, read_write=True),
    ):
        route = shape.route()
        assert route.values[gucs.QUERY] is True
        assert route.role == guild_role_name(3, GuildRoleKind.query)
    with pytest.raises(ContextShapeError):
        Member(guild_id=3, user_id=7, standing=standing, seat=True, query=True)
    with pytest.raises(ContextShapeError):
        ContentGrantee(guild_id=3, user_id=7, seat=True, query=True)

    context = InstallContext(
        guild_id=3, install_id=5, client_id="c", token_scopes=frozenset()
    )
    route = Install(
        guild_id=3, install_id=5, standing=context, token_client_id="c"
    ).route()
    assert route.values[gucs.INSTALL_ID] == 5
    assert route.role == guild_role_name(3, GuildRoleKind.plugin)
