"""The value datasets — the tags and their values, and every property's
definition and its values.

A tag belongs to the community or to an initiative rather than to any one
tool: one tag, and a value for it on whatever it reaches. So its values are
one dataset across every tool, and a report on story points or a release is a
report on the initiative, grouped by the tag's own name. A project's, a
collection's and a plug-in's properties are in the metadata pair, the same
shape.

Who may read a value is who may read the thing it is on, and the initiative a
dashboard sits on narrows both, in the database (``tag_values_path``,
``metadata_values_path``); a tag only on what the reader cannot see is not
theirs to read.
"""

from __future__ import annotations

from app.models.tenant.metadata import MetadataDefinition, MetadataValue
from app.models.tenant.tag import Tag, TagValue
from app.services.fields.derive import derive_fields
from app.services.fields.spec import ControlKind, Dataset, Hop, Relation, column


def build_metadata_definitions() -> Dataset:
    return Dataset(
        model=MetadataDefinition,
        # No tool: a definition is its owner's, and sharing governs things.
        name_override="metadata_definitions",
        fields=derive_fields(MetadataDefinition),
    )


def build_metadata_values() -> Dataset:
    return Dataset(
        model=MetadataValue,
        name_override="metadata_values",
        # A person-valued property holds an account id with no foreign key to
        # say so. Saying it here is what lets ``value_user_id = me`` read.
        fields=derive_fields(MetadataValue, references={"value_user_id": "users"})
        + (
            # A multi-select's choices, which live only here. Read out as the
            # document's text (``["a", "b"]``); ``value_json @> '["a"]'`` counts
            # one choice. A document is not something a filter compares.
            column(
                "value_json",
                MetadataValue.value_json,
                kind=ControlKind.text,
                filterable=False,
                offer=False,
            ),
        ),
        relations=(
            Relation(
                name="property",
                hops=(
                    Hop(dataset="metadata_definitions", left="property_id", right="id"),
                ),
            ),
        ),
    )


def build_tags() -> Dataset:
    return Dataset(
        model=Tag,
        # No tool: a tag is its place's, and sharing governs things.
        name_override="tags",
        fields=derive_fields(Tag),
    )


def build_tag_values() -> Dataset:
    return Dataset(
        model=TagValue,
        name_override="tag_values",
        fields=derive_fields(TagValue, references={"value_user_id": "users"})
        + (
            # A multi-select's choices, as ``metadata_values`` has them.
            column(
                "value_json",
                TagValue.value_json,
                kind=ControlKind.text,
                filterable=False,
                offer=False,
            ),
        ),
        relations=(
            Relation(
                name="tag",
                hops=(Hop(dataset="tags", left="tag_id", right="id"),),
            ),
        ),
    )
