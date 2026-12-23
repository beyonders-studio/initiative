"""What the field registry tells a client.

A description, never a resolver: what a field compiles to is the server's, and
what it is called, what it holds, and what picks it are the client's. Nothing
here is tenant data — the same answer for every guild on a deployment — so it is
served off the platform path rather than a guild one.

Every field is typed as the enum it actually is, so the generated client gets
real unions rather than bare strings and a client cannot name a control or an
operator this build does not have.
"""

from typing import Any

from app.schemas.base import SanitizedBaseModel
from app.schemas.query import FilterOp
from app.services.fields.spec import ControlKind, FieldType


class FieldDescription(SanitizedBaseModel):
    """One field a client may offer for filtering."""

    name: str
    """The name a stored condition uses."""
    type: FieldType
    """What the value is, for comparison and formatting."""
    kind: ControlKind
    """Which control picks a value, such as a member, date or tag picker."""
    ops: list[FilterOp]
    """The operators a condition on this field takes."""
    multiple: bool
    """Whether the control picks several values at once."""
    sortable: bool
    """Whether a list may be ordered by this field."""
    options: list[str] = []
    """The values this field accepts, when it accepts a fixed set. Empty for one whose
    values have to be looked up."""
    filter_key: str | None = None
    """Which dashboard Filter a statement on this field may follow, by the key its picks
    are sent under; empty for a field no Filter picks."""


class RelationDescription(SanitizedBaseModel):
    """Another dataset this one can be read alongside.

    What a client needs to offer a related field is the name to prefix it with
    and the dataset to read that field's own description from — the hops in
    between are the server's business, and a client that knew them could write
    a join the server did not declare.
    """

    name: str
    """What a column of it is prefixed with: ``assignee.display_name``."""
    dataset: str
    """The dataset it arrives at, whose fields describe what may be named."""


class DefaultFilter(SanitizedBaseModel):
    """One condition a new statement about this dataset starts with.

    Shaped as the builder's own condition so a client seeds its filter rows
    with it rather than translating: what comes back is an ordinary filter,
    shown like every other and removed the same way.
    """

    field: str
    """The field it compares."""
    op: FilterOp
    """How it compares."""
    value: Any = None
    """What it compares with."""


class GroupingDescription(SanitizedBaseModel):
    """A field a list of the dataset can be grouped by."""

    name: str
    kind: str
    """What the field holds: a date, a person, an option."""
    bucket: bool = False
    """Whether it groups by a bucket of the calendar, which the grouping names."""


class FieldCatalogResponse(SanitizedBaseModel):
    """Every field a dataset offers, in the order a client lists them."""

    dataset: str
    """The dataset described."""
    fields: list[FieldDescription]
    """Its fields."""
    relations: list[RelationDescription] = []
    """What else it can be read alongside; each is described by its own dataset."""
    default_filters: list[DefaultFilter] = []
    """What a new statement leaves out until its author says otherwise: archived rows
    and templates. They arrive as ordinary conditions, so removing one brings those rows
    back."""
    groupings: list[GroupingDescription] = []
    """The fields a list of it can be grouped by, beside the custom properties that
    group (``property:<id>``)."""
