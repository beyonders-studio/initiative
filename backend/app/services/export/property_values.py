"""Custom-property serialization for export envelopes.

One flat, by-NAME encoding shared by every envelope that carries properties
(each tool row and each row inside one — the project envelope's values use the
same type→field rules via its own pydantic model), so an import reads them all
with one rule set:

- text/url/select  → ``value_text``
- number, currency, scale → ``value_number``, and a currency's code as
  ``currency``
- checkbox         → ``value_boolean``
- date/datetime    → ``value_text`` (ISO 8601)
- multi_select     → ``value_json``
- user_reference   → ``value_handle``, and ``value_name`` beside it
- file             → ``value_name``, the file's name, which an import leaves
  out: the file is not in the envelope
- signature        → ``value_name``, the name its signer typed, and when as
  ``value_text``, which an import leaves out: an import signs for nobody

A task's value of its project's property says ``project``, so an import puts
it on the property the project envelope declares. A tool's value of its own
property says ``own``, and an item's value of another tool's property (an
event's of its calendar's) says ``tool``; each carries the property's options
and counter settings, so an import makes the property again on the tool it
makes. Every other value is a tag's, which an import binds to a tag of that
name and type, as it bound the initiative's fields before they were tags; a
tag with no value goes by name in ``tags``.

Reads the ``PropertySummary`` and ``TagSummary`` lists every row carries once
``properties_service.annotate_properties`` and ``tags_service.annotate_tags``
have run — the same values its read shows, but a collection's properties,
which its collection's own record carries, and a plug-in's, which only the
plug-in writes.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from app.core import usernames
from app.schemas.tenant.property import PropertySummary, annotated_properties
from app.schemas.tenant.tag import TagSummary, annotated_tags


def _iso(value: Any) -> Any:
    return value.isoformat() if isinstance(value, (date, datetime)) else value


def property_export_dict(summary: PropertySummary | TagSummary) -> dict:
    prop_type = (
        summary.type.value if hasattr(summary.type, "value") else str(summary.type)
    )
    value = summary.value
    record: dict = {"property_name": summary.name, "property_type": prop_type}
    if prop_type in ("text", "url", "select"):
        record["value_text"] = value
    elif prop_type in ("number", "currency", "scale", "counter"):
        record["value_number"] = float(value) if value is not None else None
    elif prop_type == "checkbox":
        record["value_boolean"] = value
    elif prop_type in ("date", "datetime"):
        record["value_text"] = _iso(value)
    elif prop_type == "multi_select":
        record["value_json"] = value
    elif prop_type == "user_reference":
        known = isinstance(value, dict) and value.get("username")
        record["value_handle"] = (
            usernames.format_handle(value["username"], value["discriminator"])
            if known
            else None
        )
        # What the community calls them, for a reader; the handle is what an
        # import matches on.
        record["value_name"] = (
            (value.get("display_name") or record["value_handle"]) if known else None
        )
    elif prop_type == "file":
        # For a reader; nothing an import could place.
        record["value_name"] = value.get("name") if isinstance(value, dict) else None
    elif prop_type == "signature" and isinstance(value, dict):
        # For a reader, as the file's is.
        record["value_name"] = value["name"]
        record["value_text"] = _iso(value["signed_at"])
    if summary.currency is not None:
        record["currency"] = summary.currency.value
    owner, own = getattr(summary, "owner", None), getattr(summary, "own", False)
    if owner == "project" and not own:
        # Its project envelope declares the property.
        record["project"] = True
    elif owner is not None:
        record["own" if own else "tool"] = True
        # What an import makes the property again with, on the tool it makes.
        if summary.options:
            record["options"] = [
                option.model_dump(mode="json", exclude_none=True)
                for option in summary.options
            ]
        if summary.counter is not None:
            record["counter"] = summary.counter.model_dump(mode="json")
    return record


def portable_summaries(row: Any) -> list[PropertySummary]:
    """The property values ``row`` carries that an envelope carries with it:
    its tool's."""
    return [
        summary
        for summary in annotated_properties(row)
        if summary.install_id is None and summary.owner != "collection"
    ]


def plain_tags(row: Any) -> list[TagSummary]:
    """The tags on ``row`` that hold no value, which an envelope names."""
    return [tag for tag in annotated_tags(row) if tag.type is None]


def exported_properties(row: Any) -> list[dict]:
    """The values ``row`` carries with it, its project's properties
    (:func:`portable_summaries`) and its tags', in the flat by-name
    encoding."""
    return [
        property_export_dict(summary)
        for summary in (
            *portable_summaries(row),
            *(tag for tag in annotated_tags(row) if tag.type is not None),
        )
    ]
