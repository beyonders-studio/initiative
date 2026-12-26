"""Carrying the community's rows a layout names across an export.

A layout names the community's tags, people and plug-in installs by their
ids, which mean nothing where it is imported. Rather than drop them
(``tool_layouts.Remap`` with ``community`` False), an export names each by
its place in lists it writes beside the layouts — a tag by its name, a person
by their handle, an install by its plug-in's listing — the way it names a
property by its place among the definitions it carries. An import reads the
places back as the rows those names are where it lands, and a name with no
counterpart there leaves what named it out, as a property that did not come
does. A form part is not named here: it crosses with the id it had, as a
reference does, which the import's references pass places.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from sqlalchemy import String, func
from sqlmodel import col, or_, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.user_display import handle_of
from app.db.query import ids_in
from app.services.tenant.tool_layouts import Remap, remapped_definition


@dataclass(frozen=True)
class CommunityNames:
    """The community's rows some layouts name, each at its place (counting
    from 1): tags by name, people by handle, plug-in installs by listing."""

    tags: list[str] = field(default_factory=list)
    people: list[str] = field(default_factory=list)
    plugins: list[str] = field(default_factory=list)

    def as_fields(self) -> dict[str, list[str]]:
        """As an envelope carries them, under ``layout_<kind>``."""
        return {
            "layout_tags": self.tags,
            "layout_people": self.people,
            "layout_plugins": self.plugins,
        }

    @classmethod
    def of(cls, carrier: Any) -> CommunityNames:
        """What an envelope or a record carries under ``layout_<kind>``:
        a model's attributes, or a dict's keys."""

        def read(key: str) -> list[str]:
            value = (
                carrier.get(key)
                if isinstance(carrier, Mapping)
                else getattr(carrier, key, None)
            )
            return [str(v) for v in value] if isinstance(value, list) else []

        return cls(read("layout_tags"), read("layout_people"), read("layout_plugins"))


async def carry_community(
    session: AsyncSession, definitions: Iterable[dict[str, Any]], remap: Remap
) -> tuple[list[dict[str, Any]], CommunityNames]:
    """``definitions`` as ``remap`` has them, with the tags, people and
    installs they name at their places in the names returned. One that no
    longer exists here is left out of them."""
    from app.models.platform.user_profile_view import MemberProfile
    from app.models.tenant.guild_plugin import GuildPlugin
    from app.models.tenant.tag import Tag

    definitions = list(definitions)
    seen: dict[str, set[int]] = {"tags": set(), "users": set(), "installs": set()}

    def noting(kind: str):
        def note(row_id: int) -> int:
            seen[kind].add(row_id)
            return row_id

        return note

    for definition in definitions:
        remapped_definition(
            definition,
            replace(
                remap,
                tags=noting("tags"),
                users=noting("users"),
                installs=noting("installs"),
            ),
        )
    tags = (
        dict(
            (
                await session.exec(
                    select(Tag.id, Tag.name).where(ids_in(col(Tag.id), seen["tags"]))
                )
            ).all()
        )
        if seen["tags"]
        else {}
    )
    people = (
        {
            profile.id: handle_of(profile)
            for profile in await session.exec(
                select(MemberProfile).where(
                    ids_in(col(MemberProfile.id), seen["users"])
                )
            )
        }
        if seen["users"]
        else {}
    )
    plugins = (
        dict(
            (
                await session.exec(
                    select(GuildPlugin.id, GuildPlugin.listing_uid).where(
                        ids_in(col(GuildPlugin.id), seen["installs"]),
                        col(GuildPlugin.listing_uid).is_not(None),
                    )
                )
            ).all()
        )
        if seen["installs"]
        else {}
    )
    places = {
        "tags": {row_id: n for n, row_id in enumerate(sorted(tags), start=1)},
        "users": {row_id: n for n, row_id in enumerate(sorted(people), start=1)},
        "installs": {row_id: n for n, row_id in enumerate(sorted(plugins), start=1)},
    }
    carried = replace(
        remap,
        tags=places["tags"].get,
        users=places["users"].get,
        installs=places["installs"].get,
        forms=_as_written,
    )
    return (
        [remapped_definition(definition, carried) for definition in definitions],
        CommunityNames(
            tags=[tags[row_id] for row_id in places["tags"]],
            people=[people[row_id] for row_id in places["users"]],
            plugins=[str(plugins[row_id]) for row_id in places["installs"]],
        ),
    )


async def placed_community(
    session: AsyncSession,
    names: CommunityNames,
    *,
    initiative_id: int,
    people: Any = None,
    member_handles: Mapping[str, int] | None = None,
) -> dict[str, Any]:
    """The ``tags``, ``users``, ``installs`` and ``forms`` maps of a
    :class:`~app.services.tenant.tool_layouts.Remap` that reads ``names``'
    places back as the rows they name here, in ``initiative_id``: a tag of the
    same name, the initiative's before the community's, the account the
    people step mapped a handle to or the member it names
    (``member_handles``), and the install of the same listing; and each form
    as written, for the references pass to place."""
    from app.models.tenant.guild_plugin import GuildPlugin
    from app.models.tenant.tag import Tag
    from app.services.import_engine.common import handle_key

    tag_ids: dict[str, int] = {}
    if names.tags:
        wanted = {name.strip().lower() for name in names.tags}
        # The community's first, so the initiative's of the same name wins.
        tag_ids = {
            name.strip().lower(): tag_id
            for tag_id, name in (
                await session.exec(
                    select(Tag.id, Tag.name)
                    .where(
                        ids_in(func.lower(Tag.name, type_=String), wanted),
                        or_(
                            col(Tag.initiative_id).is_(None),
                            Tag.initiative_id == initiative_id,
                        ),
                    )
                    .order_by(col(Tag.initiative_id).nulls_first())
                )
            ).all()
        }
    installs: dict[str, int] = {}
    if names.plugins:
        installs = {
            str(listing): install_id
            for install_id, listing in (
                await session.exec(
                    select(GuildPlugin.id, GuildPlugin.listing_uid).where(
                        ids_in(col(GuildPlugin.listing_uid), names.plugins)
                    )
                )
            ).all()
        }
    roster = member_handles or {}

    def person(handle: str) -> int | None:
        mapped = people.user_id(handle) if people is not None else None
        return mapped if mapped is not None else roster.get(handle_key(handle))

    by_place = {
        "tags": {
            place: tag_ids.get(name.strip().lower())
            for place, name in enumerate(names.tags, start=1)
        },
        "users": {
            place: person(handle) for place, handle in enumerate(names.people, start=1)
        },
        "installs": {
            place: installs.get(listing)
            for place, listing in enumerate(names.plugins, start=1)
        },
    }
    return {
        **{kind: places.get for kind, places in by_place.items()},
        "forms": _as_written,
    }


def _as_written(form_id: int) -> int:
    """A form part's form, by the id it had where its layout was exported."""
    return form_id
