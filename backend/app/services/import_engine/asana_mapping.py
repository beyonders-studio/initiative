"""Asana's records as this app's envelopes: pure, with no calls.

The fetch reads a project — its sections, tasks, comments, attachments,
dependencies and status updates — into a :class:`ProjectRead`, and
:func:`map_project` turns it into a project envelope and its posts. A
portfolio's fields become its initiative's own properties
(:func:`map_portfolio_fields`), and goals become Progress widgets on a Goals
dashboard (:func:`map_goals`).

Every task in the bundle is named ``task:<n>``, every project ``project:<n>``
(:class:`Placement`), so a link, a post and a dashboard's statement can name
one before the apply has written it.
"""

from __future__ import annotations

import html
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any

from app.core.relationships import RelationshipType
from app.core.tools import Tool, tool_envelope_type
from app.models.tenant.property import PropertyType
from app.services.fields.grouping import describe_groupings
from app.services.import_engine.atlassian_bundle import BundlePost
from app.services.import_engine.comment_markdown import comment_markdown
from app.services.import_engine.confluence_storage import (
    StorageResult,
    storage_to_lexical,
)
from app.services.import_engine.jira_attachments import (
    StoredImage,
    media_urls,
    unreferenced_section,
)
from app.services.import_engine.jira_fields import _unique
from app.services.import_engine.mapping import (
    DEFAULT_TAG_COLOR,
    POSITION_STEP,
    MappedProject,
    build_envelope,
    category_for_name,
    iso_from_date,
    iso_from_timestamp,
    place_tasks,
    subtask_of,
)
from app.services.tenant.tool_layouts import GROUPED_LISTS

#: The task fields every listing of tasks asks for. A person is asked for by
#: name only.
TASK_FIELDS = ",".join(
    (
        "name",
        "html_notes",
        "resource_subtype",
        "approval_status",
        "assignee.name",
        "start_on",
        "start_at",
        "due_on",
        "due_at",
        "completed",
        "completed_at",
        "created_at",
        "modified_at",
        "memberships.project.gid",
        "memberships.section.name",
        "tags.name",
        "tags.color",
        "num_subtasks",
        "num_likes",
        "followers.gid",
        "dependencies.gid",
        "actual_time_minutes",
    )
    + tuple(
        f"custom_fields.{name}"
        for name in (
            "name",
            "resource_subtype",
            "representation_type",
            "is_formula_field",
            "text_value",
            "number_value",
            "display_value",
            "enum_value.name",
            "enum_value.color",
            "multi_enum_values.name",
            "multi_enum_values.color",
            "date_value.date",
            "date_value.date_time",
            "people_value.name",
            "reference_value.gid",
        )
    )
)

#: A project's fields, its portfolio's values among them.
PROJECT_FIELDS = ",".join(
    ("name", "html_notes", "start_on", "due_on", "archived", "modified_at")
    + tuple(
        part for part in TASK_FIELDS.split(",") if part.startswith("custom_fields.")
    )
)

#: A status update's fields.
STATUS_UPDATE_FIELDS = "title,html_text,text,status_type,author.name,created_at"

#: A comment's fields, read from a task's stories.
STORY_FIELDS = "resource_subtype,html_text,text,created_at,created_by.name"

#: An attachment's fields. Where it can be downloaded from is asked for when
#: it is (:func:`asana.download`).
ATTACHMENT_FIELDS = "name,host,size,view_url"

#: A goal's fields.
GOAL_FIELDS = (
    "name,due_on,metric.progress_source,metric.current_number_value,"
    "metric.target_number_value,metric.is_custom_weight"
)

#: What a goal's supporting work is, read from its relationships.
GOAL_RELATIONSHIP_FIELDS = "supporting_resource.gid,supporting_resource.resource_type"

#: The project's own select its latest status update sets, with Asana's six
#: values in Asana's order.
STATUS_PROPERTY = "Status"
STATUS_OPTIONS = (
    {"value": "on_track", "label": "On track", "color": "#22C55E"},
    {"value": "at_risk", "label": "At risk", "color": "#EAB308"},
    {"value": "off_track", "label": "Off track", "color": "#EF4444"},
    {"value": "on_hold", "label": "On hold", "color": "#3B82F6"},
    {"value": "complete", "label": "Complete", "color": "#8B5CF6"},
    {"value": "dropped", "label": "Dropped", "color": "#94A3B8"},
)
_STATUS_LABELS = {option["value"]: option["label"] for option in STATUS_OPTIONS}

#: The task property sections become when they are not stages.
SECTION_PROPERTY = "Section"

#: The task property each task's tracked time comes over in.
TIME_PROPERTY = "Time tracked (hours)"

#: The dashboard a goal's widget is on.
GOALS_DASHBOARD = "Goals"

#: Asana's colour names, as the hex the app stores.
_COLORS = {
    "red": "#E8384F",
    "orange": "#FD612C",
    "yellow-orange": "#FD9A00",
    "yellow": "#EEC300",
    "yellow-green": "#A4CF30",
    "green": "#62D26F",
    "blue-green": "#37C5AB",
    "aqua": "#20AAEA",
    "blue": "#4186E0",
    "indigo": "#7A6FF0",
    "purple": "#AA62E3",
    "magenta": "#E362E3",
    "hot-pink": "#EA4E9D",
    "pink": "#FC91AD",
    "cool-gray": "#8DA3A6",
}

#: Each dependency type as the link that says the same.
DEPENDENCY_LINKS = {
    "finish_to_start": RelationshipType.starts_after_finish,
    "start_to_start": RelationshipType.starts_after_start,
    "finish_to_finish": RelationshipType.finishes_after_finish,
    "start_to_finish": RelationshipType.finishes_after_start,
}

#: A goal measured by the tasks done in its work.
_COUNTED_SOURCES = frozenset(
    {"project_task_completion", "task_completion", "project_milestone_completion"}
)

#: A goal's widget, and how many sit in one row of the dashboard.
_WIDGET_WIDTH, _WIDGET_HEIGHT, _PER_ROW = 4, 2, 3


def color_of(name: Any) -> str | None:
    """Asana's name for a colour, as hex; ``None`` for none or one unknown.
    A tag's older palette (``dark-green``, ``light-blue``) reads as its
    hue."""
    if not isinstance(name, str):
        return None
    return _COLORS.get(name.removeprefix("dark-").removeprefix("light-"))


def _name(user: Any) -> str | None:
    """A person as Asana names them: the handle the people step places."""
    name = user.get("name") if isinstance(user, dict) else None
    return name.strip() or None if isinstance(name, str) else None


def _gid(record: Any) -> str | None:
    gid = record.get("gid") if isinstance(record, dict) else None
    return gid if isinstance(gid, str) and gid else None


# --- rich text -------------------------------------------------------------


class _Storage(HTMLParser):
    """Asana's rich text in the storage form :func:`storage_to_lexical`
    reads: a person's mention as a user link, an inline picture as an
    attachment image, by the name its attachment has."""

    def __init__(self, attachment_names: dict[str, str]) -> None:
        super().__init__(convert_charrefs=True)
        self._names = attachment_names
        self.out: list[str] = []
        self._mention: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._open(tag, attrs, close="")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._open(tag, attrs, close="/")

    def _open(self, tag: str, attrs: list[tuple[str, str | None]], close: str) -> None:
        found = dict(attrs)
        kind = found.get("data-asana-type")
        if tag == "body":
            return
        if tag == "a" and kind == "user":
            self._mention = None if close else []
            return
        if tag == "img" and kind == "attachment":
            name = self._names.get(found.get("data-asana-gid") or "", "")
            self.out.append(
                f'<ac:image ac:alt="{html.escape(name)}">'
                f'<ri:attachment ri:filename="{html.escape(name)}"/></ac:image>'
                if name
                else "<ac:image></ac:image>"
            )
            return
        written = "".join(
            f' {key}="{html.escape(value or "")}"'
            for key, value in attrs
            if not key.startswith("data-")
        )
        self.out.append(f"<{tag}{written}{close}>")

    def handle_endtag(self, tag: str) -> None:
        if tag == "body":
            return
        if tag == "a" and self._mention is not None:
            name = "".join(self._mention).strip().removeprefix("@").strip()
            self._mention = None
            if name:
                self.out.append(
                    f'<ac:link><ri:user ri:account-id="{html.escape(name)}"/></ac:link>'
                )
            return
        self.out.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        if self._mention is not None:
            self._mention.append(data)
        else:
            self.out.append(html.escape(data, quote=False))


def rich_text(
    html_text: Any,
    plain: Any = None,
    *,
    attachment_names: dict[str, str] | None = None,
    image: Callable[[str], str | None] | None = None,
) -> StorageResult:
    """Asana's rich text, or its plain text where it has none, as an editor
    state. A person it mentions is named as Asana names them; a picture in it
    shows from its upload here (``image``, by its attachment's name)."""
    if isinstance(html_text, str) and html_text.strip():
        parser = _Storage(attachment_names or {})
        parser.feed(html_text)
        parser.close()
        storage = "".join(parser.out)
    else:
        lines = str(plain or "").splitlines()
        storage = "".join(f"<p>{html.escape(line)}</p>" for line in lines)
    return storage_to_lexical(storage, user=lambda name: name, image=image)


def _markdown(content: Any, uploads: Iterable[str]) -> str:
    """An editor state as a task's text, each of ``uploads`` written bare:
    the text is plain, and ``<...>`` in it reads as markup."""
    text = comment_markdown(content)
    for url in uploads:
        text = text.replace(f"(<{url}>)", f"({url})")
    return text


# --- where everything lands ------------------------------------------------


@dataclass
class Placement:
    """Where the fetch put everything: each project's number in the bundle
    and the initiative it lands in (by place in the bundle), each task's
    number and the project it lives in, and each portfolio's initiative."""

    projects: dict[str, int] = field(default_factory=dict)
    initiative_of: dict[str, int] = field(default_factory=dict)
    tasks: dict[str, int] = field(default_factory=dict)
    home_of: dict[str, str] = field(default_factory=dict)
    portfolios: dict[str, int] = field(default_factory=dict)
    #: The tasks that are milestones, which a goal measured by its
    #: milestones counts alone.
    milestones: set[str] = field(default_factory=set)

    def task_ref(self, gid: str) -> str:
        return f"task:{self.tasks[gid]}"

    def project_ref(self, gid: str) -> str:
        return f"project:{self.projects[gid]}"

    def task_initiative(self, gid: str) -> int | None:
        home = self.home_of.get(gid)
        return self.initiative_of.get(home) if home is not None else None


@dataclass
class Tally:
    """What mapping cost, summed over the bundle, for the review."""

    dropped_nodes: int = 0
    skipped: int = 0
    comments: int = 0
    links: int = 0
    links_outside: int = 0
    other_attachments: int = 0
    properties: dict[str, tuple[str, int]] = field(default_factory=dict)
    dropped_fields: set[str] = field(default_factory=set)
    #: What stays behind, by the kind the review names.
    left: Counter[str] = field(default_factory=Counter)

    def count_properties(self, found: dict[str, tuple[str, int]]) -> None:
        for name, (ptype, count) in found.items():
            known = self.properties.get(name)
            self.properties[name] = (ptype, count + (known[1] if known else 0))


@dataclass
class ProjectRead:
    """One Asana project as the fetch read it. ``tasks`` are the tasks that
    live in it, in Asana's order, each subtask after its parent; the rest
    are by task gid."""

    gid: str
    project: dict[str, Any]
    field_gids: set[str]
    sections: list[dict[str, Any]]
    tasks: list[dict[str, Any]]
    parents: dict[str, str] = field(default_factory=dict)
    comments: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    attachments: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    dependencies: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    images: dict[str, list[StoredImage]] = field(default_factory=dict)
    files: dict[str, list[StoredImage]] = field(default_factory=dict)
    status_updates: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class Names:
    """The names the apply gives a new project's statuses and its milestone
    type, in the language of whoever imports: a status or a type named here
    is the one the project is given."""

    todo: str
    in_progress: str
    done: str
    milestone: str


# --- custom fields ---------------------------------------------------------


@dataclass
class _Field:
    name: str
    kind: PropertyType
    options: dict[str, str | None] = field(default_factory=dict)
    count: int = 0


class FieldSet:
    """The custom fields some record filled, read the Jira import's way: only
    fields somebody filled in, only the options seen. A formula's value, and
    a person field holding several people, are left out and named; a
    reference becomes links instead (:meth:`references`)."""

    def __init__(self, field_gids: set[str], taken: set[str]) -> None:
        self._gids = field_gids
        self._taken = taken
        self._fields: dict[str, _Field] = {}
        self._values: dict[str, list[tuple[str, Any]]] = {}
        self._several: set[str] = set()
        self.dropped: set[str] = set()

    def _own(self, record: dict[str, Any]) -> Iterable[dict[str, Any]]:
        for value in record.get("custom_fields") or []:
            if isinstance(value, dict) and _gid(value) in self._gids:
                yield value

    def references(self, record: dict[str, Any]) -> list[str]:
        """The gids a reference field of the record names."""
        return [
            gid
            for value in self._own(record)
            if value.get("resource_subtype") == "reference"
            for target in value.get("reference_value") or []
            if (gid := _gid(target))
        ]

    def add(self, key: str, record: dict[str, Any]) -> None:
        """Read the values ``record`` (a task, a project) filled in."""
        for value in self._own(record):
            gid = str(value["gid"])
            label = str(value.get("name") or "").strip()
            subtype = value.get("resource_subtype")
            if (
                value.get("is_formula_field") is True
                or value.get("representation_type") == "formula"
            ):
                if value.get("display_value") not in (None, ""):
                    self.dropped.add(label)
                continue
            read = _read_value(value, subtype)
            if read is None:
                continue
            kind, stored, options = read
            known = self._fields.get(gid)
            if known is None:
                known = self._fields[gid] = _Field(label or gid, kind)
            elif known.kind is PropertyType.date and kind is PropertyType.datetime:
                known.kind = kind
            if kind is PropertyType.user_reference and len(stored) > 1:
                self._several.add(gid)
            known.count += 1
            for option, color in options:
                known.options.setdefault(option, color)
            self._values.setdefault(key, []).append((gid, stored))

    def finish(
        self, *, project: bool
    ) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
        """The definitions for what somebody filled in, and each record's
        values, by its key; ``project`` marks both a project's own."""
        for gid in self._several:
            self.dropped.add(self._fields.pop(gid).name)
        names = {
            gid: _unique(found.name, self._taken) for gid, found in self._fields.items()
        }
        definitions = []
        for gid, found in self._fields.items():
            definition: dict[str, Any] = {
                "name": names[gid],
                "type": found.kind.value,
                "position": len(definitions),
                **({"project": True} if project else {}),
            }
            if found.kind in (PropertyType.select, PropertyType.multi_select):
                definition["options"] = [
                    {"value": option, "label": option, **({"color": c} if c else {})}
                    for option, c in found.options.items()
                ]
            definitions.append(definition)
        values: dict[str, list[dict[str, Any]]] = {}
        for key, read in self._values.items():
            for gid, stored in read:
                found = self._fields.get(gid)
                if found is None:
                    continue
                values.setdefault(key, []).append(
                    _value(names[gid], found.kind, stored, project=project)
                )
        return definitions, values

    def counts(self) -> dict[str, tuple[str, int]]:
        """Each definition by name, with its type and how many carry it."""
        return {
            found.name: (found.kind.value, found.count)
            for found in self._fields.values()
        }


def _read_value(
    value: dict[str, Any], subtype: Any
) -> tuple[PropertyType, Any, list[tuple[str, str | None]]] | None:
    """One filled value as its type here, what it stores, and the options it
    uses; ``None`` for one left empty, or of a kind with no home here."""
    if value.get("representation_type") == "custom_id":
        shown = value.get("display_value")
        return (PropertyType.text, shown, []) if shown else None
    if subtype == "text":
        text = str(value.get("text_value") or "").strip()
        return (PropertyType.text, text, []) if text else None
    if subtype == "number":
        number = value.get("number_value")
        if isinstance(number, bool) or not isinstance(number, int | float):
            return None
        return PropertyType.number, number, []
    if subtype == "enum":
        option = value.get("enum_value")
        name = str(option.get("name") or "") if isinstance(option, dict) else ""
        if not name:
            return None
        return PropertyType.select, name, [(name, color_of(option.get("color")))]
    if subtype == "multi_enum":
        chosen = [
            (str(option["name"]), color_of(option.get("color")))
            for option in value.get("multi_enum_values") or []
            if isinstance(option, dict) and option.get("name")
        ]
        if not chosen:
            return None
        return PropertyType.multi_select, [name for name, _ in chosen], chosen
    if subtype == "date":
        when = value.get("date_value")
        if not isinstance(when, dict):
            return None
        if when.get("date_time"):
            stamp = iso_from_timestamp(when["date_time"])
            return (PropertyType.datetime, stamp, []) if stamp else None
        day = str(when.get("date") or "")[:10]
        return (PropertyType.date, day, []) if iso_from_date(day) else None
    if subtype == "people":
        people = [
            name
            for person in value.get("people_value") or []
            if (name := _name(person))
        ]
        return (PropertyType.user_reference, people, []) if people else None
    return None


def _value(
    name: str, kind: PropertyType, stored: Any, *, project: bool
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "property_name": name,
        "property_type": kind.value,
        **({"project": True} if project else {}),
    }
    if kind is PropertyType.number:
        entry["value_number"] = stored
    elif kind is PropertyType.multi_select:
        entry["value_json"] = stored
    elif kind is PropertyType.user_reference:
        entry["value_handle"] = stored[0]
    elif kind is PropertyType.datetime and len(str(stored)) == 10:
        entry["value_text"] = iso_from_date(stored)
    else:
        entry["value_text"] = stored
    return entry


# --- a project -------------------------------------------------------------


def _section_of(task: dict[str, Any], project_gid: str) -> str | None:
    for membership in task.get("memberships") or []:
        if not isinstance(membership, dict):
            continue
        if _gid(membership.get("project")) == project_gid:
            section = membership.get("section")
            name = section.get("name") if isinstance(section, dict) else None
            return name.strip() or None if isinstance(name, str) else None
    return None


def _when(day: Any, moment: Any) -> str | None:
    return iso_from_timestamp(moment) if moment else iso_from_date(day)


def _grouped_layouts(place: int) -> list[dict[str, Any]]:
    """The project's table, board and Gantt, starting grouped by the property
    at ``place``. A board's columns are its statuses, so it offers the rest."""
    field_name = f"property:{place}"
    offered = [
        entry["name"] for entry in describe_groupings("tasks") if not entry["bucket"]
    ]
    return [
        {
            "kind": kind,
            "definition": {
                "groupings": [
                    {"field": name}
                    for name in (*offered, field_name)
                    if kind != "board" or name != "task_status_id"
                ],
                "group_by": field_name,
            },
        }
        for kind in GROUPED_LISTS
    ]


def map_project(
    read: ProjectRead,
    placement: Placement,
    tally: Tally,
    *,
    names: Names,
    guild_id: int,
    app_version: str,
    portfolio_values: list[dict[str, Any]] | None = None,
) -> tuple[MappedProject, list[BundlePost]]:
    """The project's envelope, and its status updates as posts linked to it.

    ``portfolio_values`` are the project's values of its portfolio's fields,
    which the initiative declares (:func:`map_portfolio_fields`)."""
    project = read.project
    here = placement.initiative_of.get(read.gid)
    sections = [
        name
        for section in read.sections
        if isinstance(name := section.get("name"), str) and name.strip()
    ]
    sections = list(dict.fromkeys(name.strip() for name in sections))
    stages = bool(sections) and all(category_for_name(name) for name in sections)
    taken: set[str] = set()
    fields = FieldSet(read.field_gids, taken)
    tasks: list[dict[str, Any]] = []
    finished: list[dict[str, Any]] = []
    section_values: dict[str, str] = {}
    hours: dict[str, float] = {}

    for index, raw in enumerate(read.tasks):
        gid = _gid(raw)
        title = str(raw.get("name") or "").strip()
        if gid is None or gid not in placement.tasks or not title:
            tally.skipped += 1
            continue
        task, finish = _map_task(
            raw,
            gid,
            title=title,
            index=index,
            read=read,
            placement=placement,
            tally=tally,
            names=names,
            guild_id=guild_id,
            here=here,
        )
        section = _section_of(raw, read.gid)
        if stages:
            task["status_name"] = section or ""
        elif section is not None:
            section_values[gid] = section
        minutes = raw.get("actual_time_minutes")
        if (
            isinstance(minutes, int | float)
            and not isinstance(minutes, bool)
            and minutes > 0
        ):
            hours[gid] = round(minutes / 60, 2)
        fields.add(gid, raw)
        tasks.append(task)
        if finish:
            finished.append(task)

    definitions, values = fields.finish(project=True)
    tally.dropped_fields |= fields.dropped
    counts = fields.counts()
    layouts: list[dict[str, Any]] = []
    if stages:
        statuses = place_tasks(tasks, sections, finished=finished)
    else:
        statuses = [
            {
                "name": name,
                "category": category,
                "position": place,
                "is_default": not place,
            }
            for place, (name, category) in enumerate(
                (
                    (names.todo, "todo"),
                    (names.in_progress, "in_progress"),
                    (names.done, "done"),
                )
            )
        ]
        for task in tasks:
            task["status_name"] = names.todo
        for task in finished:
            task["status_name"] = names.done
        if sections:
            name = _unique(SECTION_PROPERTY, taken)
            definitions.append(
                {
                    "name": name,
                    "type": PropertyType.select.value,
                    "position": len(definitions),
                    "options": [{"value": s, "label": s} for s in sections],
                    "project": True,
                }
            )
            counts[name] = (PropertyType.select.value, len(section_values))
            for gid, section in section_values.items():
                values.setdefault(gid, []).append(
                    _value(name, PropertyType.select, section, project=True)
                )
            layouts = _grouped_layouts(len(definitions))
    if hours:
        name = _unique(TIME_PROPERTY, taken)
        definitions.append(
            {
                "name": name,
                "type": PropertyType.number.value,
                "position": len(definitions),
                "project": True,
            }
        )
        counts[name] = (PropertyType.number.value, len(hours))
        tally.left["time_entries"] += len(hours)
        for gid, total in hours.items():
            values.setdefault(gid, []).append(
                _value(name, PropertyType.number, total, project=True)
            )
    for task in tasks:
        gid = task.pop("_gid")
        task["properties"] = values.get(gid, [])
        for target in fields.references({"custom_fields": task.pop("_fields")}):
            _link(task, target, RelationshipType.related_to, placement, tally, here)

    description = rich_text(project.get("html_notes"))
    tally.dropped_nodes += sum(description.dropped.values())
    envelope = build_envelope(
        name=str(project.get("name") or ""),
        description=comment_markdown(description.content) or None,
        statuses=statuses,
        tasks=tasks,
        app_version=app_version,
        source_url="https://app.asana.com",
        property_definitions=definitions,
        task_types=None,
    )
    envelope["layouts"] = layouts
    envelope["project"].update(
        start_date=str(project.get("start_on") or "")[:10] or None,
        end_date=str(project.get("due_on") or "")[:10] or None,
        # Asana keeps no time of archiving; its last change is the nearest.
        archived_at=iso_from_timestamp(project.get("modified_at"))
        if project.get("archived") is True
        else None,
    )
    updates = sorted(
        read.status_updates, key=lambda update: str(update.get("created_at") or "")
    )
    own = [
        {
            "property_name": STATUS_PROPERTY,
            "property_type": PropertyType.select.value,
            "value_text": latest,
            "own": True,
            "options": [dict(option) for option in STATUS_OPTIONS],
        }
        for latest in [
            update.get("status_type")
            for update in updates[-1:]
            if update.get("status_type") in _STATUS_LABELS
        ]
    ]
    envelope["project"]["properties"] = [*own, *(portfolio_values or [])]
    counts.update({STATUS_PROPERTY: (PropertyType.select.value, 1)} if own else {})
    tally.count_properties(counts)
    posts = [
        post
        for update in updates
        if (post := status_post(update, [placement.project_ref(read.gid)], tally))
    ]
    return (
        MappedProject(envelope=envelope, properties=counts),
        posts,
    )


def _map_task(
    raw: dict[str, Any],
    gid: str,
    *,
    title: str,
    index: int,
    read: ProjectRead,
    placement: Placement,
    tally: Tally,
    names: Names,
    guild_id: int,
    here: int | None,
) -> tuple[dict[str, Any], bool]:
    """One task, without its status or properties yet; and whether Asana has
    it finished."""
    attached = read.attachments.get(gid, [])
    images = read.images.get(gid, [])
    urls = media_urls(images, guild_id=guild_id)
    description = rich_text(
        raw.get("html_notes"),
        attachment_names={
            str(a["gid"]): str(a.get("name") or "") for a in attached if _gid(a)
        },
        image=urls.get,
    )
    tally.dropped_nodes += sum(description.dropped.values())
    text = _markdown(description.content, urls.values())
    section = unreferenced_section(images, set(description.shown), guild_id=guild_id)
    elsewhere = [
        f"[{str(a.get('name') or a.get('view_url')).replace(']', '')}]({a['view_url']})"
        for a in attached
        if a.get("host") != "asana"
        and isinstance(a.get("view_url"), str)
        and a["view_url"].startswith(("https://", "http://"))
    ]
    tally.other_attachments += sum(
        1 for a in attached if a.get("host") != "asana"
    ) - len(elsewhere)
    if elsewhere:
        links_section = "\n".join(
            ["**Links**", "", *(f"- {line}" for line in elsewhere)]
        )
        section = (
            f"{section}\n\n{links_section}" if section else f"---\n\n{links_section}"
        )
    if section:
        text = f"{text}\n\n{section}" if text else section

    completed = raw.get("completed") is True
    assignee = _name(raw.get("assignee"))
    task: dict[str, Any] = {
        "_gid": gid,
        "_fields": raw.get("custom_fields") or [],
        "title": title,
        "description": text or None,
        "status_name": "",
        "position": index * POSITION_STEP,
        "tags": [
            {
                "name": tag["name"].strip(),
                "color": color_of(tag.get("color")) or DEFAULT_TAG_COLOR,
            }
            for tag in raw.get("tags") or []
            if isinstance(tag, dict)
            and isinstance(tag.get("name"), str)
            and tag["name"].strip()
        ],
        "assignee_handles": [assignee] if assignee else [],
        "checklist": [],
        "properties": [],
        "links": [],
        "comments": [],
        "external_ref": placement.task_ref(gid),
        "mention_handles": list(description.mentions),
        "start_date": _when(raw.get("start_on"), raw.get("start_at")),
        "due_date": _when(raw.get("due_on"), raw.get("due_at")),
        "created_at": iso_from_timestamp(raw.get("created_at")),
        "updated_at": iso_from_timestamp(raw.get("modified_at")),
        "completed_at": iso_from_timestamp(raw.get("completed_at"))
        if completed
        else None,
    }
    subtype = raw.get("resource_subtype")
    if subtype == "milestone":
        task["type_name"] = names.milestone
    if subtype == "approval":
        if not completed and assignee:
            # Asana asks the assignee; so does the task here.
            task["approver_handles"] = [assignee]
        if raw.get("approval_status") not in (None, "pending"):
            tally.left["approval_answers"] += 1
    if raw.get("followers"):
        tally.left["followers"] += 1
    likes = raw.get("num_likes")
    if isinstance(likes, int) and not isinstance(likes, bool):
        tally.left["likes"] += likes

    parent = read.parents.get(gid)
    if parent is not None and parent in placement.tasks:
        task["links"].append(subtask_of(placement.task_ref(parent)))
        tally.links += 1
    others = [
        project
        for membership in raw.get("memberships") or []
        if isinstance(membership, dict)
        and (project := _gid(membership.get("project")))
        and project != read.gid
        and project in placement.projects
    ]
    if others:
        tally.left["other_project_values"] += 1
    for project in dict.fromkeys(others):
        if placement.initiative_of.get(project) == here:
            task["links"].append(
                {
                    "type": RelationshipType.part_of.value,
                    "target_external_ref": placement.project_ref(project),
                }
            )
            tally.links += 1
        else:
            tally.left["cross_initiative_links"] += 1
    for dependency in read.dependencies.get(gid, []):
        relationship = DEPENDENCY_LINKS.get(dependency.get("dependency_type"))
        target = _gid(dependency)
        if relationship is None:
            relationship = RelationshipType.starts_after_finish
        if target is not None:
            _link(task, target, relationship, placement, tally, here)

    for story in read.comments.get(gid, []):
        if story.get("resource_subtype") != "comment_added":
            continue
        said = rich_text(story.get("html_text"), story.get("text"), image=urls.get)
        body = _markdown(said.content, urls.values()).strip()
        if not body:
            continue
        tally.dropped_nodes += sum(said.dropped.values())
        author = _name(story.get("created_by"))
        task["comments"].append(
            {
                "author_handle": author,
                "author_name": author,
                "body": body,
                "created_at": iso_from_timestamp(story.get("created_at")),
                "external_ref": f"asana:{story['gid']}" if _gid(story) else None,
                "mention_handles": list(said.mentions),
            }
        )
        tally.comments += 1
    for file in read.files.get(gid, []):
        task["links"].append(
            {
                "type": RelationshipType.attached.value,
                "target_external_ref": f"entry:assets/{file.storage_key}",
            }
        )
    return task, completed


def _link(
    task: dict[str, Any],
    target: str,
    relationship: RelationshipType,
    placement: Placement,
    tally: Tally,
    here: int | None,
) -> None:
    """A link from ``task`` to the task ``target``: drawn when both land in
    one initiative, counted as staying behind when they do not, and as
    outside what was read when the target was not."""
    if target not in placement.tasks:
        tally.links_outside += 1
    elif placement.task_initiative(target) != here:
        tally.left["cross_initiative_links"] += 1
    else:
        task["links"].append(
            {
                "type": relationship.value,
                "target_external_ref": placement.task_ref(target),
            }
        )
        tally.links += 1


def status_post(
    update: dict[str, Any], related_to: list[str], tally: Tally
) -> BundlePost | None:
    """One status update as a post under its author and date, related to
    ``related_to``."""
    body = rich_text(update.get("html_text"), update.get("text"))
    tally.dropped_nodes += sum(body.dropped.values())
    title = str(update.get("title") or "").strip() or _STATUS_LABELS.get(
        str(update.get("status_type")), ""
    )
    if not title and not body.mentions and not comment_markdown(body.content):
        return None
    return BundlePost(
        {
            "type": tool_envelope_type(Tool.post),
            "schema_version": 1,
            "name": title or "Status update",
            "body": body.content,
            "tags": [],
            "properties": [],
            "mention_handles": list(body.mentions),
        },
        author_handle=_name(update.get("author")),
        created_at=iso_from_timestamp(update.get("created_at")),
        related_to=related_to,
    )


# --- a portfolio -------------------------------------------------------------


def map_portfolio_fields(
    field_gids: set[str], projects: dict[str, dict[str, Any]]
) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]], FieldSet]:
    """A portfolio's fields as its initiative's own properties, and each of
    its projects' values of them, by project gid. Only the fields one of its
    projects filled in, with the options they used."""
    fields = FieldSet(field_gids, set())
    for gid, project in projects.items():
        fields.add(gid, project)
    definitions, values = fields.finish(project=False)
    return definitions, values, fields


# --- goals -------------------------------------------------------------------


def map_goals(
    goals: dict[str, dict[str, Any]],
    supporting: dict[str, list[dict[str, Any]]],
    placement: Placement,
    portfolio_projects: dict[str, list[str]],
    tally: Tally,
    *,
    today: str,
) -> dict[int, dict[str, Any]]:
    """Each goal as a Progress widget on a Goals dashboard in the initiative
    its work landed in, by that initiative's place in the bundle; a subgoal's
    beside its parent's. A goal measured by its work counts the tasks done in
    it, and any other shows the number Asana has for it today. One whose work
    did not come over stays behind."""

    def work(gid: str) -> tuple[list[int], list[int], int | None]:
        projects: list[str] = []
        tasks: list[str] = []
        for relationship in supporting.get(gid, []):
            resource = relationship.get("supporting_resource")
            target = _gid(resource)
            kind = resource.get("resource_type") if isinstance(resource, dict) else None
            if target is None:
                continue
            if kind == "project" and target in placement.projects:
                projects.append(target)
            elif kind == "portfolio":
                projects.extend(
                    p
                    for p in portfolio_projects.get(target, [])
                    if p in placement.projects
                )
            elif kind == "task" and target in placement.tasks:
                tasks.append(target)
        metric = goals[gid].get("metric")
        if (
            isinstance(metric, dict)
            and metric.get("progress_source") == "project_milestone_completion"
        ):
            # Its projects' milestones are what it counts, not all their tasks.
            within = set(projects)
            tasks.extend(
                t for t in placement.milestones if placement.home_of.get(t) in within
            )
            landed_projects, projects = projects, []
        else:
            landed_projects = projects
        landed = [placement.initiative_of[p] for p in landed_projects] + [
            initiative
            for t in tasks
            if (initiative := placement.task_initiative(t)) is not None
        ]
        return (
            sorted({placement.projects[p] for p in projects}),
            sorted({placement.tasks[t] for t in tasks}),
            landed[0] if landed else None,
        )

    subgoals: dict[str, list[str]] = {
        gid: [
            target
            for relationship in supporting.get(gid, [])
            if isinstance(relationship.get("supporting_resource"), dict)
            and relationship["supporting_resource"].get("resource_type") == "goal"
            and (target := _gid(relationship["supporting_resource"])) in goals
        ]
        for gid in goals
    }
    is_subgoal = {target for targets in subgoals.values() for target in targets}
    placed: dict[str, int] = {}
    order: list[str] = []

    def land(gid: str, initiative: int) -> None:
        if gid in placed:
            return
        placed[gid] = initiative
        order.append(gid)
        for target in subgoals[gid]:
            land(target, initiative)

    for gid in [*(g for g in goals if g not in is_subgoal), *goals]:
        if gid not in placed and (home := work(gid)[2]) is not None:
            land(gid, home)
    tally.left["goals_without_work"] += len(goals) - len(placed)

    dashboards: dict[int, dict[str, Any]] = {}
    for gid in order:
        goal = goals[gid]
        metric = goal.get("metric") if isinstance(goal.get("metric"), dict) else {}
        if metric.get("is_custom_weight") is True:
            tally.left["contribution_weights"] += 1
        projects, tasks, _home = work(gid)
        widget = _goal_widget(goal, metric, projects, tasks, today=today)
        dashboard = dashboards.setdefault(
            placed[gid],
            {
                "type": tool_envelope_type(Tool.dashboard),
                "schema_version": 1,
                "name": GOALS_DASHBOARD,
                "definition": {"widgets": []},
                "config": {},
                "tags": [],
                "properties": [],
            },
        )
        widgets = dashboard["definition"]["widgets"]
        place = len(widgets)
        widget["id"] = f"goal-{place + 1}"
        widget["grid"] = {
            "x": (place % _PER_ROW) * _WIDGET_WIDTH,
            "y": (place // _PER_ROW) * _WIDGET_HEIGHT,
            "w": _WIDGET_WIDTH,
            "h": _WIDGET_HEIGHT,
        }
        widgets.append(widget)
    return dashboards


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _goal_widget(
    goal: dict[str, Any],
    metric: dict[str, Any],
    projects: list[int],
    tasks: list[int],
    *,
    today: str,
) -> dict[str, Any]:
    options: dict[str, Any] = {}
    if (target := _number(metric.get("target_number_value"))) is not None:
        options["target"] = target
    if iso_from_date(goal.get("due_on")):
        options["target_date"] = str(goal["due_on"])[:10]
    widget: dict[str, Any] = {
        "type": "progress",
        "title": str(goal.get("name") or "").strip()[:200] or GOALS_DASHBOARD,
        "options": options,
    }
    if metric.get("progress_source") in _COUNTED_SOURCES and (projects or tasks):
        named = [
            *(
                [f"tasks.project_id IN ({', '.join(map(str, projects))})"]
                if projects
                else []
            ),
            *([f"tasks.id IN ({', '.join(map(str, tasks))})"] if tasks else []),
        ]
        widget["binding"] = {
            "source": "query",
            "sql": "SELECT count(tasks.completed_at) AS done, count(*) AS total "
            f"FROM tasks WHERE {' OR '.join(named)}",
        }
        widget["mapping"] = {"value": [0], "total": [1]}
        return widget
    current = _number(metric.get("current_number_value"))
    widget["binding"] = {
        "source": "values",
        "values": [{"day": today, "value": current}] if current is not None else [],
    }
    return widget
