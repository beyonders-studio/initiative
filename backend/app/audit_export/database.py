"""The exporter's reads of the database, and the one thing it writes there."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.audit_export.record import Seat

_SEATS = """
SELECT m.guild_id, m.user_id, e.email_encrypted, coalesce(u.locale, 'en') AS locale
  FROM public.guild_memberships m
  JOIN public.users u ON u.id = m.user_id AND u.status::text = 'active'
  JOIN public.user_emails e
    ON e.user_id = u.id AND e.is_primary AND e.verified_at IS NOT NULL
 WHERE m.role::text = 'superadmin'
"""

# One that ends at the present waits until the store holds its last lines.
_CLAIM = """
UPDATE public.audit_exports SET status = 'running'
 WHERE id = (SELECT id FROM public.audit_exports
              WHERE status = 'pending' AND ends_at <= :arrived
              ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED)
RETURNING id, guild_id, requested_by_id, starts_at, ends_at, format
"""

_INCLUDED = """
SELECT EXISTS (SELECT 1 FROM public.community_rules
                WHERE guild_id = :guild_id AND key = 'audit_export'
                  AND set_by = 'deployment' AND user_id IS NULL AND enabled)
"""


@dataclass(frozen=True)
class Request:
    id: UUID
    guild_id: int
    user_id: int
    starts_at: datetime
    ends_at: datetime
    format: str


@dataclass(frozen=True)
class People:
    """Who a community's lines may name."""

    community: str
    handles: dict[int, str]
    staff: frozenset[int]


class Database:
    def __init__(self, engine: AsyncEngine, email_key: str) -> None:
        self._engine = engine
        self._fernet = Fernet(email_key.encode())

    def open_address(self, sealed: str) -> str | None:
        """An address as stored, or None under a key this process lacks."""
        try:
            return self._fernet.decrypt(sealed.encode()).decode()
        except InvalidToken:
            return None

    async def seats(self) -> list[Seat]:
        """Every community's superadmins who have a proven address."""
        async with self._engine.connect() as conn:
            rows = (await conn.execute(text(_SEATS))).all()
        opened = [(row, self.open_address(row.email_encrypted)) for row in rows]
        if rows and not any(address for _, address in opened):
            raise RuntimeError(
                "no stored address could be read: AUDIT_EXPORT_EMAIL_KEY is not "
                "this server's"
            )
        return [
            Seat(row.guild_id, row.user_id, address, row.email_encrypted, row.locale)
            for row, address in opened
            if address
        ]

    async def claim(self, *, arrived: datetime) -> Request | None:
        """The oldest request whose last entry was written by ``arrived``."""
        async with self._engine.begin() as conn:
            row = (await conn.execute(text(_CLAIM).bindparams(arrived=arrived))).first()
        return Request(*row) if row else None

    async def release_interrupted(self) -> None:
        """Start again what a restart cut short."""
        async with self._engine.begin() as conn:
            await conn.execute(
                text(
                    "UPDATE public.audit_exports SET status = 'pending'"
                    " WHERE status = 'running'"
                )
            )

    async def included(self, guild_id: int) -> bool:
        async with self._engine.connect() as conn:
            return bool(
                await conn.scalar(text(_INCLUDED).bindparams(guild_id=guild_id))
            )

    async def people(self, guild_id: int) -> People:
        async with self._engine.connect() as conn:
            name = await conn.scalar(
                text("SELECT name FROM public.guilds WHERE id = :g").bindparams(
                    g=guild_id
                )
            )
            members = await conn.execute(
                text(
                    "SELECT u.id, u.username, u.discriminator"
                    " FROM public.guild_memberships m"
                    " JOIN public.users u ON u.id = m.user_id WHERE m.guild_id = :g"
                ).bindparams(g=guild_id)
            )
            staff = await conn.execute(
                text("SELECT id FROM public.users WHERE role::text <> 'member'")
            )
            return People(
                community=name or "",
                handles={
                    row.id: f"{row.username}#{row.discriminator:04d}" for row in members
                },
                staff=frozenset(staff.scalars()),
            )

    async def finish(
        self,
        export_id: UUID | str,
        status: str,
        *,
        now: datetime,
        expires_at: datetime | None = None,
    ) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(
                text(
                    "UPDATE public.audit_exports SET status = :status,"
                    " finished_at = coalesce(finished_at, :now),"
                    " expires_at = coalesce(:expires_at, expires_at)"
                    " WHERE id = CAST(:id AS uuid)"
                ).bindparams(
                    status=status, now=now, expires_at=expires_at, id=str(export_id)
                )
            )
