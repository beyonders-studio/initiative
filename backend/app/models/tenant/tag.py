import builtins
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Optional

from pydantic import ConfigDict
from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Enum as SQLEnum
from sqlmodel import Field, Relationship, SQLModel

from app.core.tools import TAG_TARGETS
from app.db.registry_checks import FROM_REGISTRY, listed
from app.models.tenant._mixins import CreatedByMixin, HoldMixin, SoftDeleteMixin
from app.models.tenant.metadata import PLUGIN_ONLY_TYPES, MetadataType, TypedValues

if TYPE_CHECKING:  # pragma: no cover
    from app.models.platform.user_profile_view import MemberProfile
    from app.models.tenant.file import File

_PLUGIN_ONLY = ", ".join(f"'{kind.value}'" for kind in sorted(PLUGIN_ONLY_TYPES))


class Tag(HoldMixin, CreatedByMixin, SoftDeleteMixin, table=True):
    """A tag: context that reaches every tool and item of its place.

    Its place is the community, or the initiative ``initiative_id`` names. A
    tag with no ``type`` is carried or not; one with a ``type`` holds a value
    of that type on each thing that carries it, taken as a field of the same
    type takes it (``options``, ``currency`` and ``counter`` as a field's).
    Its name is unique within its place, whatever its case, trashed tags left
    out. The "/" in a name nests it where tags are listed, and nothing else.
    """

    __tablename__ = "tags"
    __allow_unmapped__ = True
    model_config = ConfigDict(arbitrary_types_allowed=True)
    __table_args__ = (
        Index(
            "ix_tags_name_unique",
            text("COALESCE(initiative_id, 0)"),
            text("lower((name)::text)"),
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        CheckConstraint(
            "(type IS NOT DISTINCT FROM 'currency') = (currency IS NOT NULL)",
            name="ck_tags_currency",
        ),
        CheckConstraint(
            "(type IS NOT DISTINCT FROM 'counter') = (counter IS NOT NULL)",
            name="ck_tags_counter",
        ),
        CheckConstraint(f"type::text NOT IN ({_PLUGIN_ONLY})", name="ck_tags_types"),
    )

    id: int | None = Field(default=None, primary_key=True)
    #: The initiative whose tag it is; none for the community's.
    initiative_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("initiatives.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    name: str = Field(
        sa_column=Column(String(length=100), nullable=False),
    )
    color: str = Field(
        default="#6366F1",
        sa_column=Column(String(length=9), nullable=False, server_default="#6366F1"),
    )
    #: What its value is; none for a tag that holds no value.
    type: MetadataType | None = Field(
        default=None,
        sa_column=Column(
            SQLEnum(
                MetadataType,
                name="metadata_type",
                create_type=False,
                values_callable=lambda e: [item.value for item in e],
            ),
            nullable=True,
        ),
    )
    position: float = Field(
        default=0.0,
        sa_column=Column(
            Numeric(20, 10, asdecimal=False), nullable=False, server_default="0"
        ),
    )
    options: builtins.list[dict] | None = Field(
        default=None, sa_column=Column(JSONB, nullable=True)
    )
    #: The ISO 4217 code a ``currency`` tag's amounts are in.
    currency: str | None = Field(
        default=None, sa_column=Column(String(length=3), nullable=True)
    )
    #: A ``counter`` tag's ``{step, min, max, initial, look}``.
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


def _target_check(kinds: tuple[str, ...]) -> str:
    return f"entity_type IN ({listed(kinds)})"


#: The columns a filter compares, each indexed by tag.
_FILTERED_COLUMNS: tuple[str, ...] = (
    "value_text",
    "value_number",
    "value_date",
    "value_datetime",
    "value_user_id",
)


class TagValue(TypedValues, table=True):
    """One tag on one thing, and its value there.

    The thing is named by ``(entity_type, entity_id)``, one of
    ``TAG_TARGETS``, with no foreign key: removing it removes its tags
    explicitly (the purge, a move out of the tag's initiative). The value is
    in the typed column the tag's type keeps it in, as a field's is; a tag
    with no type is ``value_boolean = true``. ``initiative_id`` is the
    thing's initiative, kept with the row so that whether a reader sees any
    thing a tag is on is asked of their own initiatives first.
    """

    __tablename__ = "tag_values"
    __allow_unmapped__ = True
    model_config = ConfigDict(arbitrary_types_allowed=True)
    __table_args__ = (
        CheckConstraint(
            _target_check(TAG_TARGETS),
            name="ck_tag_values_entity_type",
            info={FROM_REGISTRY: lambda tools: _target_check(tools.content_kinds)},
        ),
        *(
            Index(
                f"ix_tag_values_{column}",
                "tag_id",
                column,
                postgresql_where=text(f"{column} IS NOT NULL"),
            )
            for column in _FILTERED_COLUMNS
        ),
        Index(
            "ix_tag_values_value_json",
            "value_json",
            postgresql_using="gin",
            postgresql_ops={"value_json": "jsonb_path_ops"},
            postgresql_where=text("value_json IS NOT NULL"),
        ),
        Index(
            "ix_tag_values_value_file_id",
            "value_file_id",
            postgresql_where=text("value_file_id IS NOT NULL"),
        ),
        Index("ix_tag_values_tag_initiative", "tag_id", "initiative_id"),
    )

    entity_type: str = Field(sa_column=Column(String(32), primary_key=True))
    entity_id: int = Field(sa_column=Column(Integer, primary_key=True))
    tag_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("tags.id", ondelete="CASCADE"),
            primary_key=True,
        ),
    )
    initiative_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer, ForeignKey("initiatives.id", ondelete="CASCADE"), nullable=True
        ),
    )
    #: A file tag's file. Purging the file empties it.
    value_file_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey(
                "files.id", ondelete="SET NULL", name="fk_tag_values_value_file_id"
            ),
            nullable=True,
        ),
    )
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

    tag: Tag | None = Relationship()
    value_file: Optional["File"] = Relationship(
        sa_relationship_kwargs={"viewonly": True},
    )
    value_user: Optional["MemberProfile"] = Relationship(
        sa_relationship_kwargs={
            "primaryjoin": "foreign(TagValue.value_user_id) == MemberProfile.id",
            "viewonly": True,
        },
    )


class TagUse(SQLModel, table=True):
    """How many things a tag is on, kept by the triggers on ``tag_values``
    and written by them alone (``guild_ddl._TAGS_SECTION``). A tag on nothing
    has no row, and is read by whoever reaches its place."""

    __tablename__ = "tag_uses"

    tag_id: int = Field(
        sa_column=Column(
            Integer, ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True
        ),
    )
    uses: int = Field(sa_column=Column(Integer, nullable=False))
