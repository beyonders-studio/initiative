"""Tests for resolving a request's route once."""

from collections import Counter
from collections.abc import Callable
from typing import Any

import pytest
from fastapi import routing as fastapi_routing
from httpx2 import AsyncClient
from starlette.routing import Match
from starlette.types import Scope

from app.models.platform.guild import CommunityRole


async def test_a_request_tries_each_route_once(
    client: AsyncClient,
    acting_user: Callable[..., Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FastAPI asks an included router for its match to learn whether it
    matches and again to run it, at every level routers nest, and the body
    bound and default limit ask before the router does. Each route is still
    tried once, and the request still lands on its route: a community route
    sits two routers deep, behind most of the app's routes."""
    a = await acting_user(guild_role=CommunityRole.member)
    tried: Counter[int] = Counter()
    matches = fastapi_routing._EffectiveRouteContext.matches

    def counted(
        self: fastapi_routing._EffectiveRouteContext, scope: Scope
    ) -> tuple[Match, Scope]:
        tried[id(self)] += 1
        return matches(self, scope)

    monkeypatch.setattr(fastapi_routing._EffectiveRouteContext, "matches", counted)
    response = await client.get(a.g("/tags/"), headers=a.headers)

    assert response.status_code == 200, response.text
    assert len(tried) > 100
    assert max(tried.values()) == 1
