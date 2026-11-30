"""A container plug-in's part of a backup and of its restore: who is asked,
how an answer settles the part, and when a restore reaches the plug-in.

Only a container whose listing this project publishes is sent ``backup`` or
``restore``; a third party's container and a declarative plug-in never are.
``backup`` goes at once and its answer is the part's state; ``restore`` waits
on the community's hook queue behind the install's ``installed``, and carries
a token minted as it is sent, kept only as its hash.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
from datetime import UTC, datetime, timedelta

import httpx2
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519
from sqlalchemy import update
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.db import cohorts
from app.db.request_context import SystemGuild, Unattributed
from app.db.session import set_rls_context
from app.models.platform.marketplace import MarketplaceListing
from app.models.platform.plugin_community_hook import PluginCommunityHook
from app.models.tenant.data_job import DataJob, DataJobStatus
from app.models.tenant.guild_plugin import GuildPlugin
from app.schemas.tenant.backup_export import PluginPartState
from app.services import safe_http
from app.services.marketplace import community_hooks
from app.services.marketplace.registration_lookup import invalidate_registrations
from app.services.tenant import plugin_connection_flows, plugin_parts
from app.services.webhook_target_url import ValidatedTarget
from app.testing import (
    create_export_job,
    create_guild,
    create_guild_plugin,
    create_import_job,
    create_plugin_service_registration,
    create_user,
    marketplace_uid,
    route_session_to_guild,
    set_install_state,
)

OURS = "beyonders-studio.hoard"
OURS_UID = marketplace_uid("HOARD")
THEIRS = "acme.vault"
THEIRS_UID = marketplace_uid("ACMEVAVT")
DECLARED_UID = marketplace_uid("GITHVB")

_KEY = ed25519.Ed25519PrivateKey.generate()
_PEM = _KEY.private_bytes(
    serialization.Encoding.PEM,
    serialization.PrivateFormat.PKCS8,
    serialization.NoEncryption(),
).decode()


class Plugins:
    """Every plug-in's hook route: answers each hook with the next status in
    its list (the last repeating), or raises the exception given there, and
    keeps what it was sent as ``(host, hook, claims, body)``."""

    def __init__(self, **answers: list[int | Exception]) -> None:
        self.answers = {hook: list(statuses) for hook, statuses in answers.items()}
        self.calls: list[tuple[str, str, dict, dict]] = []

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        hook = request.url.path.rsplit("/", 1)[-1]
        token = request.headers["authorization"].removeprefix("Bearer ")
        claims = jwt.decode(
            token,
            _KEY.public_key(),
            algorithms=["EdDSA"],
            options={"verify_aud": False},
        )
        host = request.headers["host"].split(".")[0]
        self.calls.append((host, hook, claims, json.loads(request.content or b"{}")))
        statuses = self.answers.get(hook, [204])
        answer = statuses.pop(0) if len(statuses) > 1 else statuses[0]
        if isinstance(answer, Exception):
            raise answer
        return httpx2.Response(answer)

    def sent(self, hook: str) -> list[dict]:
        return [body for _, called, _, body in self.calls if called == hook]


def sign_and_resolve(monkeypatch) -> None:
    """Sign lifecycle tokens with a key of the test's, and resolve every
    plug-in's address to a public one."""
    monkeypatch.setattr(settings, "PLUGIN_PLATFORM_SIGNING_PRIVATE_KEY_PEM", _PEM)
    monkeypatch.setattr(settings, "PLUGIN_PLATFORM_SIGNING_KEY_ID", "plugin-platform-1")

    async def resolve(url: str, *, allow_private: bool = False) -> ValidatedTarget:
        return ValidatedTarget(
            hostname=httpx2.URL(url).host,
            addresses=(ipaddress.ip_address("93.184.216.34"),),
        )

    monkeypatch.setattr(safe_http, "resolve_validated_target_async", resolve)


@pytest.fixture(autouse=True)
def _signing(monkeypatch):
    sign_and_resolve(monkeypatch)


def answering(monkeypatch, **answers: list[int | Exception]) -> Plugins:
    plugins = Plugins(**answers)
    monkeypatch.setattr(
        plugin_connection_flows, "http_transport", httpx2.MockTransport(plugins.handle)
    )
    return plugins


async def container(
    session: AsyncSession,
    guild,
    user,
    *,
    public_id: str = OURS,
    uid: str = OURS_UID,
    source: str = "registry",
) -> GuildPlugin:
    """A container install of a listing ``source`` publishes as
    ``public_id``, with its registration."""
    session.add(
        MarketplaceListing(
            uid=uid,
            public_id=public_id,
            kind="plugin",
            source=source,
            name=public_id,
            publisher="Tests",
            description="A plug-in for tests.",
            avatar_url="/marketplace/test.svg",
        )
    )
    await session.commit()
    await create_plugin_service_registration(
        session,
        public_id=public_id,
        listing_uid=uid,
        base_url=f"https://{public_id.split('.')[0]}.example.test",
    )
    install = await create_guild_plugin(
        session,
        guild,
        user,
        definition={"plugin_kind": "service", "service": {"public_id": public_id}},
        listing_uid=uid,
    )
    invalidate_registrations()
    return install


async def setup(session: AsyncSession):
    """A community with our container installed, and a backup running."""
    user = await create_user(session)
    guild = await create_guild(session, creator=user)
    install = await container(session, guild, user)
    job = await create_export_job(
        session,
        guild,
        user,
        source="community",
        format="zip",
        status=DataJobStatus.running,
    )
    return user, guild, install, job


async def ask(guild_id: int, job_id: int, install_id: int, **kwargs):
    """Ask for the install's part, as the backup worker does: on the system
    engine, routed into the community."""
    async with cohorts.system_session(guild_id) as s:
        await set_rls_context(s, SystemGuild(guild_id))
        job = await s.get(DataJob, job_id)
        install = await s.get(GuildPlugin, install_id)
        assert job is not None and install is not None
        return await plugin_parts.ask_backup(
            s,
            guild_id=guild_id,
            job=job,
            install=install,
            initiative_id=kwargs.pop("initiative_id", None),
            **kwargs,
        )


async def queue_restore(guild_id: int, job_id: int, install_id: int, tmp_path) -> str:
    """Hand the install's plug-in a restored part, as the restore does."""
    data = tmp_path / "part.bin"
    data.write_bytes(b"hoard rows")
    async with cohorts.system_session(guild_id) as s:
        await set_rls_context(s, SystemGuild(guild_id))
        job = await s.get(DataJob, job_id)
        install = await s.get(GuildPlugin, install_id)
        assert job is not None and install is not None
        part_id = await plugin_parts.queue_restore(
            s,
            guild_id=guild_id,
            job=job,
            install=install,
            data=data,
            format="hoard-dump",
            schema_version=3,
            id_map={"initiatives": {"7": 70}, "members": {}, "items": {}},
            initiative_id=None,
        )
        await s.commit()
    assert part_id is not None
    return part_id


async def job_now(session: AsyncSession, guild_id: int, job_id: int) -> DataJob:
    """The job's row as it stands, read on the test's own session."""
    await route_session_to_guild(session, guild_id)
    return (
        await session.exec(
            select(DataJob)
            .where(DataJob.id == job_id)
            .execution_options(populate_existing=True)
        )
    ).one()


async def raw_parts(session: AsyncSession, guild_id: int, job_id: int) -> dict:
    job = await job_now(session, guild_id, job_id)
    await session.commit()
    return job.plugin_parts


async def parts(session: AsyncSession, guild_id: int, job_id: int):
    job = await job_now(session, guild_id, job_id)
    await session.commit()
    return {part.id: part for part in plugin_parts.parts_of(job)}


async def overdue(session: AsyncSession, guild_id: int, job_id: int) -> None:
    """As if every part's deadline had passed."""
    job = await job_now(session, guild_id, job_id)
    past = (datetime.now(UTC) - timedelta(seconds=1)).isoformat()
    job.plugin_parts = {
        part_id: {**entry, "expires_at": past}
        for part_id, entry in job.plugin_parts.items()
    }
    session.add(job)
    await session.commit()


async def visit(guild_id: int) -> None:
    """One visit of the community's hook queue."""
    async with cohorts.system_session(guild_id) as s:
        await set_rls_context(s, SystemGuild(guild_id))
        await community_hooks.visit(s, guild_id)
        await s.commit()


async def come_due(session: AsyncSession, guild_id: int) -> None:
    """As if every queued hook's retry wait had passed."""
    await set_rls_context(session, Unattributed())
    await session.exec(
        update(PluginCommunityHook)
        .where(PluginCommunityHook.guild_id == guild_id)
        .values(next_attempt_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    await session.commit()


def sha256(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class TestWhoIsAsked:
    async def test_only_a_container_we_publish_is_sent_backup(
        self, session, monkeypatch
    ):
        user, guild, ours, job = await setup(session)
        theirs = await container(session, guild, user, public_id=THEIRS, uid=THEIRS_UID)
        session.add(
            MarketplaceListing(
                uid=DECLARED_UID,
                public_id="core.github",
                kind="plugin",
                source="builtin",
                name="GitHub",
                publisher="Tests",
                description="A declarative plug-in for tests.",
                avatar_url="/marketplace/test.svg",
            )
        )
        await session.commit()
        declared = await create_guild_plugin(
            session,
            guild,
            user,
            definition={"plugin_kind": "service", "connections": []},
            listing_uid=DECLARED_UID,
        )
        plugins = answering(monkeypatch, backup=[202])

        assert await ask(guild.id, job.id, theirs.id) is None
        assert await ask(guild.id, job.id, declared.id) is None
        asked = await ask(guild.id, job.id, ours.id, initiative_id=7)

        assert asked is not None and asked.answer == "upload"
        ((host, hook, claims, body),) = plugins.calls
        assert (host, hook) == ("beyonders-studio", "backup")
        assert (claims["scope"], claims["hook"]) == ("lifecycle", "backup")
        assert claims["plugin_install_id"] == ours.id
        sent = body["backup"]
        assert sent["part_id"] == asked.part_id
        assert sent["scope"] == {"initiative_id": 7}
        assert sent["deadline"].endswith("Z")
        assert sent["upload"]["url"] == (
            f"{settings.APP_URL.rstrip('/')}/api/v1/c/{guild.id}"
            f"/plugin-parts/{asked.part_id}"
        )
        # One part, ours; its token is kept only as its hash.
        stored = await raw_parts(session, guild.id, job.id)
        assert list(stored) == [asked.part_id]
        assert stored[asked.part_id]["token_hash"] == sha256(sent["upload"]["token"])
        assert sent["upload"]["token"] not in json.dumps(stored)
        part = (await parts(session, guild.id, job.id))[asked.part_id]
        assert (part.state, part.install_id, part.initiative_id) == (
            PluginPartState.pending,
            ours.id,
            7,
        )

    async def test_a_suspended_plugin_is_sent_nothing_and_its_part_fails(
        self, session, monkeypatch
    ):
        _user, guild, install, job = await setup(session)
        await set_install_state(session, guild.id, install.id, suspended=True)
        plugins = answering(monkeypatch)

        asked = await ask(guild.id, job.id, install.id)

        assert asked is not None and asked.answer == "failed"
        assert plugins.calls == []
        assert (await parts(session, guild.id, job.id))[
            asked.part_id
        ].state is PluginPartState.failed

    async def test_asking_again_replaces_the_installs_part(self, session, monkeypatch):
        _user, guild, install, job = await setup(session)
        answering(monkeypatch, backup=[202])

        first = await ask(guild.id, job.id, install.id)
        second = await ask(guild.id, job.id, install.id)

        assert first is not None and second is not None
        assert list(await parts(session, guild.id, job.id)) == [second.part_id]


class TestBackupAnswers:
    @pytest.mark.parametrize(
        ("answer", "said", "state"),
        [
            (202, "upload", PluginPartState.pending),
            (204, "empty", PluginPartState.empty),
            (404, "not_taken", PluginPartState.not_taken),
            (500, "failed", PluginPartState.failed),
            (200, "failed", PluginPartState.failed),
            (httpx2.ReadTimeout("no answer"), "failed", PluginPartState.failed),
        ],
    )
    async def test_the_answer_is_the_parts_state(
        self, session, monkeypatch, answer, said, state
    ):
        _user, guild, install, job = await setup(session)
        answering(monkeypatch, backup=[answer])

        asked = await ask(guild.id, job.id, install.id)

        assert asked is not None and asked.answer == said
        stored = await raw_parts(session, guild.id, job.id)
        assert stored[asked.part_id]["state"] == state

    async def test_a_part_waiting_past_its_deadline_fails(self, session, monkeypatch):
        _user, guild, install, job = await setup(session)
        answering(monkeypatch, backup=[202])
        asked = await ask(guild.id, job.id, install.id)
        assert asked is not None
        await overdue(session, guild.id, job.id)

        async with cohorts.system_session(guild.id) as s:
            await set_rls_context(s, SystemGuild(guild.id))
            row = await s.get(DataJob, job.id)
            assert row is not None
            assert await plugin_parts.fail_overdue(s, row) == [asked.part_id]
            await s.commit()

        part = (await parts(session, guild.id, job.id))[asked.part_id]
        assert (part.state, part.detail) == (PluginPartState.failed, "deadline")

    async def test_only_an_uploaded_part_is_marked_too_large(
        self, session, monkeypatch
    ):
        """The backup marks a part it had no room left for; one still waiting
        is left to its deadline."""
        _user, guild, install, job = await setup(session)
        answering(monkeypatch, backup=[202])
        asked = await ask(guild.id, job.id, install.id)
        assert asked is not None

        async def mark() -> PluginPartState:
            async with cohorts.system_session(guild.id) as s:
                await set_rls_context(s, SystemGuild(guild.id))
                await plugin_parts.mark_too_large(s, asked.part_id)
                await s.commit()
            return (await parts(session, guild.id, job.id))[asked.part_id].state

        assert await mark() is PluginPartState.pending
        row = await job_now(session, guild.id, job.id)
        row.plugin_parts = {
            asked.part_id: {
                **row.plugin_parts[asked.part_id],
                "state": PluginPartState.included.value,
            }
        }
        session.add(row)
        await session.commit()
        assert await mark() is PluginPartState.too_large


class TestRestore:
    async def test_restore_waits_behind_installed_and_mints_its_token_as_it_goes(
        self, session, monkeypatch, tmp_path
    ):
        user, guild, install, _job = await setup(session)
        job = await create_import_job(
            session, guild, user, status=DataJobStatus.running
        )
        plugins = answering(monkeypatch, installed=[500, 204], restore=[202])
        await community_hooks.deliver_community_hook(
            guild_id=guild.id, public_id=OURS, hook="installed", install_id=install.id
        )
        part_id = await queue_restore(guild.id, job.id, install.id, tmp_path)
        assert (await raw_parts(session, guild.id, job.id))[part_id][
            "token_hash"
        ] is None

        await visit(guild.id)
        assert plugins.sent("installed") and not plugins.sent("restore")

        await come_due(session, guild.id)
        await visit(guild.id)
        hooks = [hook for _, hook, _, _ in plugins.calls if hook != "community_status"]
        assert hooks == ["installed", "installed", "restore"]
        (sent,) = plugins.sent("restore")
        restore = sent["restore"]
        base = (
            f"{settings.APP_URL.rstrip('/')}/api/v1/c/{guild.id}/plugin-parts/{part_id}"
        )
        assert restore["part_id"] == part_id
        assert (restore["format"], restore["schema_version"]) == ("hoard-dump", 3)
        assert restore["scope"] == {"initiative_id": None}
        assert restore["download"]["url"] == f"{base}/data"
        assert restore["id_map"] == {"url": f"{base}/id-map"}
        assert restore["report"] == {"url": f"{base}/report"}
        stored = (await raw_parts(session, guild.id, job.id))[part_id]
        assert stored["token_hash"] == sha256(restore["download"]["token"])
        assert stored["state"] == PluginPartState.pending
        # The queue's row keeps no token.
        await set_rls_context(session, Unattributed())
        row = (
            await session.exec(
                select(PluginCommunityHook).where(PluginCommunityHook.hook == "restore")
            )
        ).one()
        assert (row.outcome, row.body) == ("delivered", {"part_id": part_id})

    async def test_a_restore_the_plugin_does_not_take_settles_its_part(
        self, session, monkeypatch, tmp_path
    ):
        user, guild, install, _job = await setup(session)
        job = await create_import_job(
            session, guild, user, status=DataJobStatus.running
        )
        answering(monkeypatch, restore=[404])
        part_id = await queue_restore(guild.id, job.id, install.id, tmp_path)

        await visit(guild.id)

        stored = (await raw_parts(session, guild.id, job.id))[part_id]
        assert stored["state"] == PluginPartState.not_taken

    async def test_a_restore_past_its_deadline_is_not_sent(
        self, session, monkeypatch, tmp_path
    ):
        user, guild, install, _job = await setup(session)
        job = await create_import_job(
            session, guild, user, status=DataJobStatus.running
        )
        plugins = answering(monkeypatch)
        part_id = await queue_restore(guild.id, job.id, install.id, tmp_path)
        await overdue(session, guild.id, job.id)

        await visit(guild.id)

        assert plugins.sent("restore") == []
        assert (await raw_parts(session, guild.id, job.id))[part_id][
            "state"
        ] == PluginPartState.failed

    async def test_a_third_party_container_is_handed_nothing(
        self, session, monkeypatch, tmp_path
    ):
        user, guild, _install, _job = await setup(session)
        theirs = await container(session, guild, user, public_id=THEIRS, uid=THEIRS_UID)
        job = await create_import_job(
            session, guild, user, status=DataJobStatus.running
        )
        data = tmp_path / "part.bin"
        data.write_bytes(b"rows")

        async with cohorts.system_session(guild.id) as s:
            await set_rls_context(s, SystemGuild(guild.id))
            row = await s.get(DataJob, job.id)
            install = await s.get(GuildPlugin, theirs.id)
            assert row is not None and install is not None
            assert (
                await plugin_parts.queue_restore(
                    s,
                    guild_id=guild.id,
                    job=row,
                    install=install,
                    data=data,
                    format="vault",
                    schema_version=1,
                    id_map={},
                    initiative_id=None,
                )
                is None
            )
            await s.commit()

        assert await raw_parts(session, guild.id, job.id) == {}
        await set_rls_context(session, Unattributed())
        queued = (
            await session.exec(
                select(PluginCommunityHook).where(PluginCommunityHook.hook == "restore")
            )
        ).all()
        assert queued == []
