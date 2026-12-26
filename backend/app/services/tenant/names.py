"""The names a row is known by: slugs, and names that must not repeat.

A slug is an address, so its rule is stated once here and every place that
derives one (a wiki page, a view, an import) spells it the same way.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Sequence
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import String, func, or_
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.db import cohorts
from app.db.query import ids_in
from app.db.request_context import SystemGuild
from app.db.session import actor_context, routed_guild_id, set_rls_context

#: Slugs are addresses, so they are bounded by what stays readable in a URL
#: rather than by the column, which is wider.
MAX_SLUG_LENGTH = 120

#: The slug alphabet. Stated as the set of characters that survive rather than
#: as a pattern of ones that do not, so what a slug may contain is readable
#: here instead of inferred from a negation.
_SLUG_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789")


def slugify(text: str, *, fallback: str, max_length: int = MAX_SLUG_LENGTH) -> str:
    """Kebab-case ``text`` down to the slug alphabet.

    Anything outside the alphabet becomes a separator, runs of separators
    collapse, and the result is trimmed to length. Text made entirely of
    characters that do not survive — a page called "???" — yields ``fallback``
    rather than an empty address.
    """
    out: list[str] = []
    for char in text.strip().lower():
        if char in _SLUG_CHARS:
            out.append(char)
        elif out and out[-1] != "-":
            out.append("-")
    slug = "".join(out).strip("-")[:max_length].strip("-")
    return slug or fallback


def unique_slug(
    base: str, taken: Collection[str], *, max_length: int = MAX_SLUG_LENGTH
) -> str:
    """The first of ``base``, ``base-2``, ``base-3``, … not in ``taken``.

    ``base`` is shortened to make room for the suffix, so a suffixed slug stays
    within ``max_length``.
    """
    candidate, suffix = base, 2
    while candidate in taken:
        candidate = f"{base[: max_length - len(str(suffix)) - 1].strip('-')}-{suffix}"
        suffix += 1
    return candidate


def copy_name(name: str, max_length: int | None = None) -> str:
    """What a copy beside its source is called, shortened where it has to fit
    in ``max_length``."""
    suffix = " (Copy)"
    if max_length is not None:
        name = name[: max_length - len(suffix)].rstrip()
    return f"{name}{suffix}".lstrip()


async def numbered_names(
    session: AsyncSession, column: Any, names: Sequence[str], *where: Any
) -> list[str]:
    """What rows called ``names`` are called once moved beside the rows
    matching ``where``: each its own name, or with `` (1)``, `` (2)``, … after
    it where one there or before it has that already, whatever its case."""
    lowered = [name.lower() for name in names]
    taken = set(
        (
            await session.exec(
                select(func.lower(column)).where(
                    ids_in(func.lower(column, type_=String), lowered), *where
                )
            )
        ).all()
    )
    limit = column.type.length
    # A long name is cut short to make room for its number.
    longest = limit - len(" (999999)") if limit else None
    clashing = {n for n, times in Counter(lowered).items() if n in taken or times > 1}
    if clashing:
        numbered = or_(
            *(
                func.lower(column).startswith(
                    n[:longest] if longest and len(n) > longest else f"{n} (",
                    autoescape=True,
                )
                for n in clashing
            )
        )
        taken |= set(
            (
                await session.exec(select(func.lower(column)).where(numbered, *where))
            ).all()
        )
    out: list[str] = []
    for name in names:
        candidate, number = name, 1
        while candidate.lower() in taken:
            suffix = f" ({number})"
            candidate = f"{name[: limit - len(suffix)] if limit else name}{suffix}"
            number += 1
        taken.add(candidate.lower())
        out.append(candidate)
    return out


async def ensure_name_free(
    session: AsyncSession,
    column: Any,
    name: str,
    *where: Any,
    detail: str,
    community_wide: bool = False,
) -> None:
    """Refuse with 409 ``detail`` when a row matching ``where`` already holds
    ``name`` in ``column``, compared case-insensitively and trimmed.
    ``community_wide`` asks :func:`on_community_read` as well, for a name
    unique past rows the request can't see."""
    statement = (
        select(column)
        .where(func.lower(column) == name.strip().lower(), *where)
        .limit(1)
    )
    if (await session.exec(statement)).first() is not None or (
        community_wide and await on_community_read(session, statement)
    ):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)


async def on_community_read(session: AsyncSession, statement: Any) -> list[Any]:
    """``statement``'s rows on the community's own read, which sees every row
    in it: a name unique across the community is taken by a row the request
    can't see as well, such as a private initiative it is not in. Read-only,
    and blind to what the request has written and not committed. Nothing for
    the system's own reads, which see every row already."""
    if actor_context(session) is None:
        return []
    guild_id = routed_guild_id(session)
    async with cohorts.system_session(guild_id) as system:
        await set_rls_context(system, SystemGuild(guild_id, read_only=True))
        return list((await system.exec(statement)).all())
