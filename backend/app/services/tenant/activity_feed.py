"""What changed lately in a community that this reader would want to know.

One entry per item: the items people changed in the last week, read from the
change log on the reader's own session, so its read policy (the initiative and
the sharing of the tool a change names) decides which changes are seen at all.
Each change counts for the item ``content_item_of`` names, the same item the
engagement levels count it for, and an item is shown only where its search
entry is readable too, which is also where its title comes from.

Entries are ranked by how recent an item's latest change is, its engagement
level, and how involved the reader is with it: made it or named on it, changed
it, subscribed to it or its tool, opened it, bookmarked its tool.

    2^(−age / half-life) × boosted(1, level) × relevance

A page of the feed ranks them within each of the reader's days, the newest day
first, under a shorter half-life. A catch-up, which holds only so many items,
ranks the whole of what it covers.

People's changes and plug-ins' make entries, never the reader's own: what the
reader did says the item is theirs, and nothing more. A plug-in keeping values
of its own on an item (a pull request's state) reports on it. Some changes are not activity at all (a reaction, a read, a vote): they
count toward the level and make no entry.

The newest :data:`CANDIDATE_CHANGES` changes people made are the candidates,
read through the change log's index on time, so a busy community's request reads
a bounded slice of the week. Plug-ins' are read beside them under a limit of
their own, so a sync writing thousands of rows leaves people's where they were. Older changes have faded by then anyway. The scan is held
to the tools the reader can open, read first from the search index under their
own policies, so a change in a tool they cannot open is passed over by a
comparison of ids rather than a sharing check: a reader who can open little of
a busy community does not pay for the rest of it.

Whether the reader made an item or is assigned to it is asked of each kind's
own table (``personal_items.naming``, the rule subscriptions are worked out by),
once per kind among the candidates, and the candidates are scored here: asked
inside the statement, every kind's table and its policies would be planned on
every request whichever kinds were there. Unsubscribing from an item takes back
what made it theirs.

The same statement, over a batch of transactions rather than a window, is what
subscribers are told from (``subscription_notices``), read as each of them.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo
from enum import Enum
from typing import Any

from sqlalchemy import (
    BigInteger,
    DateTime,
    Integer,
    Text,
    bindparam,
    func,
    literal,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.tools import Tool
from app.db.authorization import standing_arg
from app.db.event_capture import ORDER_COLUMNS
from app.db.frozen import LIFECYCLE_COLUMNS
from app.db.initiative_rls import CONTENT_KIND_TABLES
from app.db.query import ids_in
from app.db.session import routed_tools
from app.models.platform.user_profile_view import MemberProfile
from app.models.tenant.search_entry import SearchEntry
from app.services.tenant.change_log import RETENTION
from app.services.tenant.collaborative_resources import (
    YJS_STATE_COLUMN,
    YJS_UPDATED_COLUMN,
    registered_types,
    resource_for,
)
from app.services.tenant.engagement_levels import boosted
from app.services.tenant.personal_items import naming

#: How far back the feed reads: the change log's own retention.
WINDOW = RETENTION
#: How fast an entry fades: one this old is ordered as if half as recent.
HALF_LIFE = timedelta(days=1)
#: The same among one day's entries, where hours have to tell.
DAY_HALF_LIFE = timedelta(hours=6)
#: The newest changes a request reads. Everything else in the window has faded.
CANDIDATE_CHANGES = 2000
#: The newest of plug-ins' changes a request reads, beside people's.
PLUGIN_CANDIDATE_CHANGES = 500
#: Entries one page holds.
PAGE_SIZE = 10
#: The people and plug-ins an entry names; the rest are a count.
ACTORS_SHOWN = 3

#: What the reader's own involvement adds to an item's relevance.
#: Made it, or named on it (assigned, attending).
INVOLVED_WEIGHT = 2.0
CHANGED_WEIGHT = 1.0
#: Subscribed to it, or the tool it is in: the reader asked to hear of it.
SUBSCRIBED_WEIGHT = 2.0
OPENED_WEIGHT = 0.5
#: Bookmarked the tool it is in.
BOOKMARKED_WEIGHT = 0.5


class FeedView(str, Enum):
    """What an entry has to be, to be in a view."""

    #: Everything.
    all = "all"
    #: What the reader is assigned to, made, or changed this week.
    yours = "yours"
    #: What somebody commented on.
    comments = "comments"


class Verb(str, Enum):
    """What happened to an item, as an entry says it."""

    created = "created"
    completed = "completed"
    commented = "commented"
    edited = "edited"
    moved = "moved"
    scheduled = "scheduled"
    published = "published"
    #: A plug-in changed what it keeps on the item.
    reported = "reported"


#: Which of the changes made at one moment (in one transaction) an entry is
#: told by: an item made with people already on it was made.
_TELLING = (
    Verb.created,
    Verb.completed,
    Verb.published,
    Verb.moved,
    Verb.scheduled,
    Verb.edited,
    Verb.reported,
    Verb.commented,
)

PLUGIN_VALUES = "plugin_values"

#: Facets whose changes are not activity: they move an item's level and make no
#: entry. A reaction ranks an item rather than being news about it; a read and
#: an answer or a vote are a person's own business; sharing, layouts, a
#: project's statuses are configuration. A plug-in's values make one only in a
#: feed, where they are the plug-in's to report; no subscriber is told of them.
QUIET_FACETS: tuple[str, ...] = (
    "reactions",
    "reads",
    "poll",
    "answers",
    "sharing",
    "layouts",
    "statuses",
    PLUGIN_VALUES,
)

#: The columns that say a task or an event was rescheduled.
_SCHEDULE_COLUMNS = ("start_date", "due_date", "start_at")

#: What an edit changed that an entry does not name: what a quiet change
#: moves, where a row sits in a list, and the archive's and the trash's, which
#: say no more than "edited".
_UNNAMED = (*QUIET_FACETS, *ORDER_COLUMNS, *LIFECYCLE_COLUMNS)

#: What an entry names an item's text as, whichever column keeps it.
BODY = "body"


def _body_columns() -> frozenset[str]:
    """The columns a collaborative body is kept in."""
    return frozenset(
        {
            YJS_STATE_COLUMN,
            YJS_UPDATED_COLUMN,
            *(resource_for(kind).content_column for kind in registered_types()),
        }
    )


def _verb() -> str:
    """One change as a verb, or NULL for a change that makes no entry."""
    return f"""
        CASE
            WHEN o.resource_type = 'comments' THEN
                CASE WHEN o.action = 'created' THEN '{Verb.commented.value}' END
            -- The item itself arriving: a facet is always reported as updated.
            WHEN o.action = 'created' AND o.resource_type = ANY (:item_tables)
                THEN '{Verb.created.value}'
            WHEN o.action <> 'updated' THEN NULL
            WHEN '{PLUGIN_VALUES}' = ANY (o.changed) THEN '{Verb.reported.value}'
            -- The log says only that completed_at changed. The latest such
            -- change completed the task if it is done now; any earlier one
            -- could have gone either way, and moved its status regardless.
            WHEN o.resource_type = 'tasks' AND 'completed_at' = ANY (o.changed) THEN
                CASE WHEN EXISTS (SELECT 1 FROM tasks t WHERE t.id = o.resource_id
                                  AND t.completed_at IS NOT NULL)
                      AND o.occurred_at = max(o.occurred_at)
                          FILTER (WHERE 'completed_at' = ANY (o.changed))
                          OVER (PARTITION BY o.resource_type, o.resource_id)
                     THEN '{Verb.completed.value}' ELSE '{Verb.moved.value}' END
            WHEN o.resource_type = 'tasks' AND 'task_status_id' = ANY (o.changed)
                THEN '{Verb.moved.value}'
            WHEN o.resource_type = 'posts' AND 'published_at' = ANY (o.changed)
                THEN '{Verb.published.value}'
            WHEN o.resource_type IN ('tasks', 'calendar_events')
                 AND o.changed && :schedule_columns
                THEN '{Verb.scheduled.value}'
            ELSE '{Verb.edited.value}'
        END"""


def _statement(tools: list[str] | None) -> Any:
    """The candidates as one statement: each item changed among the
    changes in ``tools`` the reader can open (``:ids_<tool>`` each), with what
    the log, the index and the levels say about it. With ``tools`` ``None``,
    the changes of the transactions ``:txns`` instead, however long ago, for
    telling subscribers what one batch of the log did. Those leave comments
    out, which are told where they are made."""
    if tools is None:
        scopes = [
            (
                (
                    "o.txn_id = ANY (:txns) AND o.resource_type <> 'comments' AND"
                    " (o.actor_user_id IS NOT NULL OR o.actor_install_id IS NOT NULL)"
                ),
                "",
                "quiet",
            )
        ]
    else:
        readable = " OR ".join(
            f"(o.dac_tool = '{tool}' AND o.dac_id = ANY (:ids_{tool}))"
            for tool in tools
        )
        scopes = [
            (
                f"o.occurred_at > :since AND ({readable}) AND {made_by}",
                f"ORDER BY o.occurred_at DESC LIMIT :{limit}",
                quiet,
            )
            for made_by, limit, quiet in (
                (
                    "o.actor_user_id IS NOT NULL AND o.actor_install_id IS NULL",
                    "candidates",
                    "quiet",
                ),
                (
                    "o.actor_install_id IS NOT NULL",
                    "plugin_candidates",
                    "plugin_quiet",
                ),
            )
        ]
    changes = " UNION ALL ".join(
        f"""
        (SELECT o.resource_type, o.resource_id, o.parents, o.action,
                o.changed::text[] AS changed,
                o.actor_user_id, o.actor_install_id, o.occurred_at
         FROM event_outbox o
         WHERE {scope}
           AND NOT (o.action = 'updated' AND o.changed::text[] <@ :{quiet})
         {window})"""
        for scope, window, quiet in scopes
    )
    sql = f"""
    WITH changes AS ({changes}
    ),
    attributed AS (
        SELECT item.kind, item.id, o.actor_user_id AS actor,
               o.actor_install_id AS install, o.occurred_at, o.changed,
               {_verb()} AS verb
        FROM changes o
        CROSS JOIN LATERAL content_item_of(o.resource_type, o.resource_id, o.parents)
            AS item
    ),
    -- Other people's changes are news; the reader's own only say the item is
    -- theirs. Whoever's newest change to an item stands for them in it, a
    -- plug-in's as the plug-in's whoever it acted for.
    marked AS (
        SELECT *, row_number() OVER (PARTITION BY kind, id, news, person, install
                                     ORDER BY occurred_at DESC) AS nth,
               occurred_at = max(occurred_at) OVER (PARTITION BY kind, id, news)
                   AS newest
        FROM (SELECT *, actor IS DISTINCT FROM :reader AND verb IS NOT NULL AS news,
                     CASE WHEN install IS NULL THEN actor END AS person
              FROM attributed) a
    ),
    -- Every item's changes in one grouped pass, so the work grows with the
    -- changes rather than with the changes times the items.
    items AS (
        SELECT kind, id, max(occurred_at) FILTER (WHERE news) AS latest,
               (array_agg(person ORDER BY occurred_at DESC, person)
                   FILTER (WHERE news AND nth = 1 AND install IS NULL)
               )[1:{ACTORS_SHOWN}] AS actors,
               (array_agg(install ORDER BY occurred_at DESC, install)
                   FILTER (WHERE news AND nth = 1 AND install IS NOT NULL)
               )[1:{ACTORS_SHOWN}] AS installs,
               count(*) FILTER (WHERE news AND nth = 1) AS actor_count,
               array_agg(DISTINCT verb ORDER BY verb) FILTER (WHERE news) AS verbs,
               array_agg(verb || ':' || coalesce(actor::text, '')
                         || ':' || coalesce(install::text, '')
                         ORDER BY occurred_at DESC) FILTER (WHERE news) AS done,
               (array_agg(verb ORDER BY array_position(:telling, verb))
                   FILTER (WHERE news AND newest))[1] AS latest_verb,
               (array_agg(install ORDER BY array_position(:telling, verb))
                   FILTER (WHERE news AND newest))[1] AS latest_install,
               -- As JSON, since arrays of different lengths do not stack.
               jsonb_agg(changed) FILTER (WHERE news AND newest) AS newest_changes,
               jsonb_agg(changed)
                   FILTER (WHERE news AND verb = '{Verb.edited.value}') AS edits,
               bool_or(actor = :reader) IS TRUE AS changed
        FROM marked
        GROUP BY kind, id
        HAVING bool_or(news)
    )
    SELECT i.kind AS entity_type, i.id AS entity_id, i.latest,
           i.actors, i.installs, i.actor_count, i.verbs, i.latest_verb,
           i.latest_install,
           (SELECT array_agg(DISTINCT f ORDER BY f)
              FROM jsonb_array_elements(i.newest_changes) AS e (change),
                   jsonb_array_elements_text(e.change) AS f) AS latest_changed,
           (SELECT array_agg(DISTINCT f ORDER BY f)
              FROM jsonb_array_elements(i.edits) AS e (edit),
                   jsonb_array_elements_text(e.edit) AS f
             WHERE f <> ALL (:unnamed)) AS fields,
           i.done, i.changed,
           coalesce(mine.viewed_at > :since, false) AS opened,
           mine_tool.bookmarked_at IS NOT NULL AS bookmarked,
           (mine.subscribed_at IS NOT NULL OR mine_tool.subscribed_at IS NOT NULL)
               AS subscribed,
           mine.unsubscribed_at IS NOT NULL AS unsubscribed,
           coalesce(l.level, 0) AS level,
           se.title, se.initiative_id, se.dac_tool AS tool, se.dac_id AS tool_id,
           container.title AS tool_title, ini.name AS initiative_name
    FROM items i
    JOIN search_entries se
      ON se.entity_type = i.kind AND se.entity_id = i.id AND se.chunk_ix = 0
     AND NOT se.archived AND NOT se.template
    -- Through the entry's key rather than the item's, which is the same: the
    -- planner then looks each item's row up instead of reading every row.
    LEFT JOIN engagement_levels l
      ON l.entity_type = se.entity_type AND l.entity_id = se.entity_id
    LEFT JOIN personal_items mine
      ON mine.user_id = :reader AND mine.entity_type = se.entity_type
     AND mine.entity_id = se.entity_id
    LEFT JOIN personal_items mine_tool
      ON mine_tool.user_id = :reader AND mine_tool.entity_type = se.dac_tool
     AND mine_tool.entity_id = se.dac_id
    LEFT JOIN search_entries container
      ON container.entity_type = se.dac_tool AND container.entity_id = se.dac_id
     AND container.chunk_ix = 0
     AND NOT (container.entity_type = i.kind AND container.entity_id = i.id)
    LEFT JOIN initiatives ini ON ini.id = se.initiative_id
    """
    shared = (
        bindparam("reader", type_=Integer),
        bindparam("since", type_=DateTime(timezone=True)),
        bindparam("quiet", type_=ARRAY(Text)),
        bindparam("schedule_columns", type_=ARRAY(Text)),
        bindparam("item_tables", type_=ARRAY(Text)),
        bindparam("unnamed", type_=ARRAY(Text)),
        bindparam("telling", type_=ARRAY(Text)),
    )
    if tools is None:
        return text(sql).bindparams(*shared, bindparam("txns", type_=ARRAY(BigInteger)))
    return text(sql).bindparams(
        *shared,
        bindparam("candidates", type_=Integer),
        bindparam("plugin_candidates", type_=Integer),
        bindparam("plugin_quiet", type_=ARRAY(Text)),
        *(bindparam(f"ids_{tool}", type_=ARRAY(Integer)) for tool in tools),
    )


@dataclass(frozen=True)
class FeedEntry:
    """One item, as the feed shows it."""

    entity_type: str
    entity_id: int
    title: str
    initiative_id: int | None
    initiative_name: str | None
    tool: str | None
    tool_id: int | None
    tool_title: str | None
    latest: datetime
    verbs: list[str]
    #: The latest of them, what was touched with it (columns and facets), and
    #: the plug-in that did it, if one did.
    latest_verb: str
    latest_changed: list[str]
    latest_install: int | None
    #: What people edited on it, each once: its columns and facets by name,
    #: :data:`BODY` for its text.
    fields: list[str]
    actors: list[MemberProfile]
    #: The plug-ins that changed it, by install, after the people.
    installs: list[int]
    actor_count: int


async def readable_tools(
    session: AsyncSession,
    *,
    initiative_id: int | None = None,
    tool: Tool | None = None,
    tool_id: int | None = None,
) -> dict[str, list[int]]:
    """The tools the reader can open, by kind, narrowed to one initiative or one
    tool where those are given: what the feed's scan is held to."""
    rows = select(SearchEntry.entity_type, SearchEntry.entity_id).where(
        SearchEntry.chunk_ix == 0,
        col(SearchEntry.entity_type).in_([t.value for t in Tool]),
    )
    if initiative_id is not None:
        rows = rows.where(SearchEntry.initiative_id == initiative_id)
    if tool is not None and tool_id is not None:
        rows = rows.where(
            SearchEntry.entity_type == tool.value, SearchEntry.entity_id == tool_id
        )
    tools: dict[str, list[int]] = {}
    for kind, entity_id in (await session.exec(rows)).all():
        tools.setdefault(kind, []).append(entity_id)
    return tools


def verb_params() -> dict[str, Any]:
    """What :func:`_verb` and the quiet filter read: the facets that are no
    news, the columns that reschedule, the tables an item is, what an entry
    does not name, and which verb tells of several at once."""
    return {
        "quiet": list(QUIET_FACETS),
        "schedule_columns": list(_SCHEDULE_COLUMNS),
        "item_tables": sorted(CONTENT_KIND_TABLES.values()),
        "unnamed": list(_UNNAMED),
        "telling": [verb.value for verb in _TELLING],
    }


def query(
    tools: dict[str, list[int]],
    *,
    reader_id: int,
    since: datetime | None = None,
    plugins: bool = True,
) -> tuple[Any, dict]:
    """The candidates' statement over ``tools``, from ``since`` where that is
    inside the :data:`WINDOW`, and its parameters. Without ``plugins``, over
    people's changes alone."""
    start = datetime.now(UTC) - WINDOW
    params: dict[str, Any] = {
        "reader": reader_id,
        "since": max(since, start) if since else start,
        "candidates": CANDIDATE_CHANGES,
        "plugin_candidates": PLUGIN_CANDIDATE_CHANGES if plugins else 0,
        "plugin_quiet": [facet for facet in QUIET_FACETS if facet != PLUGIN_VALUES],
        **verb_params(),
        **{f"ids_{tool}": ids for tool, ids in tools.items()},
    }
    return _statement(sorted(tools)), params


def batch_query(txns: list[int], *, reader_id: int) -> tuple[Any, dict]:
    """The same statement over the changes of the transactions ``txns``, and
    its parameters: what those transactions did that the reader can see,
    people's and plug-ins' changes, never the reader's own. ``done`` pairs each
    verb with who did it (``verb:person:install``), newest first."""
    return _statement(None), {
        "reader": reader_id,
        "since": datetime.now(UTC) - WINDOW,
        "txns": txns,
        **verb_params(),
    }


async def _involved(
    session: AsyncSession, reader_id: int, items: dict[str, list[int]]
) -> set[tuple[str, int]]:
    """The items, of those given by kind, the reader made or is named on."""
    found: set[tuple[str, int]] = set()
    tied_by = naming(routed_tools(session))
    for kind, ids in items.items():
        for table, item_column, person_column, _tie in tied_by.get(kind, ()):
            rows = await session.exec(
                select(table.c[item_column]).where(  # type: ignore[call-overload]
                    ids_in(table.c[item_column], ids),
                    table.c[person_column] == reader_id,
                )
            )
            found.update((kind, item_id) for item_id in rows.all())
    return found


def _score(row: Any, now: datetime, involved: bool, half_life: timedelta) -> float:
    age = now - row["latest"]
    # Unsubscribing from an item takes back what made it the reader's.
    kept = not row["unsubscribed"]
    relevance = (
        1
        + (INVOLVED_WEIGHT if involved and kept else 0)
        + (CHANGED_WEIGHT if row["changed"] else 0)
        + (SUBSCRIBED_WEIGHT if row["subscribed"] and kept else 0)
        + (OPENED_WEIGHT if row["opened"] else 0)
        + (BOOKMARKED_WEIGHT if row["bookmarked"] else 0)
    )
    return 2 ** (-age / half_life) * boosted(1, row["level"]) * relevance


async def feed(
    session: AsyncSession,
    *,
    reader_id: int,
    view: FeedView = FeedView.all,
    initiative_id: int | None = None,
    tool: Tool | None = None,
    tool_id: int | None = None,
    since: datetime | None = None,
    plugins: bool = True,
    days_in: tzinfo | None = None,
    page: int = 1,
    page_size: int = PAGE_SIZE,
) -> tuple[list[FeedEntry], bool]:
    """One page of the reader's feed, on their own routed session.

    Narrowed to one initiative, or to one tool (any :class:`Tool`, with the id
    of the instance), or to the changes since a moment, where those are given.
    Narrowing only removes changes, as leaving out ``plugins``' does. With
    ``days_in``, the zone the reader's days are counted in, the newest day comes
    first and each day is ranked; without, the whole is. Returns the page's
    entries and whether another page follows.
    """
    tools = await readable_tools(
        session, initiative_id=initiative_id, tool=tool, tool_id=tool_id
    )
    if not tools:
        return [], False
    statement, params = query(tools, reader_id=reader_id, since=since, plugins=plugins)
    rows = (await session.exec(statement, params=params)).mappings().all()  # type: ignore[call-overload]

    by_kind: dict[str, list[int]] = {}
    for row in rows:
        by_kind.setdefault(row["entity_type"], []).append(row["entity_id"])
    involved = await _involved(session, reader_id, by_kind)

    def wanted(row: Any) -> bool:
        if view is FeedView.yours:
            return row["changed"] or (row["entity_type"], row["entity_id"]) in involved
        if view is FeedView.comments:
            return Verb.commented.value in (row["verbs"] or ())
        return True

    now = datetime.now(UTC)

    def order(row: Any) -> tuple:
        item = (row["entity_type"], row["entity_id"])
        score = _score(
            row, now, item in involved, DAY_HALF_LIFE if days_in else HALF_LIFE
        )
        day = -row["latest"].astimezone(days_in).toordinal() if days_in else 0
        return (day, -score, -row["latest"].timestamp(), *item)

    listed = sorted((row for row in rows if wanted(row)), key=order)
    start = (page - 1) * page_size
    shown = listed[start : start + page_size]

    people_ids = {actor for row in shown for actor in row["actors"] or ()}
    people = (
        {
            person.id: person
            for person in (
                await session.exec(
                    select(MemberProfile).where(ids_in(MemberProfile.id, people_ids))
                )
            ).all()
        }
        if people_ids
        else {}
    )
    body = _body_columns()
    return [
        FeedEntry(
            entity_type=row["entity_type"],
            entity_id=row["entity_id"],
            title=row["title"],
            initiative_id=row["initiative_id"],
            initiative_name=row["initiative_name"],
            tool=row["tool"],
            tool_id=row["tool_id"],
            tool_title=row["tool_title"],
            latest=row["latest"],
            verbs=list(row["verbs"] or []),
            latest_verb=row["latest_verb"],
            latest_changed=list(row["latest_changed"] or ()),
            latest_install=row["latest_install"],
            fields=sorted(
                {BODY if name in body else name for name in row["fields"] or ()}
            ),
            actors=[people[a] for a in row["actors"] or () if a in people],
            installs=(row["installs"] or [])[: ACTORS_SHOWN - len(row["actors"] or ())],
            actor_count=row["actor_count"],
        )
        for row in shown
    ], len(listed) > start + page_size


async def editable(
    session: AsyncSession, entries: list[FeedEntry]
) -> set[tuple[str, int]]:
    """The entries, of those given, the reader can edit, as ``(kind, id)``:
    the ones whose history they can read."""
    if not entries:
        return set()
    pairs = (
        func.unnest(
            literal([entry.entity_type for entry in entries], ARRAY(Text)),
            literal([entry.entity_id for entry in entries], ARRAY(Integer)),
        )
        .table_valued("kind", "id")
        .render_derived()
    )
    rows = await session.exec(
        select(pairs.c.kind, pairs.c.id).where(
            func.entity_access(pairs.c.kind, pairs.c.id, True, True, standing_arg())
        )
    )
    return {(kind, entity_id) for kind, entity_id in rows.all()}
