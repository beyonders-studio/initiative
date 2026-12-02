"""Integration tests for platform operator endpoints at /api/v1/operator."""

import csv
import io

from sqlmodel import select

from app.core.audit_events import AuditEventType
from app.models.platform.user import User, UserRole, UserStatus
from app.services.platform import users as users_service
from app.testing import emitted
from app.testing.factories import create_user

#: Every test here drives the API through the real app and a real database.


def _parse_csv(body: bytes) -> tuple[list[str], list[list[str]]]:
    """Strip the UTF-8 BOM and parse the CSV body into (headers, rows)."""
    text = body.decode("utf-8")
    text = text.removeprefix("﻿")
    reader = csv.reader(io.StringIO(text))
    rows = list(reader)
    return rows[0], rows[1:]


async def test_the_roster_and_its_export_mask_every_address_but_ones_own(
    client, acting_user, capfd
):
    """The operator routes are gated on a capability an ordinary account does
    not hold. The roster serves the masked address, not the stored one, and
    the export is a BOM'd CSV attachment masked the same way, recorded with
    its count as a read. ``user_id`` narrows the export to the accounts it
    names: a single account files under its handle, a wider export under the
    platform, and a request that resolves to nobody is a 404 and records
    nothing. ``/me`` serves its own account the whole address."""
    operator = await acting_user("operator", email="operator@example.com")
    one = await acting_user("member", email="alpha@example.com")
    two = await acting_user("member", email="bravo@example.com")
    masked = {"o***r@e***m", "a***a@e***m", "b***o@e***m"}

    for path in ("/api/v1/operator/users/export.csv", "/api/v1/operator/users"):
        refused = await client.get(path, headers=one.headers)
        assert refused.status_code == 403, path

    roster = await client.get("/api/v1/operator/users", headers=operator.headers)
    assert roster.status_code == 200
    assert {u["email"] for u in roster.json()["items"]} == masked
    assert "@example.com" not in roster.text

    own = await client.get("/api/v1/me", headers=operator.headers)
    assert own.status_code == 200
    assert own.json()["email"] == "operator@example.com"

    capfd.readouterr()
    response = await client.get(
        "/api/v1/operator/users/export.csv", headers=operator.headers
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment; filename=" in response.headers["content-disposition"]
    assert "platform-users-" in response.headers["content-disposition"]
    assert response.content.startswith("﻿".encode())

    header_row, data_rows = _parse_csv(response.content)
    assert header_row == [
        "user_id",
        "email",
        "handle",
        "platform_role",
        "status",
        "email_verified",
        "created_at",
        "updated_at",
        "timezone",
        "locale",
    ]
    assert {row[1] for row in data_rows} == masked
    assert not any("@example.com" in row[1] for row in data_rows)

    (line,) = emitted(capfd, AuditEventType.PLATFORM_USERS_EXPORTED)
    assert (line["actor_user_id"], line["target_user_id"], line["guild_id"]) == (
        operator.user.id,
        None,
        None,
    )
    assert line["target"] is None
    assert line["detail"] == {"count": len(data_rows), "subset": False}
    assert line["is_write"] is False

    for ask, expect in (
        ([one.user.id], [one]),
        ([one.user.id, two.user.id], [one, two]),
        ([99998, 99999], []),
    ):
        query = "&".join(f"user_id={user_id}" for user_id in ask)
        response = await client.get(
            f"/api/v1/operator/users/export.csv?{query}", headers=operator.headers
        )
        exported = emitted(capfd, AuditEventType.PLATFORM_USERS_EXPORTED)
        if not expect:
            assert response.status_code == 404, ask
            assert exported == [], ask
            continue
        assert [line["detail"] for line in exported] == [
            {"count": len(expect), "subset": True}
        ], ask

        assert response.status_code == 200, ask
        _, data_rows = _parse_csv(response.content)
        assert {row[0] for row in data_rows} == {str(a.user.id) for a in expect}, ask

        disposition = response.headers["content-disposition"]
        if len(expect) == 1:
            only = expect[0].user
            # Named by handle, never by address.
            assert f"user-{only.id}-{only.username}" in disposition
            assert "@" not in disposition
            assert data_rows[0][1] == "a***a@e***m"
        else:
            assert "platform-users-" in disposition


async def test_an_inactive_account_keeps_its_role_and_an_anonymized_one_awaits_a_hard_delete(
    client, session, acting_user
):
    """Platform role changes on deactivated or anonymized users are refused
    with ``OPERATOR_CANNOT_CHANGE_ROLE_INACTIVE``, in either direction, and
    the role on the row is unchanged. An anonymized row holds nothing left to
    deactivate or to strip, so the one action still open on it is removing
    it."""
    operator = await acting_user("operator")
    for how, start_role, requested in (
        ("deactivate", UserRole.member, "operator"),
        ("deactivate", UserRole.operator, "member"),
        ("anonymize", UserRole.member, "operator"),
        ("anonymize", UserRole.operator, "member"),
    ):
        target = await create_user(session, role=start_role)
        if how == "deactivate":
            await users_service.deactivate_user(session, target.id)
        else:
            await users_service.soft_delete_user(session, target.id)
            # Anonymizing demotes the row, so the role under test is put back
            # directly in the database — the endpoint would refuse to set it.
            row = (await session.exec(select(User).where(User.id == target.id))).one()
            row.role = start_role
            session.add(row)
            await session.commit()

        response = await client.patch(
            f"/api/v1/operator/users/{target.id}/platform-role",
            headers=operator.headers,
            json={"role": requested},
        )

        assert response.status_code == 400, (how, start_role)
        assert response.json()["detail"] == "OPERATOR_CANNOT_CHANGE_ROLE_INACTIVE"
        refreshed = (await session.exec(select(User).where(User.id == target.id))).one()
        assert refreshed.role == start_role, (how, start_role)

    target = await create_user(session)
    await users_service.soft_delete_user(session, target.id)
    for action, expected in (
        ("deactivate", 400),
        ("soft_delete", 400),
        ("hard_delete", 200),
    ):
        response = await client.request(
            "DELETE",
            f"/api/v1/operator/users/{target.id}",
            headers=operator.headers,
            json={"action": action},
        )
        assert response.status_code == expected, action
        if expected == 400:
            assert response.json()["detail"] == "OPERATOR_ALREADY_ANONYMIZED"


async def test_changes_to_an_active_account_complete_and_answer_it_masked(
    client, session, acting_user
):
    """Demoting an active operator runs the last-holder check and completes.
    Each single-account route returns the account it changed, so each is its
    own read of an address and masks it as the roster does."""
    operator = await acting_user("operator")
    target = await create_user(
        session, role=UserRole.operator, email="target@example.com"
    )

    demoted = await client.patch(
        f"/api/v1/operator/users/{target.id}/platform-role",
        headers=operator.headers,
        json={"role": "member"},
    )
    assert demoted.status_code == 200, demoted.text
    assert demoted.json()["email"] == "t***t@e***m"
    refreshed = (await session.exec(select(User).where(User.id == target.id))).one()
    assert refreshed.role == UserRole.member

    suspend = await client.post(
        f"/api/v1/operator/users/{target.id}/suspension",
        headers=operator.headers,
        json={"suspended": True},
    )
    assert suspend.status_code == 200
    assert suspend.json()["email"] == "t***t@e***m"


async def test_platform_roster_is_paged_searched_and_sorted(
    client, session, acting_user
):
    """The roster is read a page at a time, searched by handle and sorted on
    the server."""
    owner = await acting_user("owner")
    first = await create_user(session, username="vexquorra", discriminator=42)
    second = await create_user(
        session, username="vexquorrabis", status=UserStatus.suspended
    )
    url = "/api/v1/operator/users"

    async def ids(**params) -> list[int]:
        response = await client.get(url, params=params, headers=owner.headers)
        assert response.status_code == 200, response.text
        return [row["id"] for row in response.json()["items"]]

    page = (
        await client.get(url, params={"page_size": 2}, headers=owner.headers)
    ).json()
    assert page["total_count"] == 3
    assert page["has_next"] is True
    assert [row["id"] for row in page["items"]] == [owner.user.id, first.id]

    assert set(await ids(search="vexquorra")) == {first.id, second.id}
    assert await ids(search="vexquorra#0042") == [first.id]
    assert (await ids(sort_by="status", sort_dir="desc"))[0] == second.id
