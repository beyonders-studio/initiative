"""Integration tests for guild icons and banners.

These are the only guild media a stranger can be shown, so most of what is
asserted here is the boundary: which variant reaches whom, and that everything
else is a 404 rather than a 403 — an unlisted guild has published nothing, its
existence at a given id included.
"""

import io
import struct

import pytest
from httpx2 import AsyncClient
from sqlalchemy import text
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.platform.guild import (
    DEFAULT_BANNER,
    CommunityRole,
    CommunityStatus,
    Guild,
)
from app.models.platform.guild_image import (
    IMAGE_SPECS,
    GuildImage,
    GuildImageVariant,
)
from app.models.platform.user import UserRole
from app.services.platform import rules
from app.testing import guild_administration
from app.testing.factories import (
    create_access_grant,
    create_user,
    get_auth_headers,
)


def _png(width: int, height: int, padding: int = 0) -> bytes:
    """A PNG whose header states these dimensions.

    Only the header is read — nothing decodes these bytes — so the image data
    is whatever makes the file the size a given test needs.
    """
    header = (
        b"\x89PNG\r\n\x1a\n"
        + struct.pack(">I", 13)
        + b"IHDR"
        + struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    )
    return header + b"\x00" * padding


def _spec_png(variant: GuildImageVariant, padding: int = 0) -> bytes:
    spec = IMAGE_SPECS[variant]
    return _png(spec.width, spec.height, padding)


def _banner(**overrides: str) -> dict[str, str]:
    """A whole banner to PATCH: the defaults, with whatever a test changes.

    The endpoint replaces the banner rather than merging into it, so every
    field is named on every write — the panel that sends this is showing all
    four.
    """
    return {**DEFAULT_BANNER, **overrides}


def _banner_files(
    full: bytes | None = None, card: bytes | None = None
) -> dict[str, tuple[str, io.BytesIO, str]]:
    return {
        "full": (
            "full.png",
            io.BytesIO(full if full is not None else _spec_png(GuildImageVariant.full)),
            "image/png",
        ),
        "card": (
            "card.png",
            io.BytesIO(card if card is not None else _spec_png(GuildImageVariant.card)),
            "image/png",
        ),
    }


def _icon_files(
    icon: bytes | None = None,
) -> dict[str, tuple[str, io.BytesIO, str]]:
    return {
        "icon": (
            "icon.png",
            io.BytesIO(icon if icon is not None else _spec_png(GuildImageVariant.icon)),
            "image/png",
        )
    }


async def _set_icon(client: AsyncClient, guild_id: int, headers: dict) -> dict:
    response = await client.put(
        f"/api/v1/communities/{guild_id}/icon", headers=headers, files=_icon_files()
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _set_banner(client: AsyncClient, guild_id: int, headers: dict) -> dict:
    response = await client.put(
        f"/api/v1/communities/{guild_id}/banner", headers=headers, files=_banner_files()
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _list_as_community(session: AsyncSession, guild: Guild) -> Guild:
    guild.join_policy = "open"
    guild.categories = ["other"]
    guild.has_adult_content = False
    session.add(guild)
    await session.commit()
    await session.refresh(guild)
    return guild


async def _variant_url(
    session: AsyncSession, guild_id: int, variant: GuildImageVariant
) -> str:
    digest = (
        await session.exec(
            select(GuildImage.sha256).where(
                GuildImage.guild_id == guild_id,
                GuildImage.variant == variant.value,
            )
        )
    ).one()
    return f"/api/v1/communities/{guild_id}/image/{digest}"


async def _card_url(session: AsyncSession, guild_id: int) -> str:
    return await _variant_url(session, guild_id, GuildImageVariant.card)


@pytest.fixture
async def community_directory_on(session: AsyncSession) -> None:
    await rules.put(session, "community_directory_enabled", True)
    await session.commit()


# --- setting one -------------------------------------------------------------


async def test_an_admin_sets_replaces_and_clears_the_banner_and_the_icon(
    client: AsyncClient, acting_user, session: AsyncSession
):
    """One upload, two renditions, and the reply already names the full one.
    The guild list names neither before, then the full one for the front page
    and the card one for the switcher's cards, and the icon by URL, never its
    bytes. Replacing a banner leaves one of each rendition; the digest is in
    the path, so a stale URL is a miss rather than a different picture under a
    cache key promised to be immutable. The icon and the banner are replaced
    independently, and clearing or deleting the guild takes the renditions."""
    a = await acting_user(guild_role=CommunityRole.admin)

    async def entry() -> dict:
        response = await client.get("/api/v1/communities/", headers=a.headers)
        assert response.status_code == 200
        return next(g for g in response.json() if g["id"] == a.guild.id)

    async def variants() -> list[str]:
        return sorted(
            (
                await session.exec(
                    select(GuildImage.variant).where(GuildImage.guild_id == a.guild.id)
                )
            ).all()
        )

    # No guild is ever without a banner: the default, with no artwork. The
    # roster and how many are here now ride in the same payload.
    before = await entry()
    assert before["banner"] == {"image_url": None, **DEFAULT_BANNER}
    assert before["banner_card_url"] is None
    assert before["member_count"] == 1
    assert before["online_count"] == 0

    first = await _set_banner(client, a.guild.id, a.headers)

    full_url = first["banner"]["image_url"]
    assert full_url.startswith(f"/api/v1/communities/{a.guild.id}/image/")
    card_url = await _card_url(session, a.guild.id)
    after = await entry()
    assert after["banner"]["image_url"] == full_url
    assert after["banner_card_url"] == card_url
    full = await client.get(full_url, headers=a.headers)
    assert full.status_code == 200
    assert full.headers["content-type"].startswith("image/png")
    assert "private" in full.headers["cache-control"]
    assert (await client.get(card_url, headers=a.headers)).status_code == 200
    # A banner needs a session.
    assert (await client.get(full_url)).status_code == 401

    icon = await _set_icon(client, a.guild.id, a.headers)
    assert icon["icon_url"].startswith(f"/api/v1/communities/{a.guild.id}/image/")
    assert icon["banner"]["image_url"] == full_url
    listed = await entry()
    assert listed["icon_url"] == icon["icon_url"]
    assert "icon_base64" not in listed

    replaced = await client.put(
        f"/api/v1/communities/{a.guild.id}/banner",
        headers=a.headers,
        files=_banner_files(full=_spec_png(GuildImageVariant.full, padding=64)),
    )
    assert replaced.status_code == 200
    assert await variants() == ["card", "full", "icon"]
    assert (await client.get(full_url, headers=a.headers)).status_code == 404

    cleared = await client.delete(
        f"/api/v1/communities/{a.guild.id}/icon", headers=a.headers
    )
    assert cleared.status_code == 200
    assert cleared.json()["icon_url"] is None
    assert cleared.json()["banner"]["image_url"] is not None
    cleared = await client.delete(
        f"/api/v1/communities/{a.guild.id}/banner", headers=a.headers
    )
    assert cleared.status_code == 200
    assert cleared.json()["banner"]["image_url"] is None
    assert await variants() == []

    # The cascade off ``public.guilds``, asserted rather than assumed. Raw,
    # because the cascade under test is the database's: an ORM delete would
    # walk relationships into the guild's own schema, which this (unrouted)
    # session cannot see.
    await _set_banner(client, a.guild.id, a.headers)
    await session.exec(
        text("DELETE FROM public.guilds WHERE id = :id"), params={"id": a.guild.id}
    )
    await session.commit()
    assert await variants() == []


# --- what counts as a picture -------------------------------------------------


_SVG = b'<svg xmlns="http://www.w3.org/2000/svg"/>'


async def test_what_is_not_a_banner_or_an_icon_is_refused(
    client: AsyncClient, acting_user
):
    """A banner is rendered, so it is raster only, and the bytes settle the
    format rather than the declared type. Each rendition has its own size,
    ratio and ceiling, and an icon is square. A file that carries a format's
    opening marks and stops before its dimensions is a bad upload, not a fault.
    Branding is the guild admin's, like the name."""
    a = await acting_user(guild_role=CommunityRole.admin)
    member = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    # PNG signature + IHDR marker and nothing after it.
    stub = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR"
    oversized_card = _spec_png(
        GuildImageVariant.card,
        padding=IMAGE_SPECS[GuildImageVariant.card].max_bytes + 1,
    )

    for case, picture, files, status, detail in (
        (
            "svg",
            "banner",
            {
                "full": ("b.svg", _SVG, "image/svg+xml"),
                "card": ("c.svg", _SVG, "image/svg+xml"),
            },
            400,
            "IMAGE_INVALID",
        ),
        (
            "not an image",
            "banner",
            {
                "full": ("full.png", b"not an image at all", "image/png"),
                "card": ("card.png", b"nor is this", "image/png"),
            },
            400,
            "IMAGE_INVALID",
        ),
        (
            "a card carrying the full image",
            "banner",
            _banner_files(card=_spec_png(GuildImageVariant.full)),
            400,
            "IMAGE_WRONG_SIZE",
        ),
        (
            "not four to one",
            "banner",
            _banner_files(full=_png(1200, 600)),
            400,
            "IMAGE_WRONG_RATIO",
        ),
        (
            "an oversized rendition",
            "banner",
            _banner_files(card=oversized_card),
            413,
            "IMAGE_TOO_LARGE",
        ),
        (
            "a non-square icon",
            "icon",
            _icon_files(icon=_png(256, 128)),
            400,
            "IMAGE_WRONG_RATIO",
        ),
        ("a truncated icon", "icon", _icon_files(icon=stub), 400, "IMAGE_INVALID"),
    ):
        response = await client.put(
            f"/api/v1/communities/{a.guild.id}/{picture}",
            headers=a.headers,
            files=files,
        )
        assert response.status_code == status, (case, response.text)
        assert response.json()["detail"] == detail, case

    by_member = await client.put(
        f"/api/v1/communities/{a.guild.id}/banner",
        headers=member.headers,
        files=_banner_files(),
    )
    assert by_member.status_code == 403


# --- who may fetch one --------------------------------------------------------


async def test_a_stranger_sees_only_what_a_listed_guild_published_while_listed(
    client: AsyncClient, acting_user, session: AsyncSession, community_directory_on
):
    """An unlisted guild has no banner or icon to show a stranger. A listed one
    publishes its card rendition and its icon, which the directory names by
    URL, never the bytes; the full banner is not published. The listing is
    re-read per request, so unlisting, an operator lowering the seats below the
    floor, or a suspension stops it at once, and a suspended guild serves its
    own members nothing either. A card with no artwork still carries its
    colour."""
    a = await acting_user(guild_role=CommunityRole.admin)
    payload = await _set_banner(client, a.guild.id, a.headers)
    await _set_icon(client, a.guild.id, a.headers)
    stranger = await create_user(session, email="stranger@example.com")
    headers = get_auth_headers(stranger)
    full_url = payload["banner"]["image_url"]
    card_url = await _card_url(session, a.guild.id)
    icon_url = await _variant_url(session, a.guild.id, GuildImageVariant.icon)
    for url in (full_url, card_url, icon_url):
        assert (await client.get(url, headers=headers)).status_code == 404, url

    await _list_as_community(session, a.guild)
    assert (await client.get(card_url, headers=headers)).status_code == 200
    assert (await client.get(icon_url, headers=headers)).status_code == 200
    assert (await client.get(full_url, headers=headers)).status_code == 404
    directory = await client.get("/api/v1/communities/directory", headers=headers)
    assert directory.status_code == 200
    card = next(g for g in directory.json()["items"] if g["id"] == a.guild.id)
    assert card["banner"]["image_url"] == card_url
    assert card["icon_url"] == icon_url
    assert "icon_base64" not in card

    a.guild.join_policy = "private"
    session.add(a.guild)
    await session.commit()
    assert (await client.get(card_url, headers=headers)).status_code == 404

    await _list_as_community(session, a.guild)
    assert (await client.get(icon_url, headers=headers)).status_code == 200
    await guild_administration(session, a.guild, max_users=1)
    assert (await client.get(icon_url, headers=headers)).status_code == 404
    assert (await client.get(card_url, headers=headers)).status_code == 404
    directory = await client.get("/api/v1/communities/directory", headers=headers)
    assert all(g["id"] != a.guild.id for g in directory.json()["items"])

    b = await acting_user(guild_role=CommunityRole.admin)
    await client.patch(
        f"/api/v1/communities/{b.guild.id}",
        headers=b.headers,
        json={"banner": _banner(color="#2a9d8f")},
    )
    await _list_as_community(session, b.guild)
    directory = await client.get("/api/v1/communities/directory", headers=headers)
    card = next(g for g in directory.json()["items"] if g["id"] == b.guild.id)
    assert card["banner"]["color"] == "#2a9d8f"
    assert card["banner"]["image_url"] is None

    b_payload = await _set_banner(client, b.guild.id, b.headers)
    b_card_url = await _card_url(session, b.guild.id)
    b.guild.status = CommunityStatus.suspended.value
    session.add(b.guild)
    await session.commit()
    assert (await client.get(b_card_url, headers=headers)).status_code == 404
    assert (
        await client.get(b_payload["banner"]["image_url"], headers=b.headers)
    ).status_code == 404


async def test_a_grantee_reads_the_pictures_of_an_unlisted_guild(
    client: AsyncClient, acting_user, session: AsyncSession
):
    """A settings rung has no entry in the guild list, so its read of the
    guild is where it learns the pictures it may be there to review — and
    every one of them is then served to it, unlisted guild or not.
    Break-glass reaches a guild's front page as a member does, for its
    window."""
    a = await acting_user(guild_role=CommunityRole.admin)
    await _set_icon(client, a.guild.id, a.headers)
    await _set_banner(client, a.guild.id, a.headers)
    support = await create_user(session, role=UserRole.support)
    await create_access_grant(
        session, user=support, guild=a.guild, access_level="admin", purpose="settings"
    )
    operator = await create_user(
        session, email="operator@example.com", role=UserRole.operator
    )
    await create_access_grant(session, user=operator, guild=a.guild)
    headers = get_auth_headers(support)

    response = await client.get(f"/api/v1/communities/{a.guild.id}", headers=headers)

    assert response.status_code == 200
    payload = response.json()
    urls = [
        payload["icon_url"],
        payload["banner"]["image_url"],
        payload["banner_card_url"],
    ]
    assert urls[2] == await _card_url(session, a.guild.id)
    for url in urls:
        assert (await client.get(url, headers=headers)).status_code == 200
    full = await client.get(urls[1], headers=get_auth_headers(operator))
    assert full.status_code == 200


# --- the colour alternative and the layout -----------------------------------


async def test_an_admin_lays_out_the_banner_within_what_one_may_be(
    client: AsyncClient, acting_user
):
    """No artwork to find: the banner can be a colour, and it costs no request.
    Its fill is a colour as the app keeps one, see-through or a preset's name
    among them; no colour is the default fill. A banner is never colourless
    and never without a layout, so a null puts the whole default back rather
    than clearing it. A member lays out nothing."""
    a = await acting_user(guild_role=CommunityRole.admin)
    b = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    url = f"/api/v1/communities/{a.guild.id}"

    for sent, stored in (
        ("#3F6FB5", "#3f6fb5"),
        ("#2A9D8F80", "#2a9d8f80"),
        ("teal", "teal"),
        ("", DEFAULT_BANNER["color"]),
    ):
        response = await client.patch(
            url, headers=a.headers, json={"banner": _banner(color=sent)}
        )
        assert response.status_code == 200, sent
        assert response.json()["banner"]["color"] == stored

    laid_out = await client.patch(
        url,
        headers=a.headers,
        json={
            "banner": _banner(text_align="left", fade="strong", text_color="#000000")
        },
    )
    assert laid_out.status_code == 200
    assert laid_out.json()["banner"]["text_align"] == "left"
    assert laid_out.json()["banner"]["fade"] == "strong"
    assert laid_out.json()["banner"]["text_color"] == "#000000"

    for banner, status, detail in (
        (_banner(color="rebeccapurple"), 400, "BANNER_COLOR_INVALID"),
        # Readable over any fill or artwork only at one end of the scale.
        (_banner(text_color="#808080"), 400, "BANNER_TEXT_COLOR_INVALID"),
        # Read straight into a stylesheet, so the closed vocabulary is the
        # whole of what may be stored.
        (_banner(text_align="justify"), 422, None),
        (_banner(fade="extreme"), 422, None),
        # Replaced, not merged into: two of the four is not "leave the rest".
        ({"color": "#101010", "text_color": "#ffffff"}, 422, None),
    ):
        response = await client.patch(url, headers=a.headers, json={"banner": banner})
        assert response.status_code == status, banner
        if detail is not None:
            assert response.json()["detail"] == detail

    reset = await client.patch(url, headers=a.headers, json={"banner": None})
    assert reset.status_code == 200
    assert {
        key: value
        for key, value in reset.json()["banner"].items()
        if key != "image_url"
    } == DEFAULT_BANNER

    by_member = await client.patch(
        url, headers=b.headers, json={"banner": _banner(fade="strong")}
    )
    assert by_member.status_code == 403


# --- the artwork entitlement --------------------------------------------------


async def test_the_artwork_entitlement_gates_new_uploads_only(
    client: AsyncClient, acting_user, session: AsyncSession
):
    """A guild admin reads their own entitlements, which is how the settings
    page knows to offer the colour alone; a member does not. Without banner
    artwork the upload is refused but the banner surface stays: the colour is
    still there, the icon is not gated, and a banner the guild is already
    showing keeps being served."""
    a = await acting_user(guild_role=CommunityRole.admin)
    member = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    entitlements_url = f"/api/v1/communities/{a.guild.id}/entitlements"

    entitled = await client.get(entitlements_url, headers=a.headers)
    assert entitled.status_code == 200
    assert entitled.json() == {"community_id": a.guild.id, "branding_enabled": True}
    assert (
        await client.get(entitlements_url, headers=member.headers)
    ).status_code == 403

    payload = await _set_banner(client, a.guild.id, a.headers)
    await guild_administration(session, a.guild, branding_enabled=False)

    response = await client.put(
        f"/api/v1/communities/{a.guild.id}/banner",
        headers=a.headers,
        files=_banner_files(),
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "BRANDING_NOT_ENTITLED"
    kept = await client.get(payload["banner"]["image_url"], headers=a.headers)
    assert kept.status_code == 200

    colour = await client.patch(
        f"/api/v1/communities/{a.guild.id}",
        headers=a.headers,
        json={"banner": _banner(color="#8d5524")},
    )
    assert colour.status_code == 200
    assert colour.json()["banner"]["color"] == "#8d5524"
    assert (await _set_icon(client, a.guild.id, a.headers))["icon_url"] is not None
    entitlements = await client.get(entitlements_url, headers=a.headers)
    assert entitlements.json()["branding_enabled"] is False
