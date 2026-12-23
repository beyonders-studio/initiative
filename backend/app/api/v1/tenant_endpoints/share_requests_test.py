"""Asking for something you can't open or edit, and answering, end to end."""

from sqlmodel import select

from app.models.platform.guild import CommunityRole
from app.models.platform.notification import Notification, NotificationType
from app.models.tenant.initiative import InitiativeRoleModel
from app.models.tenant.share_request import ShareRequest
from app.services.platform import app_settings as app_settings_service
from app.services.platform import rules
from app.testing import (
    create_collection,
    create_file,
    create_guest,
    create_project,
    create_resource_grant,
    create_task,
    get_auth_headers,
)
from app.testing.notices import drain_notices


async def _told(session, user_id: int, ntype: NotificationType) -> list[Notification]:
    await drain_notices()
    return list(
        (
            await session.exec(
                select(Notification).where(
                    Notification.user_id == user_id, Notification.type == ntype
                )
            )
        ).all()
    )


async def test_a_member_asks_for_what_they_cannot_open_and_the_owner_answers(
    client, session, acting_user
):
    """A member of the initiative who can't open the owner's files asks for
    one; the owner shares it, or says a silent no that tells them nothing. A
    task is asked for through its project, and a collection counts what its
    reader cannot open and asks for all of it in one batch. A request is
    answered by whatever sharing reaches the requester, not only by a yes.
    Nothing outside the reader's initiatives can be asked about, and leaving
    the initiative takes what they asked for."""
    owner = await acting_user(guild_role=CommunityRole.member, initiative=True)
    reader = await acting_user(
        guild_role=CommunityRole.member,
        guild=owner.guild,
        initiative=owner.initiative,
        initiative_role="member",
    )

    project = await create_project(session, owner.initiative, owner.user)
    task = await create_task(session, project)
    project_id, task_id = project.id, task.id
    standing = await client.get(
        reader.g(f"/share-requests/standing?kind=task&entity_id={task_id}"),
        headers=reader.headers,
    )
    assert (standing.json()["resource_type"], standing.json()["resource_id"]) == (
        "project",
        project_id,
    )

    file = await create_file(session, owner.initiative, owner.user, name="Budget")
    file_id = file.id
    outsider = await acting_user(
        guild_role=CommunityRole.member, guild=owner.guild, initiative=True
    )
    standing = await client.get(
        outsider.g(f"/share-requests/standing?kind=file&entity_id={file_id}"),
        headers=outsider.headers,
    )
    asked = await client.post(
        outsider.g("/share-requests"),
        json={"resource_type": "file", "resource_id": file_id},
        headers=outsider.headers,
    )
    missing = await client.get(
        outsider.g("/share-requests/standing?kind=file&entity_id=99999"),
        headers=outsider.headers,
    )
    # The same answer as for nothing at all.
    assert standing.status_code == asked.status_code == missing.status_code == 404
    assert standing.json() == missing.json()

    assert (
        await client.get(owner.g(f"/files/{file_id}"), headers=reader.headers)
    ).status_code in (403, 404)
    standing = await client.get(
        reader.g(f"/share-requests/standing?kind=file&entity_id={file_id}"),
        headers=reader.headers,
    )
    assert standing.json() == {
        "resource_type": "file",
        "resource_id": file_id,
        "initiative_id": owner.initiative.id,
        "level": None,
        "pending": None,
    }

    asked = await client.post(
        reader.g("/share-requests"),
        json={"resource_type": "file", "resource_id": file_id, "message": "For May"},
        headers=reader.headers,
    )
    assert asked.status_code == 201 and asked.json()["count"] == 1
    again = await client.post(
        reader.g("/share-requests"),
        json={"resource_type": "file", "resource_id": file_id},
        headers=reader.headers,
    )
    assert again.json()["code"] == "SHARE_REQUEST_ALREADY_PENDING"
    assert (
        len(await _told(session, owner.user.id, NotificationType.share_requested)) == 1
    )

    waiting = await client.get(
        owner.g(f"/share-requests?batch_id={asked.json()['batch_id']}"),
        headers=owner.headers,
    )
    (request,) = waiting.json()["items"]
    assert (request["resource_name"], request["message"], request["level"]) == (
        "Budget",
        "For May",
        "read",
    )
    # The requester answers nothing of their own.
    assert (
        await client.post(
            reader.g("/share-requests/answer"),
            json={"ids": [request["id"]], "approve": True},
            headers=reader.headers,
        )
    ).json()["code"] == "SHARE_REQUEST_CANNOT_ANSWER"

    answered = await client.post(
        owner.g("/share-requests/answer"),
        json={"ids": [request["id"]], "approve": True},
        headers=owner.headers,
    )
    assert answered.status_code == 204
    assert (
        await client.get(owner.g(f"/files/{file_id}"), headers=reader.headers)
    ).status_code == 200
    assert (
        len(await _told(session, reader.user.id, NotificationType.share_granted)) == 1
    )

    # A silent no tells the requester nothing.
    declined = await create_file(session, owner.initiative, owner.user)
    declined_id = declined.id
    asked = await client.post(
        reader.g("/share-requests"),
        json={"resource_type": "file", "resource_id": declined_id},
        headers=reader.headers,
    )
    (request,) = (
        await client.get(
            owner.g(f"/share-requests?batch_id={asked.json()['batch_id']}"),
            headers=owner.headers,
        )
    ).json()["items"]
    await client.post(
        owner.g("/share-requests/answer"),
        json={"ids": [request["id"]], "approve": False},
        headers=owner.headers,
    )
    assert await _told(session, reader.user.id, NotificationType.share_declined) == []
    standing = await client.get(
        reader.g(f"/share-requests/standing?kind=file&entity_id={declined_id}"),
        headers=reader.headers,
    )
    assert standing.json()["pending"] is None

    shown = await create_file(session, owner.initiative, owner.user)
    await create_resource_grant(session, shown, all_initiative_members=True)
    hidden = [
        await create_file(session, owner.initiative, owner.user) for _ in range(2)
    ]
    collection = await create_collection(
        session, owner.initiative, owner.user, files=[shown, *hidden]
    )
    collection_id = collection.id
    read = await client.get(
        reader.g(f"/collections/{collection_id}"), headers=reader.headers
    )
    assert (read.json()["file_count"], read.json()["hidden_files"]) == (
        1,
        {"count": 2, "requested": 0},
    )
    requested_before = len(
        await _told(session, owner.user.id, NotificationType.share_requested)
    )
    asked = await client.post(
        reader.g("/share-requests"),
        json={
            "resource_type": "file",
            "collection_id": collection_id,
            "level": "write",
        },
        headers=reader.headers,
    )
    assert asked.json()["count"] == 2
    read = await client.get(
        reader.g(f"/collections/{collection_id}"), headers=reader.headers
    )
    assert read.json()["hidden_files"] == {"count": 2, "requested": 2}
    # One notice for the batch, not one per file.
    assert (
        len(await _told(session, owner.user.id, NotificationType.share_requested))
        == requested_before + 1
    )

    # Here, the sharing settings give their role edit.
    edited = await create_file(session, owner.initiative, owner.user, name="Plan")
    edited_id = edited.id
    await client.post(
        reader.g("/share-requests"),
        json={"resource_type": "file", "resource_id": edited_id, "level": "write"},
        headers=reader.headers,
    )
    role_id = (
        await session.exec(
            select(InitiativeRoleModel.id).where(
                InitiativeRoleModel.initiative_id == owner.initiative.id,
                InitiativeRoleModel.name == "member",
            )
        )
    ).one()

    async def share(level: str, note: str | None = None):
        shared = await client.put(
            owner.g(f"/files/{edited_id}/grants"),
            params={"note": note} if note else {},
            json=[{"role_id": role_id, "level": level}],
            headers=owner.headers,
        )
        assert shared.status_code == 200, shared.text

    async def edit_request() -> ShareRequest:
        (row,) = (
            await session.exec(
                select(ShareRequest)
                .where(ShareRequest.resource_id == edited_id)
                .execution_options(populate_existing=True)
            )
        ).all()
        return row

    async def told_levels() -> list[str]:
        told = await _told(session, reader.user.id, NotificationType.share_granted)
        return sorted(
            n.data["level"] for n in told if n.data.get("entity_id") == edited_id
        )

    # View is less than they asked for: told once, and the request stays open
    # however often the sharing is saved again.
    await share("read")
    await share("read", note="Still only view")
    assert (await edit_request()).status == "pending"
    assert await told_levels() == ["read"]

    await share("write")
    answered = await edit_request()
    assert (answered.status, answered.granted_level, answered.scope) == (
        "approved",
        "write",
        "role",
    )
    assert answered.resolved_by == owner.user.id and answered.resolved_at is not None
    assert await told_levels() == ["read", "write"]

    left = await create_file(session, owner.initiative, owner.user)
    asked = await client.post(
        reader.g("/share-requests"),
        json={"resource_type": "file", "resource_id": left.id},
        headers=reader.headers,
    )
    batch = asked.json()["batch_id"]
    removed = await client.delete(
        owner.g(f"/initiatives/{owner.initiative.id}/members/{reader.user.id}"),
        headers=owner.headers,
    )
    assert removed.status_code == 204
    assert (
        await client.get(
            owner.g(f"/share-requests?batch_id={batch}"), headers=owner.headers
        )
    ).json()["items"] == []


async def test_an_item_guest_asks_to_edit_and_a_share_with_everyone_reaches_them(
    client, session, acting_user
):
    await app_settings_service.ensure_settings_row(session)
    await rules.put(session, "guests_enabled", True)
    await session.commit()
    owner = await acting_user(guild_role=CommunityRole.member, initiative=True)
    given = await create_file(session, owner.initiative, owner.user)
    other = await create_file(session, owner.initiative, owner.user)
    guest = await create_guest(session, owner.guild)
    await create_resource_grant(session, given, user=guest)
    headers = get_auth_headers(guest)
    given_id, other_id = given.id, other.id

    # Nothing beyond what was given is known to them.
    assert (
        await client.post(
            owner.g("/share-requests"),
            json={"resource_type": "file", "resource_id": other_id},
            headers=headers,
        )
    ).status_code == 404
    asked = await client.post(
        owner.g("/share-requests"),
        json={"resource_type": "file", "resource_id": given_id, "level": "write"},
        headers=headers,
    )
    assert asked.status_code == 201
    (request,) = (
        await client.get(
            owner.g(f"/share-requests?batch_id={asked.json()['batch_id']}"),
            headers=owner.headers,
        )
    ).json()["items"]
    assert request["guest_until"] is not None

    await client.post(
        owner.g("/share-requests/answer"),
        json={"ids": [request["id"]], "approve": True, "scope": "initiative"},
        headers=owner.headers,
    )

    standing = await client.get(
        owner.g(f"/share-requests/standing?kind=file&entity_id={given_id}"),
        headers=headers,
    )
    assert standing.json()["level"] == "write"
