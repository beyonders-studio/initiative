import builtins
from collections.abc import Iterable
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import Enum
from typing import TYPE_CHECKING, Any, Optional

from pydantic import ConfigDict
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlmodel import Enum as SQLEnum
from sqlmodel import Field, Relationship, SQLModel

from app.core.tools import (
    INSTALL_PROPERTY_KIND,
    ITEM_PROPERTY_OWNERS,
    PROPERTY_OWNERS,
    PROPERTY_TARGETS,
)
from app.db.registry_checks import FROM_REGISTRY, listed
from app.models.tenant._mixins import CreatedByMixin

if TYPE_CHECKING:  # pragma: no cover
    from app.models.platform.user_profile_view import MemberProfile
    from app.models.tenant.file import File
    from app.models.tenant.initiative import Initiative


class PropertyType(str, Enum):
    """What a property's values are.

    The property types, which every owner may define, and beside them the
    kinds only a plug-in's definitions take: ``link`` and ``badge``, and
    ``json`` for a key its manifest declares no field for.
    """

    text = "text"
    number = "number"
    checkbox = "checkbox"
    date = "date"
    datetime = "datetime"
    url = "url"
    select = "select"
    multi_select = "multi_select"
    user_reference = "user_reference"
    #: An amount of money in the currency its definition names.
    currency = "currency"
    #: 0 to 100, which a layout shows as a number, stars or a bar.
    scale = "scale"
    #: A number people step up and down, by the step its definition's
    #: ``counter`` names and within its bounds, which a layout shows as a
    #: number, a bar or a clock.
    counter = "counter"
    #: One file of the item's initiative, by its id.
    file = "file"
    #: Who signed the item and when, and the name they typed. Written only by
    #: the signer, as themselves.
    signature = "signature"
    #: ``{url, text?}``.
    link = "link"
    #: ``{text, tone?}``.
    badge = "badge"
    #: Any JSON value: a plug-in's key that no field of its manifest declares.
    json = "json"


#: The types whose value names a person, by ``value_user_id``, which a filter
#: compares.
PERSON_TYPES: frozenset[PropertyType] = frozenset(
    {PropertyType.user_reference, PropertyType.signature}
)

#: The types whose definitions hold options a value picks from.
CHOICE_TYPES: frozenset[PropertyType] = frozenset(
    {PropertyType.select, PropertyType.multi_select}
)

#: The types only a plug-in's definitions take.
PLUGIN_ONLY_TYPES: frozenset[PropertyType] = frozenset(
    {PropertyType.link, PropertyType.badge, PropertyType.json}
)
_PLUGIN_ONLY = ", ".join(f"'{kind.value}'" for kind in sorted(PLUGIN_ONLY_TYPES))


def _owner_check(items: Iterable[str], owners: Iterable[str]) -> str:
    """A property belongs to a tool whose items take it, or a collection; an
    own property, to any tool; a plug-in's or a form's, to none of them."""
    tools = [owner for owner in owners if owner != "collection"]
    return (
        f"CASE WHEN owner IS NULL THEN NOT own WHEN own THEN owner IN ({listed(tools)})"
        f" ELSE owner IN ({listed(items)}) END"
    )


class PropertyDefinition(CreatedByMixin, table=True):
    """A typed custom value's definition, and who owns it.

    A definition has one owner, which says who may define it, who writes its
    values, and what removes it. What applies to a whole initiative is a tag
    (``app.models.tenant.tag``), not a definition.

    * ``owner`` and ``owner_id`` — that tool's property, its values on the
      items inside it (a project's tasks, a calendar's events, a plug-in
      tool's rows: ``ToolSet.property_items``), or with ``own`` its one value
      on the tool itself; or a collection's, its values on the files in it.
      No key ties the pair to its tool: the definition's policy asks that the
      tool is in its initiative, and purging the tool removes it
      (``soft_delete``);
    * ``install_id`` — an installed plug-in's properties, declared by its
      manifest rather than typed in, one per ``key`` the install keeps. It
      belongs to no initiative, and goes when the plug-in is uninstalled.
    * ``form_version_id`` — a question of that version of a form, its values
      the answers on the version's responses. It is read and written through
      the form, names no initiative of its own, and goes with its version.

    ``initiative_id`` is the tool's or the collection's initiative, none for
    a tool that is the community's own, a plug-in or a form version.
    """

    __tablename__ = "properties"
    __allow_unmapped__ = True
    model_config = ConfigDict(arbitrary_types_allowed=True)
    __table_args__ = (
        CheckConstraint(
            "(type = 'currency') = (currency IS NOT NULL)",
            name="ck_properties_currency",
        ),
        CheckConstraint(
            "(type = 'counter') = (counter IS NOT NULL)",
            name="ck_properties_counter",
        ),
        CheckConstraint(
            "num_nonnulls(owner_id, install_id, form_version_id) = 1"
            " AND (owner IS NULL) = (owner_id IS NULL)",
            name="ck_properties_one_owner",
        ),
        CheckConstraint(
            _owner_check(ITEM_PROPERTY_OWNERS, PROPERTY_OWNERS),
            name="ck_properties_owner",
            info={
                FROM_REGISTRY: lambda tools: _owner_check(
                    tools.item_property_owners, tools.property_owners
                )
            },
        ),
        # One name once among a tool's or a collection's properties, and once
        # among a tool's own.
        Index(
            "ix_properties_owner_lower_name",
            "owner",
            "owner_id",
            "own",
            text("lower(name)"),
            unique=True,
            postgresql_where=text("owner IS NOT NULL"),
        ),
        # A property is in an initiative, a community's own tool holding none;
        # a plug-in's field and a form's question are in none.
        CheckConstraint(
            "(install_id IS NULL AND form_version_id IS NULL)"
            " = (initiative_id IS NOT NULL)"
            " AND (install_id IS NULL) = (key IS NULL)",
            name="ck_properties_plugin",
        ),
        CheckConstraint(
            f"install_id IS NOT NULL OR type::text NOT IN ({_PLUGIN_ONLY})",
            name="ck_properties_plugin_types",
        ),
    )

    id: int | None = Field(default=None, primary_key=True)
    initiative_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("initiatives.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    #: The kind of the tool, or ``collection``, whose property this is.
    owner: str | None = Field(
        default=None, sa_column=Column(String(length=64), nullable=True)
    )
    owner_id: int | None = Field(default=None, sa_column=Column(Integer, nullable=True))
    #: The owner's own: its one value is on the tool itself, not on the items
    #: inside it.
    own: bool = Field(
        default=False,
        sa_column=Column(Boolean, nullable=False, server_default=text("false")),
    )
    install_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("guild_plugins.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    form_version_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("form_versions.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    #: A plug-in's property key, unique per install.
    key: str | None = Field(
        default=None, sa_column=Column(String(length=64), nullable=True)
    )
    #: A plug-in's list field: several values, each named by its ``ref``.
    list: bool = Field(
        default=False,
        sa_column=Column(Boolean, nullable=False, server_default=text("false")),
    )
    #: The item kinds a plug-in's pinned manifest declares the key as a field
    #: on: whoever can read an item of one of them reads its value there.
    shown_on: builtins.list[str] = Field(
        default_factory=builtins.list,
        sa_column=Column(
            ARRAY(String(length=32)), nullable=False, server_default=text("'{}'")
        ),
    )
    name: str = Field(
        sa_column=Column(String(length=100), nullable=False),
    )
    type: PropertyType = Field(
        sa_column=Column(
            SQLEnum(
                PropertyType,
                name="property_type",
                create_type=False,
                values_callable=lambda e: [item.value for item in e],
            ),
            nullable=False,
        ),
    )
    # NUMERIC(20, 10) on the DB side; ``asdecimal=False`` keeps the Python
    # value a plain ``float`` so downstream serializers (Pydantic/Orval) don't
    # have to juggle Decimal. Exact representation in Postgres avoids float
    # precision rounding when drag-reorder sets midpoint positions.
    position: float = Field(
        default=0.0,
        sa_column=Column(
            Numeric(20, 10, asdecimal=False), nullable=False, server_default="0"
        ),
    )
    color: str | None = Field(
        default=None,
        sa_column=Column(String(length=9), nullable=True),
    )
    options: builtins.list[dict] | None = Field(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )
    #: The ISO 4217 code a ``currency`` definition's amounts are in; None for
    #: every other type.
    currency: str | None = Field(
        default=None, sa_column=Column(String(length=3), nullable=True)
    )
    #: A ``counter`` definition's ``{step, min, max, initial, look}``
    #: (``CounterSettings``); None for every other type.
    counter: dict | None = Field(
        default=None, sa_column=Column(JSONB(none_as_null=True), nullable=True)
    )
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )

    initiative: Optional["Initiative"] = Relationship()


def _target_check(kinds: Iterable[str]) -> str:
    """A value is on a tool, a kind inside one, or an install."""
    return f"entity_type IN ({listed((*kinds, INSTALL_PROPERTY_KIND))})"


#: The longest ``ref`` a plug-in list's element is named by.
REF_LENGTH = 255

#: The typed columns a value is stored in, one per kind of value.
VALUE_COLUMNS: tuple[str, ...] = (
    "value_text",
    "value_number",
    "value_boolean",
    "value_date",
    "value_datetime",
    "value_user_id",
    "value_file_id",
    "value_json",
)

#: The columns a filter compares, each indexed by definition.
_FILTERED_COLUMNS: tuple[str, ...] = (
    "value_text",
    "value_number",
    "value_date",
    "value_datetime",
    "value_user_id",
)


class TypedValues(SQLModel):
    """The typed columns a value is kept in, one per kind of value, which a
    field's and a tag's values both take: the same types keep the same value
    in the same column (:data:`VALUE_COLUMNS`). Declared without
    ``sa_column`` so each table builds its own. A file's, which carries a
    foreign key named after its table, each table declares itself."""

    value_text: str | None = Field(default=None, sa_type=Text, nullable=True)
    value_number: Decimal | None = Field(default=None, sa_type=Numeric, nullable=True)
    value_boolean: bool | None = Field(default=None, sa_type=Boolean, nullable=True)
    value_date: date | None = Field(default=None, sa_type=Date, nullable=True)
    value_datetime: datetime | None = Field(
        default=None, sa_type=DateTime(timezone=True), nullable=True
    )
    value_user_id: int | None = Field(default=None, nullable=True)
    value_json: Any | None = Field(default=None, sa_type=JSONB, nullable=True)


class PropertyValue(TypedValues, table=True):
    """One definition's value on one thing.

    The thing is named by ``(entity_type, entity_id)``, where ``entity_type`` is
    one of ``PROPERTY_TARGETS`` (every tool and sub-tool), or ``plugin`` for an
    install's values on itself, named by its id. There is no foreign key to
    the thing: removing it removes its values explicitly (the purge, a move
    across initiatives) rather than by cascade. ``property_id`` names the
    definition, whoever owns it, and a value goes with it.

    The value is in the typed column its definition's type keeps it in. A
    file field's names its file by a foreign key, so purging the file empties
    the field. A signature's signer is in ``value_user_id``, when they signed
    in ``value_datetime`` and the name they typed in ``value_text``. A link or
    a badge is kept whole in ``value_json`` and its words, which a
    filter compares, in ``value_text``. A plug-in's list field holds a value
    per element, each named by its ``ref``; every other value's ``ref`` is
    ``''``. ``state`` is the facets a plug-in's value is in, by facet id.

    Who may read or write a value is what may be asked of the thing, through
    ``entity_access``, and then what its definition's owner adds: a
    collection's are read by whoever sees the collection and written by
    whoever may change it; a tool's are on the items inside it; a plug-in's are
    written by its install alone, and read by others only where its manifest
    shows them (``app.db.initiative_rls``).
    """

    __tablename__ = "property_values"
    __allow_unmapped__ = True
    model_config = ConfigDict(arbitrary_types_allowed=True)
    __table_args__ = (
        CheckConstraint(
            _target_check(PROPERTY_TARGETS),
            name="ck_property_values_entity_type",
            info={FROM_REGISTRY: lambda tools: _target_check(tools.content_kinds)},
        ),
        *(
            Index(
                f"ix_property_values_{column}",
                "property_id",
                column,
                postgresql_where=text(f"{column} IS NOT NULL"),
            )
            for column in _FILTERED_COLUMNS
        ),
        Index(
            "ix_property_values_value_json",
            "value_json",
            postgresql_using="gin",
            postgresql_ops={"value_json": "jsonb_path_ops"},
            postgresql_where=text("value_json IS NOT NULL"),
        ),
        Index(
            "ix_property_values_value_file_id",
            "value_file_id",
            postgresql_where=text("value_file_id IS NOT NULL"),
        ),
        Index(
            "ix_property_values_ref",
            "property_id",
            "ref",
            postgresql_where=text("ref <> ''"),
        ),
    )

    entity_type: str = Field(sa_column=Column(String(32), primary_key=True))
    entity_id: int = Field(sa_column=Column(Integer, primary_key=True))
    property_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("properties.id", ondelete="CASCADE"),
            primary_key=True,
            index=True,
        ),
    )
    #: Which element of a plug-in list's value the row holds; ``''`` for any
    #: other value.
    ref: str = Field(
        default="",
        sa_column=Column(
            String(REF_LENGTH), primary_key=True, server_default=text("''")
        ),
    )
    #: A file field's file. Purging the file empties it.
    value_file_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey(
                "files.id",
                ondelete="SET NULL",
                name="fk_property_values_value_file_id",
            ),
            nullable=True,
        ),
    )
    state: dict | None = Field(default=None, sa_type=JSONB, nullable=True)
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        sa_type=DateTime(timezone=True),
        nullable=False,
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        sa_type=DateTime(timezone=True),
        nullable=False,
    )

    definition: PropertyDefinition | None = Relationship()
    value_file: Optional["File"] = Relationship(
        sa_relationship_kwargs={"viewonly": True},
    )
    value_user: Optional["MemberProfile"] = Relationship(
        sa_relationship_kwargs={
            "primaryjoin": "foreign(PropertyValue.value_user_id) == MemberProfile.id",
            "viewonly": True,
        },
    )
