import io
import struct

from httpx2 import AsyncClient
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.platform.guild import CommunityRole
from app.services.tenant import brand as brand_service
from app.testing import guild_administration, route_session_to_guild

#: The start of a TrueType file: enough for its type to be read from it.
TTF = b"\x00\x01\x00\x00" + struct.pack(">HHHH", 1, 16, 0, 0) + b"head" + bytes(76)


async def _upload(client: AsyncClient, a, role: str, data: bytes, name: str):
    return await client.put(
        a.g(f"/brand/fonts/{role}"),
        headers=a.headers,
        files={"file": (f"{name}.ttf", io.BytesIO(data), "font/ttf")},
        data={"name": name},
    )


async def test_admins_set_the_brand_and_every_member_reads_it(
    client: AsyncClient, acting_user, session: AsyncSession
) -> None:
    a = await acting_user(guild_role=CommunityRole.admin)
    member = await acting_user(guild_role=CommunityRole.member, guild=a.guild)
    brand = {
        "colors": {"accent": "#C8A24A", "primary": "#1f6f43"},
        "fonts": {"body": {"name": "Georgia"}},
    }

    refused = await client.put(a.g("/brand/"), headers=member.headers, json=brand)
    assert refused.status_code == 403
    saved = await client.put(a.g("/brand/"), headers=a.headers, json=brand)
    assert saved.status_code == 200, saved.text

    read = (await client.get(a.g("/brand/"), headers=member.headers)).json()
    # A role it has not set is its default.
    assert list(read["colors"].items()) == [
        ("primary", "#1f6f43"),
        ("secondary", "#64748b"),
        ("accent", "#c8a24a"),
    ]
    assert read["fonts"] == {"body": {"name": "Georgia", "url": None}}
    # As a file's theme, a font it has not set is the app's own.
    await route_session_to_guild(session, a.guild.id)
    theme = await brand_service.theme(session)
    assert (theme.name, theme.colors.primary, theme.fonts.model_dump()) == (
        "Brand",
        "#1f6f43",
        {"heading": "Outfit", "body": "Georgia"},
    )
    bad = {"colors": {"primary": "green"}}
    assert (
        await client.put(a.g("/brand/"), headers=a.headers, json=bad)
    ).status_code == 422


async def test_an_uploaded_font_is_the_communitys_until_it_is_replaced(
    client: AsyncClient, session, acting_user
) -> None:
    a = await acting_user(guild_role=CommunityRole.admin)
    member = await acting_user(guild_role=CommunityRole.member, guild=a.guild)

    first = await _upload(client, a, "heading", TTF, "Acme Grotesk")
    assert first.status_code == 200, first.text
    font = first.json()["fonts"]["heading"]
    assert font["name"] == "Acme Grotesk"
    assert font["url"].endswith(".ttf")
    assert (await client.get(font["url"], headers=member.headers)).status_code == 200

    # A rename keeps the file; naming one the role does not have is refused.
    renamed = {"fonts": {"heading": {"name": "Acme", "url": font["url"]}}}
    assert (await client.put(a.g("/brand/"), headers=a.headers, json=renamed)).json()[
        "fonts"
    ]["heading"] == {"name": "Acme", "url": font["url"]}
    # An export draws it by that name, from its stored file.
    await route_session_to_guild(session, a.guild.id)
    assert await brand_service.font_files(session) == [
        {"name": "Acme", "key": font["url"].rsplit("/", 1)[1]}
    ]
    moved = {"fonts": {"body": {"name": "Acme", "url": font["url"]}}}
    assert (await client.put(a.g("/brand/"), headers=a.headers, json=moved)).json()[
        "detail"
    ] == "BRAND_FONT_INVALID"

    second = (await _upload(client, a, "heading", TTF, "Acme Two")).json()
    assert second["fonts"]["heading"]["url"] != font["url"]
    assert (await client.get(font["url"], headers=a.headers)).status_code == 404


async def test_a_brand_font_is_a_font_file_of_at_most_two_megabytes(
    client: AsyncClient, acting_user
) -> None:
    a = await acting_user(guild_role=CommunityRole.admin)

    not_a_font = await _upload(client, a, "body", b"\x89PNG\r\n\x1a\n" + bytes(60), "x")
    assert not_a_font.json()["detail"] == "BRAND_FONT_INVALID"
    too_large = await _upload(client, a, "body", TTF + bytes(2 * 1024 * 1024), "x")
    assert too_large.status_code == 413
    assert too_large.json()["detail"] == "BRAND_FONT_TOO_LARGE"


async def test_without_branding_a_brand_can_only_be_taken_back_to_its_defaults(
    client: AsyncClient, acting_user, session: AsyncSession
) -> None:
    a = await acting_user(guild_role=CommunityRole.admin)
    brand = {"colors": {"primary": "#1f6f43", "secondary": "#111111"}}
    assert (
        await client.put(a.g("/brand/"), headers=a.headers, json=brand)
    ).status_code == 200
    await guild_administration(session, a.guild, branding_enabled=False)

    added = {"colors": {**brand["colors"], "accent": "#c8a24a"}}
    refused = await client.put(a.g("/brand/"), headers=a.headers, json=added)
    assert refused.json()["detail"] == "BRANDING_NOT_ENTITLED"
    assert (await _upload(client, a, "heading", TTF, "Acme")).status_code == 403
    # Taking a color away puts its default back.
    removed = {"colors": {"primary": "#1f6f43"}}
    kept = await client.put(a.g("/brand/"), headers=a.headers, json=removed)
    assert kept.json()["colors"]["secondary"] == "#64748b"
