"""A member shares an item to the deployment's marketplace.

The share starts inside a community, where the item is read on the member's
own session, and ends as a ``local`` listing: waiting for the owner's review,
unless the owner lets members publish directly. Once on the shelf it installs
like any other tool listing.
"""

import pytest

from app.core.messages import MarketplaceMessages
from app.models.platform.guild import CommunityRole
from app.services.marketplace.media import MEDIA_URL_PREFIX
from app.services.storage import get_guild_storage
from app.testing import (
    create_file,
    create_task,
    create_wiki,
    create_wiki_page,
    png_bytes,
)

PENDING_URL = "/api/v1/marketplace/local/pending"
SETTINGS_URL = "/api/v1/marketplace/local/settings"
MINE_URL = "/api/v1/marketplace/local/mine"


async def _wiki(session, actor, pages: int):
    wiki = await create_wiki(session, actor.initiative, actor.user, name="Our lore")
    for index in range(pages):
        await create_wiki_page(session, wiki, actor.user, title=f"Page {index}")
    return wiki


async def _share(client, actor, images=(), **body):
    """Share as the page does: the fields as a form, the pictures as files."""
    fields = {
        "kind": "wiki",
        "name": "Party lore",
        "description": "Keep the rules.",
        **body,
    }
    return await client.post(
        actor.g("/marketplace/share"),
        data={key: str(value) for key, value in fields.items() if value is not None},
        files=[
            ("images", (f"picture{i}.png", data, "image/png"))
            for i, data in enumerate(images)
        ]
        or None,
        headers=actor.headers,
    )


async def _shelf(client, actor) -> list[str]:
    response = await client.get(
        actor.g("/marketplace/listings"),
        params={"kind": "wiki"},
        headers=actor.headers,
    )
    assert response.status_code == 200, response.text
    return [item["uid"] for item in response.json()["items"]]


@pytest.fixture(autouse=True)
async def _reset_publish_directly(session):
    """The switch is one of the deployment's rules; leave it off."""
    yield
    from app.services.platform import rules

    await rules.put(session, "marketplace_members_publish_directly", False)
    await session.commit()


async def test_a_share_waits_for_the_owners_review_then_installs_anywhere(
    client, acting_user, session
):
    """A share waits off the shelf until the deployment owner approves it; a
    guild admin gets 403 reviewing. Approved, it is a ``local`` listing under
    the member's handle that installs in another community, and only the
    member who shared it withdraws it. A refused share is deleted. With
    ``members_publish_directly`` on, a share goes straight to the shelf."""
    member = await acting_user(guild_role=CommunityRole.member, initiative=True)
    owner = await acting_user("owner")
    wiki = await _wiki(session, member, 2)

    response = await _share(client, member, entity_id=wiki.id)
    assert response.status_code == 201, response.text
    body = response.json()
    uid = body["uid"]
    assert body["awaiting_review"] is True
    assert body["public_id"] == f"local.{uid.lower()}"
    assert uid not in await _shelf(client, member)

    admin = await acting_user(guild_role=CommunityRole.admin, guild=member.guild)
    assert (await client.get(PENDING_URL, headers=admin.headers)).status_code == 403
    approve = f"/api/v1/marketplace/local/{uid}/versions/1.0.0/approve"
    assert (await client.post(approve, headers=admin.headers)).status_code == 403
    elsewhere = await acting_user(guild_role=CommunityRole.member, initiative=True)
    response = await client.delete(
        f"/api/v1/marketplace/local/{uid}", headers=elsewhere.headers
    )
    assert response.status_code == 404

    pending = await client.get(PENDING_URL, headers=owner.headers)
    assert pending.status_code == 200, pending.text
    [waiting] = [item for item in pending.json()["items"] if item["uid"] == uid]
    assert waiting["is_new_listing"] is True
    assert waiting["definition"]["type"] == "initiative-wiki"
    approved = await client.post(approve, headers=owner.headers)
    assert approved.status_code == 204, approved.text
    assert uid in await _shelf(client, member)
    detail = await client.get(
        member.g(f"/marketplace/listings/by-uid/{uid}"), headers=member.headers
    )
    assert detail.json()["source"] == "local"
    assert "#" in detail.json()["publisher"]

    response = await client.post(
        elsewhere.g(f"/marketplace/listings/by-uid/{uid}/install"),
        json={"initiative_id": elsewhere.initiative.id},
        headers=elsewhere.headers,
    )
    assert response.status_code == 201, response.text
    assert response.json()["result"]["entity_title"] == "Party lore"
    assert response.json()["result"]["created"].get("pages") == 2

    response = await client.delete(
        f"/api/v1/marketplace/local/{uid}", headers=member.headers
    )
    assert response.status_code == 204, response.text
    assert uid not in await _shelf(client, member)

    refused_uid = (await _share(client, member, entity_id=wiki.id)).json()["uid"]
    refused = await client.post(
        f"/api/v1/marketplace/local/{refused_uid}/versions/1.0.0/refuse",
        headers=owner.headers,
    )
    assert refused.status_code == 204, refused.text
    pending = await client.get(PENDING_URL, headers=owner.headers)
    assert refused_uid not in [item["uid"] for item in pending.json()["items"]]
    mine = await client.get(MINE_URL, headers=member.headers)
    assert refused_uid not in [item["uid"] for item in mine.json()["items"]]

    switched = await client.put(
        SETTINGS_URL, json={"members_publish_directly": True}, headers=owner.headers
    )
    assert switched.status_code == 200, switched.text
    response = await _share(client, member, entity_id=wiki.id)
    assert response.json()["awaiting_review"] is False
    assert response.json()["uid"] in await _shelf(client, member)


async def test_a_share_is_versioned_by_its_member_and_names_nobody(
    client, acting_user, session
):
    """The member who shared a listing publishes a new version, which keeps
    the listing's name; another member gets 404. A shared project carries no
    handles, and an item the member cannot read is refused."""
    member = await acting_user(
        guild_role=CommunityRole.member, initiative=True, project=True
    )
    owner = await acting_user("owner")
    wiki = await _wiki(session, member, 1)
    uid = (await _share(client, member, entity_id=wiki.id)).json()["uid"]

    again = await _share(
        client, member, entity_id=wiki.id, listing_uid=uid, name="Renamed"
    )
    assert again.status_code == 201, again.text
    assert again.json()["version"] == "2.0.0"
    mine = await client.get(MINE_URL, headers=member.headers)
    [listing] = [item for item in mine.json()["items"] if item["uid"] == uid]
    assert listing["name"] == "Party lore"
    assert listing["pending_versions"] == ["1.0.0", "2.0.0"]

    other = await acting_user(guild_role=CommunityRole.member, initiative=True)
    theirs = await _wiki(session, other, 1)
    response = await _share(client, other, entity_id=theirs.id, listing_uid=uid)
    assert response.status_code == 404
    assert response.json()["code"] == MarketplaceMessages.LISTING_NOT_FOUND

    await create_task(session, member.project, assignees=[member.user])
    response = await _share(client, member, kind="project", entity_id=member.project.id)
    assert response.status_code == 201, response.text
    pending = await client.get(PENDING_URL, headers=owner.headers)
    [waiting] = [
        item
        for item in pending.json()["items"]
        if item["uid"] == response.json()["uid"]
    ]
    definition = waiting["definition"]
    assert definition["exported_by_handle"] is None
    assert all(task["assignee_handles"] == [] for task in definition["tasks"])

    outsider = await acting_user(guild_role=CommunityRole.member, guild=member.guild)
    response = await _share(client, outsider, entity_id=wiki.id)
    assert response.status_code in (403, 404)


async def test_a_listing_shows_only_the_pictures_uploaded_for_it(
    client, acting_user, session
):
    """A shared file's own picture is dropped from what is shared. The
    pictures uploaded with the share are the listing's; a file that is not a
    picture is 422, and a member uploading listing-file media gets 403."""
    member = await acting_user(guild_role=CommunityRole.member, initiative=True)
    owner = await acting_user("owner")
    get_guild_storage(member.guild.id).write(
        "picture.png", png_bytes(2, 2), content_type="image/png"
    )
    paragraph = {
        "type": "paragraph",
        "children": [
            {"type": "image", "src": f"/uploads/{member.guild.id}/picture.png"},
            {
                "type": "link",
                "url": f"/uploads/{member.guild.id}/picture.png",
                "children": [{"type": "text", "text": "the picture"}],
            },
        ],
    }
    file = await create_file(
        session,
        member.initiative,
        member.user,
        content={"root": {"type": "root", "children": [paragraph]}},
    )
    shared = await _share(
        client, member, kind="file", entity_id=file.id, name="Handout"
    )
    assert shared.status_code == 201, shared.text
    pending = await client.get(PENDING_URL, headers=owner.headers)
    [waiting] = [
        item for item in pending.json()["items"] if item["uid"] == shared.json()["uid"]
    ]
    children = waiting["definition"]["content"]["root"]["children"][0]["children"]
    assert [child["type"] for child in children] == ["link"]
    assert children[0]["url"] == ""

    wiki = await _wiki(session, member, 1)
    shared = await _share(
        client, member, entity_id=wiki.id, images=[png_bytes(2, 2), png_bytes(3, 3)]
    )
    assert shared.status_code == 201, shared.text
    mine = await client.get(MINE_URL, headers=member.headers)
    [listing] = [
        item for item in mine.json()["items"] if item["uid"] == shared.json()["uid"]
    ]
    assert len(listing["images"]) == 2
    assert all(path.startswith(MEDIA_URL_PREFIX) for path in listing["images"])

    shared = await _share(client, member, entity_id=wiki.id, images=[b"not a picture"])
    assert shared.status_code == 422
    assert shared.json()["code"] == MarketplaceMessages.SHARE_IMAGE_INVALID

    response = await client.post(
        "/api/v1/marketplace/local/media",
        files={"file": ("tile.png", png_bytes(4, 4), "image/png")},
        headers=member.headers,
    )
    assert response.status_code == 403
