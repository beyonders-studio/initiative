"""Tests for resolving a request's route once."""

from collections import Counter

from fastapi import routing as fastapi_routing


async def test_a_request_tries_each_route_once(client, monkeypatch):
    """FastAPI asks an included router for its match to learn whether it
    matches and again to run it, at every level routers nest, and the body
    bound and default limit ask before the router does. Each route is still
    tried once: a community route sits two routers deep, behind most of the
    app's routes."""
    tried: Counter[int] = Counter()
    matches = fastapi_routing._EffectiveRouteContext.matches

    def counted(self, scope):
        tried[id(self)] += 1
        return matches(self, scope)

    monkeypatch.setattr(fastapi_routing._EffectiveRouteContext, "matches", counted)
    await client.get("/api/v1/c/1/tags/")

    assert len(tried) > 100
    assert max(tried.values()) == 1
