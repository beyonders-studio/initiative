"""The report registry: what can be reported, and who handles it."""

from __future__ import annotations

import pytest

from app.core.moderation import (
    PlatformReportTarget,
    ReportVenue,
    parse_target,
    target_table,
    venue_for,
)
from app.core.search import SearchEntityType
from app.core.tools import Tool

pytestmark = pytest.mark.always


def test_the_venue_matches_the_registry_the_policies_are_rendered_from():
    """The venue and the access gate read one declaration, so they agree.
    Every tool is reportable to its own community, derived from `Tool`, so a
    new one needs no edit to the report code; identity targets are the
    platform's."""
    from app.db.initiative_rls import INITIATIVE_PATHS

    offenders = [
        tool
        for tool in Tool
        if venue_for(SearchEntityType(tool.value)) is not ReportVenue.initiative
    ]
    offenders += [
        target
        for target in PlatformReportTarget
        if venue_for(target) is not ReportVenue.platform
    ]
    for target in SearchEntityType:
        scoped = target_table(target) in INITIATIVE_PATHS
        expected = ReportVenue.initiative if scoped else ReportVenue.platform
        if venue_for(target) is not expected:
            offenders.append(target)
    assert not offenders, offenders


def test_parsing_accepts_both_planes_and_refuses_a_type_nobody_defines():
    assert parse_target("comment") is SearchEntityType.comment
    with pytest.raises(ValueError):
        parse_target("folder")
    assert parse_target("username") is PlatformReportTarget.username
    assert (
        parse_target("marketplace_listing") is PlatformReportTarget.marketplace_listing
    )
    with pytest.raises(ValueError):
        parse_target("the_vibes")


def test_every_platform_target_names_a_public_relation_with_an_id():
    """Each target names a relation the *reporter* can read: ``public.users`` is
    own-row for a platform-tier session, so checking against it would answer
    "not found" for every account but your own. That every target has an entry
    at all is a row in ``core/registry_coverage_test.py``.

    The name must be a relation the query builder finds. The visibility check
    is built from column objects, so an entry naming something neither the
    models nor the views declare would be discovered at the first report of
    that kind rather than here.
    """
    from app.core.moderation import PLATFORM_TARGET_RELATION
    from app.services.tenant.moderation import public_relation

    assert set(PLATFORM_TARGET_RELATION.values()) <= {
        "user_profiles",
        "guilds",
        "marketplace_listings",
    }
    assert "users" not in set(PLATFORM_TARGET_RELATION.values())

    for target, name in PLATFORM_TARGET_RELATION.items():
        relation = public_relation(name)
        assert "id" in relation.c, f"{target.value} -> {name} has no id column"
    listing = public_relation(
        PLATFORM_TARGET_RELATION[PlatformReportTarget.directory_listing]
    )
    assert "join_policy" in listing.c
