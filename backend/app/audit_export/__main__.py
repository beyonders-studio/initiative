"""``python -m app.audit_export``: the exporter, on port 8174."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import sys

import httpx2 as httpx
import uvicorn
from sqlalchemy.ext.asyncio import create_async_engine

from app.audit_export.config import (
    SettingMissing,
    environment_without_the_secret_key,
    read_settings,
)

PORT = 8174


async def _serve() -> None:
    from app.audit_export.database import Database
    from app.audit_export.exporter import Exporter
    from app.audit_export.record import Record
    from app.audit_export.server import build_app

    settings = read_settings(os.environ)
    engine = create_async_engine(
        settings.database_url, pool_size=2, hide_parameters=True, pool_pre_ping=True
    )
    token = settings.query_token
    async with (
        httpx.AsyncClient(
            base_url=settings.query_url,
            headers={"Authorization": f"Bearer {token}"} if token else {},
            timeout=120,
        ) as store_client,
        httpx.AsyncClient(base_url=settings.app_url, timeout=15) as app_client,
    ):
        record = Record(settings.directory)
        exporter = Exporter(
            settings,
            Database(engine, settings.email_key),
            record,
            store_client,
        )
        server = uvicorn.Server(
            uvicorn.Config(
                build_app(exporter, app_client),
                host="0.0.0.0",
                port=PORT,
                # A link's key is in its address.
                access_log=False,
                proxy_headers=os.environ.get("BEHIND_PROXY", "").lower() == "true",
                forwarded_allow_ips=os.environ.get(
                    "FORWARDED_ALLOW_IPS",
                    "127.0.0.0/8,::1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16",
                ),
            )
        )
        rounds = asyncio.create_task(exporter.run())
        try:
            await server.serve()
        finally:
            rounds.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await rounds
            record.close()
            await engine.dispose()


def main() -> None:
    without = environment_without_the_secret_key(os.environ)
    if without is not None:
        os.execve(sys.executable, [sys.executable, "-m", "app.audit_export"], without)
    # Standard output is the audit stream's alone.
    logging.basicConfig(stream=sys.stderr, level=logging.INFO)
    for name in ("httpx2", "httpcore2"):
        logging.getLogger(name).setLevel(logging.WARNING)
    try:
        asyncio.run(_serve())
    except SettingMissing as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    main()
