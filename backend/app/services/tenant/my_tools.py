"""How a cross-guild "my tools" list orders its rows.

Which rows a My Tools list holds is each tool's own list, asked inside each
community (``me_tools``). What is left here is the one thing a merge across
communities needs of its own: a sort key every community orders by alike, so
their pages merge (:func:`cross_guild.page_across_guilds`). Ids are unique per
schema, so no single statement spans guilds.
"""

from collections.abc import Callable
from typing import Any

from sqlalchemy import ColumnElement, func

from app.db.query import parse_sort
from app.schemas.query import SortDir

#: What a cross-guild list orders by.
_SORTED = frozenset({"name", "updated_at", "created_at"})


def name_key(model: Any) -> ColumnElement[Any]:
    """A row's name as it sorts: lower-cased and compared bytewise, so every
    guild orders names alike and their merge agrees with each guild's order."""
    return func.lower(model.name).collate("C")


def sort_key(
    model: Any,
    sort: str | None,
    *,
    default: Callable[[Any], ColumnElement[Any]],
    default_desc: bool = True,
) -> tuple[ColumnElement[Any], bool]:
    """The expression a cross-guild list orders by, and whether descending.

    ``sort`` is one of :data:`_SORTED`; without one, the tool's own default
    order, which each caller states. One, because the guilds' pages merge by a
    single key. Not the initiative: the key is one the tool's own row carries,
    and an initiative's name is not. The row id is the descending tiebreak
    either way (:func:`cross_guild.page_across_guilds`).
    """
    for field in parse_sort(sort, _SORTED, max_fields=1):
        key = name_key(model) if field.field == "name" else getattr(model, field.field)
        return key, field.dir is SortDir.desc
    return default(model), default_desc
