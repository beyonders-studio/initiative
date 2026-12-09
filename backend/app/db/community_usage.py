"""What a community uses, kept where a pool can add it up.

A pool's use is the sum of its communities' (``app.services.platform.pools``),
so each community's own is kept on its ``public.guild_administration`` row:

- ``storage_bytes``, what it stores, counted as
  ``app.services.tenant.attachments.get_guild_storage_usage`` counts it: every
  upload but the app's thumbnails, and every file still arriving to be kept;
- ``credits_period`` and ``credits_used``, what it has drawn from its monthly
  allowance this period, as its ``credits`` row says.

The trigger below, on each community's own tables, is the only writer of
those columns. It calls ``public.fn_community_usage``, a definer function
owned by ``app_usage_writer`` (20261209_0657), which takes the community from
the schema the trigger fired in.
"""

from __future__ import annotations

_SECTION = """\
-- ===========================================================================
-- Community usage (app.db.community_usage): what the community stores and
-- what it drew from its allowance, on its public.guild_administration row.
-- ==========================================================================="""

#: The tables the trigger is on, each with the changes that move a count.
#: The credits row changes only as a spend moves it, so it takes no column
#: list, which would hold its columns to their types.
USAGE_TRIGGERS = {
    "uploads": "INSERT OR UPDATE OF filename, size_bytes OR DELETE",
    "pending_uploads": "INSERT OR UPDATE OF purpose, length OR DELETE",
    "credits": "INSERT OR UPDATE",
}


def render_usage_ddl() -> str:
    """The usage triggers, for one guild schema."""
    triggers = (
        f"CREATE OR REPLACE TRIGGER tr_community_usage AFTER {events} ON {table} "
        "FOR EACH ROW EXECUTE FUNCTION public.fn_community_usage();"
        for table, events in USAGE_TRIGGERS.items()
    )
    return "\n".join([_SECTION, *triggers])
