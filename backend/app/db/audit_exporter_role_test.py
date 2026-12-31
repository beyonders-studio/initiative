"""What the audit log's exporter reaches in the database, and no more."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.models.platform.audit_export import AuditExport
from app.models.platform.guild import CommunityRole

pytestmark = pytest.mark.always

READS = {
    "audit_exports": set(AuditExport.__table__.columns.keys()),
    "guild_memberships": {"guild_id", "user_id", "role"},
    "community_rules": {"guild_id", "key", "user_id", "set_by", "enabled"},
    "guilds": {"id", "name"},
    "users": {"id", "username", "discriminator", "role", "status", "locale"},
    "user_emails": {"id", "user_id", "email_encrypted", "verified_at", "is_primary"},
}


async def test_the_exporter_holds_these_columns_alone(engine):
    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT c.relname, a.attname, v.verb FROM pg_class c"
                    " JOIN pg_namespace n ON n.oid = c.relnamespace"
                    " JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0"
                    " AND NOT a.attisdropped"
                    " CROSS JOIN (VALUES ('SELECT'), ('INSERT'), ('UPDATE')) v(verb)"
                    " WHERE n.nspname = 'public' AND c.relkind IN ('r', 'v', 'p')"
                    " AND has_column_privilege("
                    "'app_audit_exporter', c.oid, a.attnum, v.verb)"
                )
            )
        ).all()
    held: dict[tuple[str, str], set[str]] = {}
    for table, column, verb in rows:
        held.setdefault((verb, table), set()).add(column)
    assert held == {
        **{("SELECT", table): columns for table, columns in READS.items()},
        ("UPDATE", "audit_exports"): {"status", "finished_at", "expires_at"},
    }


async def test_it_reads_a_superadmins_address_and_nobody_elses(session, acting_user):
    seat = await acting_user(guild_role=CommunityRole.superadmin)
    member = await acting_user(guild_role=CommunityRole.member, guild=seat.guild)
    seat_id, member_id = seat.user.id, member.user.id
    await session.exec(text("SET LOCAL ROLE app_audit_exporter"))
    seen = set(
        (await session.exec(text("SELECT user_id FROM public.user_emails"))).scalars()
    )
    assert seat_id in seen
    assert member_id not in seen


async def test_it_cannot_ask_for_an_export(session, acting_user):
    seat = await acting_user(guild_role=CommunityRole.superadmin)
    guild_id, user_id = seat.guild.id, seat.user.id
    await session.exec(text("SET LOCAL ROLE app_audit_exporter"))
    with pytest.raises(DBAPIError, match="permission denied"):
        await session.exec(
            text(
                "INSERT INTO public.audit_exports"
                " (id, guild_id, requested_by_id, starts_at, ends_at, format, created_at)"
                " VALUES (gen_random_uuid(), :g, :u, now() - interval '1 day', now(),"
                " 'csv', now())"
            ).bindparams(g=guild_id, u=user_id)
        )
