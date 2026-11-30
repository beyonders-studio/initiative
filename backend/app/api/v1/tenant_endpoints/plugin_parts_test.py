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
from app.testing import create_guild, create_import_job, set_install_state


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


async def _asked(session, monkeypatch, **kwargs):
    """A backup that asked our plug-in for its part: the part, the address it
    was given and its token."""
    _user, guild, install, job = await setup(session)
    plugins = answering(monkeypatch, backup=[202])
    asked = await ask(guild.id, job.id, install.id, **kwargs)
    assert asked is not None
    ((sent),) = plugins.sent("backup")
    upload = sent["backup"]["upload"]
    return (
        guild,
        install,
        job,
        asked.part_id,
        httpx2.URL(upload["url"]).path,
        upload["token"],
    )


async def _restored(session, monkeypatch, tmp_path):
    """A restore that handed our plug-in its part: the part, and what the
    ``restore`` hook carried."""
    user, guild, install, _backup = await setup(session)
    job = await create_import_job(session, guild, user, status=DataJobStatus.running)
    plugins = answering(monkeypatch, restore=[202])
    part_id = await queue_restore(guild.id, job.id, install.id, tmp_path)
    await visit(guild.id)
    ((sent),) = plugins.sent("restore")
    return guild, install, job, part_id, sent["restore"]


async def _chunks(body: bytes):
    for at in range(0, len(body), 3):
        yield body[at : at + 3]


class TestUpload:
    async def test_an_upload_is_stored_once(self, client, session, monkeypatch):
        guild, _install, job, part_id, path, token = await _asked(session, monkeypatch)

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
        assert (await parts(session, guild.id, job.id))[
            part_id
        ].file_ref == part.file_ref

    async def test_only_the_parts_own_live_token_opens_it(
        self, client, session, monkeypatch
    ):
        guild, install, job, part_id, path, token = await _asked(session, monkeypatch)
        other = await create_guild(session)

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
        refused.append(
            await client.put(path, content=b"x", headers=_upload_headers(token))
        )
        await set_install_state(session, guild.id, install.id, suspended=False)
        await overdue(session, guild.id, job.id)
        refused.append(
            await client.put(path, content=b"x", headers=_upload_headers(token))
        )

        assert [r.status_code for r in refused] == [404] * len(refused)
        assert {r.json()["detail"] for r in refused} == {PluginPartMessages.NOT_FOUND}
        assert token not in "".join(r.text for r in refused)
        assert (await parts(session, guild.id, job.id))[part_id].state is (
            PluginPartState.pending
        )

    @pytest.mark.parametrize(
        ("streamed", "limit"), [(False, 8), (True, 8), (False, 0), (True, 0)]
    )
    async def test_an_upload_over_its_limit_is_refused_and_closes_the_part(
        self, client, session, monkeypatch, streamed, limit
    ):
        guild, _install, job, part_id, path, token = await _asked(
            session, monkeypatch, upload_limit=limit
        )
        body = b"0123456789"

        response = await client.put(
            path,
            content=_chunks(body) if streamed else body,
            headers=_upload_headers(token),
        )

        assert response.status_code == 413
        assert response.json()["detail"] == PluginPartMessages.TOO_LARGE
        part = (await parts(session, guild.id, job.id))[part_id]
        assert (part.state, part.file_ref) == (PluginPartState.too_large, None)
        again = await client.put(path, content=b"0", headers=_upload_headers(token))
        assert again.status_code == 409

    @pytest.mark.parametrize(
        "headers",
        [
            {"Initiative-Part-Format": ""},
            {"Initiative-Part-Format": "x" * 65},
            {"Initiative-Part-Schema-Version": "three"},
            {"Initiative-Part-Schema-Version": "-1"},
        ],
    )
    async def test_an_upload_says_its_format_and_schema_version(
        self, client, session, monkeypatch, headers
    ):
        guild, _install, job, part_id, path, token = await _asked(session, monkeypatch)

        response = await client.put(
            path, content=b"rows", headers=_upload_headers(token, **headers)
        )

        assert response.status_code == 422
        assert response.json()["detail"] == PluginPartMessages.INVALID_HEADERS
        assert (await parts(session, guild.id, job.id))[part_id].state is (
            PluginPartState.pending
        )


class TestRestore:
    async def test_the_plugin_reads_its_part_and_reports_once(
        self, client, session, monkeypatch, tmp_path
    ):
        guild, _install, job, part_id, restore = await _restored(
            session, monkeypatch, tmp_path
        )
        auth = {"Authorization": f"Bearer {restore['download']['token']}"}

        data = await client.get(
            httpx2.URL(restore["download"]["url"]).path, headers=auth
        )
        id_map = await client.get(
            httpx2.URL(restore["id_map"]["url"]).path, headers=auth
        )
        report = httpx2.URL(restore["report"]["url"]).path
        reported = await client.post(
            report, json={"status": "done", "detail": "wrote 12 rows"}, headers=auth
        )

        assert (data.status_code, data.content) == (200, b"hoard rows")
        assert id_map.status_code == 200
        assert id_map.json() == {"initiatives": {"7": 70}, "members": {}, "items": {}}
        assert reported.status_code == 204
        part = (await parts(session, guild.id, job.id))[part_id]
        assert (part.state, part.detail) == (PluginPartState.done, "wrote 12 rows")
        again = await client.post(report, json={"status": "failed"}, headers=auth)
        assert again.status_code == 409
        assert again.json()["detail"] == PluginPartMessages.ALREADY_REPORTED

    @pytest.mark.parametrize(
        "body",
        [
            b'{"status": "maybe"}',
            b'{"status": "done", "detail": "' + b"x" * 501 + b'"}',
            b'{"status": "done", "detail": 7}',
            b"not json",
        ],
    )
    async def test_a_report_says_done_or_failed(
        self, client, session, monkeypatch, tmp_path, body
    ):
        guild, _install, job, part_id, restore = await _restored(
            session, monkeypatch, tmp_path
        )

        response = await client.post(
            httpx2.URL(restore["report"]["url"]).path,
            content=body,
            headers={
                "Authorization": f"Bearer {restore['download']['token']}",
                "Content-Type": "application/json",
            },
        )

        assert response.status_code == 422
        assert response.json()["detail"] == PluginPartMessages.INVALID_REPORT
        assert (await parts(session, guild.id, job.id))[part_id].state is (
            PluginPartState.pending
        )

    async def test_a_restore_token_opens_its_own_part_before_its_deadline(
        self, client, session, monkeypatch, tmp_path
    ):
        guild, _install, job, part_id, restore = await _restored(
            session, monkeypatch, tmp_path
        )
        token = restore["download"]["token"]
        data = httpx2.URL(restore["download"]["url"]).path
        upload = data.removesuffix("/data")

        refused = [
            await client.get(data, headers={"Authorization": "Bearer wrong"}),
            # A restored part takes no upload.
            await client.put(upload, content=b"x", headers=_upload_headers(token)),
        ]
        await overdue(session, guild.id, job.id)
        auth = {"Authorization": f"Bearer {token}"}
        refused += [
            await client.get(data, headers=auth),
            await client.get(httpx2.URL(restore["id_map"]["url"]).path, headers=auth),
            await client.post(
                httpx2.URL(restore["report"]["url"]).path,
                json={"status": "done"},
                headers=auth,
            ),
        ]

        assert [r.status_code for r in refused] == [404] * len(refused)
        assert (await parts(session, guild.id, job.id))[part_id].state is (
            PluginPartState.pending
        )
