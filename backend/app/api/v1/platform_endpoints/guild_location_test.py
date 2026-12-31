"""A community's location: set by its admin, read by its members and the
directory. And its units, set and read the same way.

``PATCH /api/v1/communities/{guild_id}`` replaces the whole location; omitting
it leaves it alone and ``null`` clears it.
"""

from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.platform.guild import CommunityRole
from app.services.platform import rules
from app.testing.factories import create_guild


async def _patch(client: AsyncClient, guild_id: int, headers: dict, body: dict):
    return await client.patch(
        f"/api/v1/communities/{guild_id}", json=body, headers=headers
    )


async def test_an_admin_sets_replaces_and_clears_the_location(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A guild starts with no location. Only its admin sets one, and a
    malformed one is refused without touching it. What is stored is tidied and
    holds only the parts that were given; omitting the location leaves it and
    null clears it."""
    guild = await create_guild(session, name="Queen Anne Gardeners")
    admin = await acting_user(guild_role=CommunityRole.admin, guild=guild)
    member = await acting_user(guild_role=CommunityRole.member, guild=guild)

    response = await client.get("/api/v1/communities", headers=admin.headers)
    assert response.status_code == 200
    [read] = [item for item in response.json()["items"] if item["id"] == guild.id]
    assert read["location"] is None

    for case, location in (
        ("no text", {"country": "US"}),
        ("blank", {"text": "   "}),
        ("too long", {"text": "x" * 201}),
        ("three letters", {"text": "Japan", "country": "JPN"}),
        ("not letters", {"text": "Japan", "country": "1A"}),
        ("half a point", {"text": "Seattle", "country": "US", "latitude": 47.6}),
        (
            "point without country",
            {"text": "Seattle", "latitude": 47.6, "longitude": -122.3},
        ),
        (
            "off the globe",
            {"text": "Seattle", "country": "US", "latitude": 91, "longitude": 0},
        ),
        ("label too long", {"text": "Seattle", "label": "x" * 61}),
        ("label sigil", {"text": "Seattle", "label": "Booth #4"}),
    ):
        response = await _patch(client, guild.id, admin.headers, {"location": location})
        assert response.status_code == 422, case
    by_member = await _patch(
        client, guild.id, member.headers, {"location": {"text": "US"}}
    )
    assert by_member.status_code == 403
    await session.refresh(guild)
    assert guild.location is None

    response = await _patch(
        client,
        guild.id,
        admin.headers,
        {"location": {"text": "Japan", "country": "jp"}},
    )
    assert response.status_code == 200, response.text
    await session.refresh(guild)
    # Stored upper case, and with only the parts that were given.
    assert guild.location == {"text": "Japan", "country": "JP"}
    assert response.json()["location"] == {
        "text": "Japan",
        "label": None,
        "country": "JP",
        "latitude": None,
        "longitude": None,
    }

    response = await _patch(
        client,
        guild.id,
        admin.headers,
        {
            "location": {
                "text": "  Booth #4, 1 Queen  Anne Ave N, Seattle, WA 98109 ",
                "label": " Queen Anne  Neighborhood ",
                "country": "us",
                "latitude": 47.60621,
                "longitude": -122.33207,
            }
        },
    )
    assert response.status_code == 200, response.text
    await session.refresh(guild)
    assert guild.location == {
        "text": "Booth #4, 1 Queen Anne Ave N, Seattle, WA 98109",
        "label": "Queen Anne Neighborhood",
        "country": "US",
        "latitude": 47.60621,
        "longitude": -122.33207,
    }

    # Text nobody pinned is a location too: it just sorts nowhere.
    unplaced = await _patch(
        client, guild.id, admin.headers, {"location": {"text": "The old mill"}}
    )
    assert unplaced.status_code == 200, unplaced.text
    await session.refresh(guild)
    assert guild.location == {"text": "The old mill"}

    renamed = await _patch(client, guild.id, admin.headers, {"name": "Gardeners"})
    assert renamed.status_code == 200, renamed.text
    await session.refresh(guild)
    assert guild.location == {"text": "The old mill"}

    cleared = await _patch(client, guild.id, admin.headers, {"location": None})
    assert cleared.status_code == 200, cleared.text
    await session.refresh(guild)
    assert guild.location is None
    assert cleared.json()["location"] is None


async def test_an_admin_sets_the_units_every_member_reads(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """A community starts on auto. Only its admin changes that, to one of the
    three, and its members read what it says."""
    guild = await create_guild(session)
    admin = await acting_user(guild_role=CommunityRole.admin, guild=guild)
    member = await acting_user(guild_role=CommunityRole.member, guild=guild)

    async def read() -> str:
        response = await client.get("/api/v1/communities", headers=member.headers)
        [entry] = [i for i in response.json()["items"] if i["id"] == guild.id]
        return entry["units"]

    assert await read() == "auto"
    for actor, units, status in (
        (member, "metric", 403),
        (admin, "furlongs", 422),
        (admin, "metric", 200),
    ):
        response = await _patch(client, guild.id, actor.headers, {"units": units})
        assert response.status_code == status, response.text
    assert await read() == "metric"


async def _listed_at(session: AsyncSession, name: str, location: dict | None):
    guild = await create_guild(session, name=name, location=location)
    guild.join_policy = "open"
    guild.categories = ["other"]
    guild.has_adult_content = False
    session.add(guild)
    await session.commit()
    return guild


async def _directory(client: AsyncClient, headers: dict, **params) -> list[str]:
    response = await client.get(
        "/api/v1/communities/directory", params=params, headers=headers
    )
    assert response.status_code == 200, response.text
    return [item["name"] for item in response.json()["items"]]


async def test_members_and_the_directory_read_and_search_the_location(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Members read their guild's location and the directory shows it on the
    card. A search matches the text, the label and the postcode; a country is
    stored as a code, so the client names the codes the search text means, and
    ``search_country`` widens a search rather than filtering on its own."""
    await rules.put(session, "community_directory_enabled", True)
    await session.commit()
    gardeners = await _listed_at(
        session,
        "Gardeners",
        {
            "text": "Seattle, Washington 98109",
            "label": "Queen Anne Neighborhood",
            "country": "US",
            "latitude": 47.6062,
            "longitude": -122.3321,
        },
    )
    await _listed_at(session, "Go Club", {"text": "Kyoto", "country": "JP"})
    await _listed_at(session, "Choir", None)
    member = await acting_user(guild_role=CommunityRole.member, guild=gardeners)
    browser = await acting_user("member")

    mine = await client.get("/api/v1/communities", headers=member.headers)
    [read] = [item for item in mine.json()["items"] if item["id"] == gardeners.id]
    assert read["location"]["text"] == "Seattle, Washington 98109"
    directory = await client.get(
        "/api/v1/communities/directory", headers=browser.headers
    )
    [card] = [item for item in directory.json()["items"] if item["id"] == gardeners.id]
    assert card["location"]["country"] == "US"

    for params, expected in (
        ({"search": "seattle"}, {"Gardeners"}),
        ({"search": "Queen Anne"}, {"Gardeners"}),
        ({"search": "washington"}, {"Gardeners"}),
        ({"search": "98109"}, {"Gardeners"}),
        ({"search": "kyoto"}, {"Go Club"}),
        ({"search": "Japan", "search_country": ["jp"]}, {"Go Club"}),
        ({"search": "Japan"}, set()),
        # A malformed code is ignored rather than refused.
        ({"search": "Japan", "search_country": ["japan"]}, set()),
        ({"search_country": ["JP"]}, {"Gardeners", "Go Club", "Choir"}),
    ):
        got = set(await _directory(client, browser.headers, **params))
        assert got == expected, (params, got)


async def test_the_nearest_communities_come_first_without_narrowing(
    client: AsyncClient, session: AsyncSession, acting_user
):
    """Nearby, closest first, either side of the border; then the rest of the
    country, a point before none; then nowhere in particular; then abroad. A
    country alone puts that country first. Either way it reorders the
    directory without narrowing it."""
    await rules.put(session, "community_directory_enabled", True)
    await session.commit()
    places = {
        "Kyoto Go": {
            "text": "Kyoto",
            "country": "JP",
            "latitude": 35.0116,
            "longitude": 135.7681,
        },
        "Nowhere Choir": None,
        # Said where, but never pinned.
        "Mill Knitters": {"text": "The old mill"},
        "Austin Rodeo": {
            "text": "Austin, Texas",
            "country": "US",
            "latitude": 30.2672,
            "longitude": -97.7431,
        },
        # A country alone: no point to measure from.
        "Texans": {"text": "Texas", "country": "US"},
        "Ann Arbor Chess": {
            "text": "Ann Arbor, Michigan",
            "country": "US",
            "latitude": 42.2808,
            "longitude": -83.7430,
        },
        # Across the river from Detroit: another country, and still nearby.
        "Windsor Rowers": {
            "text": "Windsor, Ontario",
            "country": "CA",
            "latitude": 42.3149,
            "longitude": -83.0364,
        },
        "Detroit Makers": {
            "text": "Detroit, Michigan",
            "country": "US",
            "latitude": 42.3314,
            "longitude": -83.0458,
        },
    }
    for name, location in places.items():
        await _listed_at(session, name, location)
    browser = await acting_user("member")

    order = await _directory(
        client, browser.headers, near_country="us", near_lat=42.33, near_lon=-83.05
    )
    assert order[:5] == [
        "Detroit Makers",
        "Windsor Rowers",
        "Ann Arbor Chess",
        "Austin Rodeo",
        "Texans",
    ]
    assert set(order[5:7]) == {"Nowhere Choir", "Mill Knitters"}
    assert order[7:] == ["Kyoto Go"]

    near = await _directory(client, browser.headers, near_country="JP")
    assert near[0] == "Kyoto Go"
    assert set(near[1:3]) == {"Nowhere Choir", "Mill Knitters"}
    anywhere = await _directory(client, browser.headers)
    assert sorted(near) == sorted(anywhere) == sorted(places)
