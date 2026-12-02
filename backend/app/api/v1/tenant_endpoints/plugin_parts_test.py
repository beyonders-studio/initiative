"""The routes a container plug-in hands its backup part over on and reads its
restored part back from.

The part's own token is the only way in: for its own part, in its own
direction, before its deadline, while its install is live in the community,
and refused the same way otherwise. An upload is stored once and within the
backup's limit; a restore reads its part and id map, and reports once.
"""

from __future__ import annotations

import httpx2
import pytest

from app.core.messages import PluginPartMessages
from app.models.tenant.data_job import DataJobStatus
from app.schemas.tenant.backup_export import PluginPartState
from app.services.storage import get_guild_storage
from app.services.tenant.plugin_parts_test import (
    answering,
    ask,
    overdue,
    parts,
    queue_restore,
    setup,
    sign_and_resolve,
    visit,
)
from app.testing import (
    create_export_job,
    create_guild,
    create_import_job,
    set_install_state,
)


@pytest.fixture(autouse=True)
def _signing(monkeypatch):
    sign_and_resolve(monkeypatch)


def _upload_headers(token: str | None, **extra: str) -> dict[str, str]:
    headers = {
        "Content-Type": "application/octet-stream",
        "Initiative-Part-Format": "hoard-dump",
        "Initiative-Part-Schema-Version": "3",
        **extra,
    }
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    return headers


async def _asked(session, plugins, user, guild, install, **kwargs):
    """A backup that asked our plug-in for its part: the backup, the part, the
    address it was given and its token."""
    job = await create_export_job(
        session,
        guild,
        user,
        source="community",
        format="zip",
        status=DataJobStatus.running,
    )
    asked = await ask(guild.id, job.id, install.id, **kwargs)
    assert asked is not None
    upload = plugins.sent("backup")[-1]["backup"]["upload"]
    return job, asked.part_id, httpx2.URL(upload["url"]).path, upload["token"]


async def _restored(session, plugins, user, guild, install, tmp_path):
    """A restore that handed our plug-in its part: the restore, the part, and
    what the ``restore`` hook carried."""
    job = await create_import_job(session, guild, user, status=DataJobStatus.running)
    part_id = await queue_restore(guild.id, job.id, install.id, tmp_path)
    await visit(guild.id)
    return job, part_id, plugins.sent("restore")[-1]["restore"]


async def _chunks(body: bytes):
    for at in range(0, len(body), 3):
        yield body[at : at + 3]


async def test_an_upload_is_stored_once_through_its_own_live_token_within_its_limit(
    client, session, monkeypatch
):
    user, guild, install, _backup = await setup(session)
    plugins = answering(monkeypatch, backup=[202])
    job, part_id, path, token = await _asked(session, plugins, user, guild, install)
    other = await create_guild(session)

    # An upload says its format and schema version.
    for headers in (
        {"Initiative-Part-Format": ""},
        {"Initiative-Part-Format": "x" * 65},
        {"Initiative-Part-Schema-Version": "three"},
        {"Initiative-Part-Schema-Version": "-1"},
    ):
        response = await client.put(
            path, content=b"rows", headers=_upload_headers(token, **headers)
        )
        assert response.status_code == 422, headers
        assert response.json()["detail"] == PluginPartMessages.INVALID_HEADERS

    # Only the part's own live token opens it.
    refused = [
        await client.put(path, content=b"x", headers=_upload_headers(None)),
        await client.put(path, content=b"x", headers=_upload_headers("wrong")),
        await client.put(
            path.replace(f"/c/{guild.id}/", f"/c/{other.id}/"),
            content=b"x",
            headers=_upload_headers(token),
        ),
        # A backup part's token opens none of a restore's routes.
        await client.get(f"{path}/data", headers=_upload_headers(token)),
        await client.get(f"{path}/id-map", headers=_upload_headers(token)),
        await client.post(
            f"{path}/report",
            json={"status": "done"},
            headers={"Authorization": f"Bearer {token}"},
        ),
    ]
    await set_install_state(session, guild.id, install.id, suspended=True)
    refused.append(await client.put(path, content=b"x", headers=_upload_headers(token)))
    await set_install_state(session, guild.id, install.id, suspended=False)
    # Nor once its deadline has passed.
    late_job, late_part, late_path, late_token = await _asked(
        session, plugins, user, guild, install
    )
    await overdue(session, guild.id, late_job.id)
    refused.append(
        await client.put(late_path, content=b"x", headers=_upload_headers(late_token))
    )

    assert [r.status_code for r in refused] == [404] * len(refused)
    assert {r.json()["detail"] for r in refused} == {PluginPartMessages.NOT_FOUND}
    assert token not in "".join(r.text for r in refused)
    assert late_token not in "".join(r.text for r in refused)
    assert (await parts(session, guild.id, job.id))[part_id].state is (
        PluginPartState.pending
    )
    assert (await parts(session, guild.id, late_job.id))[late_part].state is (
        PluginPartState.pending
    )

    response = await client.put(
        path, content=b"hoard rows", headers=_upload_headers(token)
    )
    assert response.status_code == 204
    part = (await parts(session, guild.id, job.id))[part_id]
    assert (part.state, part.format, part.schema_version, part.size) == (
        PluginPartState.included,
        "hoard-dump",
        3,
        10,
    )
    assert part.file_ref is not None
    blob = get_guild_storage(guild.id).open_readable(part.file_ref)
    assert blob is not None and blob.path is not None
    assert blob.path.read_bytes() == b"hoard rows"
    again = await client.put(path, content=b"other", headers=_upload_headers(token))
    assert again.status_code == 409
    assert again.json()["detail"] == PluginPartMessages.ALREADY_UPLOADED
    assert (await parts(session, guild.id, job.id))[part_id].file_ref == part.file_ref

    # An upload over its limit, sent whole or streamed, is refused and closes
    # the part.
    body = b"0123456789"
    for streamed, limit in ((False, 8), (True, 8), (False, 0), (True, 0)):
        over_job, over_part, over_path, over_token = await _asked(
            session, plugins, user, guild, install, upload_limit=limit
        )
        response = await client.put(
            over_path,
            content=_chunks(body) if streamed else body,
            headers=_upload_headers(over_token),
        )
        assert response.status_code == 413, (streamed, limit)
        assert response.json()["detail"] == PluginPartMessages.TOO_LARGE
        part = (await parts(session, guild.id, over_job.id))[over_part]
        assert (part.state, part.file_ref) == (PluginPartState.too_large, None)
        again = await client.put(
            over_path, content=b"0", headers=_upload_headers(over_token)
        )
        assert again.status_code == 409, (streamed, limit)


async def test_the_plugin_reads_its_restored_part_and_reports_once(
    client, session, monkeypatch, tmp_path
):
    """A restore token opens its own part before its deadline, and a report
    says done or failed."""
    user, guild, install, _backup = await setup(session)
    plugins = answering(monkeypatch, restore=[202])
    job, part_id, restore = await _restored(
        session, plugins, user, guild, install, tmp_path
    )
    token = restore["download"]["token"]
    auth = {"Authorization": f"Bearer {token}"}
    data = httpx2.URL(restore["download"]["url"]).path
    id_map = httpx2.URL(restore["id_map"]["url"]).path
    report = httpx2.URL(restore["report"]["url"]).path

    for body in (
        b'{"status": "maybe"}',
        b'{"status": "done", "detail": "' + b"x" * 501 + b'"}',
        b'{"status": "done", "detail": 7}',
        b"not json",
    ):
        response = await client.post(
            report,
            content=body,
            headers={**auth, "Content-Type": "application/json"},
        )
        assert response.status_code == 422, body
        assert response.json()["detail"] == PluginPartMessages.INVALID_REPORT
    refused = [
        await client.get(data, headers={"Authorization": "Bearer wrong"}),
        # A restored part takes no upload.
        await client.put(
            data.removesuffix("/data"), content=b"x", headers=_upload_headers(token)
        ),
    ]
    assert [r.status_code for r in refused] == [404] * len(refused)
    assert (await parts(session, guild.id, job.id))[part_id].state is (
        PluginPartState.pending
    )

    read = await client.get(data, headers=auth)
    mapped = await client.get(id_map, headers=auth)
    reported = await client.post(
        report, json={"status": "done", "detail": "wrote 12 rows"}, headers=auth
    )
    assert (read.status_code, read.content) == (200, b"hoard rows")
    assert mapped.status_code == 200
    assert mapped.json() == {"initiatives": {"7": 70}, "members": {}, "items": {}}
    assert reported.status_code == 204
    part = (await parts(session, guild.id, job.id))[part_id]
    assert (part.state, part.detail) == (PluginPartState.done, "wrote 12 rows")
    again = await client.post(report, json={"status": "failed"}, headers=auth)
    assert again.status_code == 409
    assert again.json()["detail"] == PluginPartMessages.ALREADY_REPORTED

    # Once its deadline has passed, a restore's token opens none of its routes.
    late_job, late_part, late = await _restored(
        session, plugins, user, guild, install, tmp_path
    )
    await overdue(session, guild.id, late_job.id)
    late_auth = {"Authorization": f"Bearer {late['download']['token']}"}
    refused = [
        await client.get(httpx2.URL(late["download"]["url"]).path, headers=late_auth),
        await client.get(httpx2.URL(late["id_map"]["url"]).path, headers=late_auth),
        await client.post(
            httpx2.URL(late["report"]["url"]).path,
            json={"status": "done"},
            headers=late_auth,
        ),
    ]
    assert [r.status_code for r in refused] == [404] * len(refused)
    assert (await parts(session, guild.id, late_job.id))[late_part].state is (
        PluginPartState.pending
    )
