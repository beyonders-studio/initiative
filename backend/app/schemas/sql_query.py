"""What a reader sends the query surface, and what comes back.

Rows are positional against ``columns`` rather than keyed by name, because a
query may name two columns the same thing — ``SELECT t.id, p.id`` is legal and
gives both the name ``id``. A mapping would keep one of the two.
"""

from typing import Annotated, Any, Literal

from pydantic import Field

from app.schemas.base import SanitizedBaseModel
from app.schemas.field_catalog import FieldDescription
from app.schemas.query import DateBucket, FilterOp
from app.services.fields.spec import FieldType

#: The longest one Filter's pick is spelled: a key and its values.
_MAX_FILTER_PICK_LENGTH = 4_000


class ControlPicks(SanitizedBaseModel):
    """What a reader picked in a dashboard's controls, spelled as the address
    bar spells it (:mod:`app.services.query.controls`): ``range=last-7-days``,
    ``compare=previous-year``, ``grain=month``, ``filter=project:12,14``. Left
    out, the dashboard's starting values answer and every Filter is at All."""

    range: str | None = Field(default=None, max_length=40)
    compare: str | None = Field(default=None, max_length=40)
    grain: DateBucket | None = None
    filter: list[Annotated[str, Field(max_length=_MAX_FILTER_PICK_LENGTH)]] = Field(
        default_factory=list, max_length=20
    )


class QueryRequest(SanitizedBaseModel):
    """One statement to read."""

    sql: str = Field(min_length=1, max_length=20_000)
    """The statement."""
    initiative_id: int | None = Field(default=None, gt=0)
    """The initiative whose rows it reads. Omitted, the whole community the reader
    reaches."""
    subject: str | None = Field(default=None, min_length=1, max_length=200)
    """What the widget the statement is for sits on, as a reference such as
    ``dashboard:7`` or ``file:12``. A statement that reads a plug-in runs only for
    somebody who may change it."""
    controls: ControlPicks | None = None
    """What the dashboard's controls are set to, for a statement that follows them."""


class QueryColumnDescription(SanitizedBaseModel):
    """One output column, as the database describes it before running."""

    name: str
    type: FieldType
    """What the column holds, in the words a dataset's fields use."""
    grain: str | None = None
    """For a date rounded with ``date_trunc``, the unit it is rounded to: ``day``,
    ``week``, ``month``, ``quarter`` or ``year``."""
    date_only: bool = False
    """Whether it is a whole day, sent as midnight UTC, rather than a time to convert to
    the reader's zone."""


class QuerySheetDescription(SanitizedBaseModel):
    """A range a statement reads with ``sheet()``, as the file holds it now."""

    alias: str
    """The name the statement reads it under."""
    sheets: list[str]
    """The workbook's visible sheets, for picking one."""
    fields: list[FieldDescription]
    """Its columns, described as a dataset's fields are."""


class QueryPluginDescription(SanitizedBaseModel):
    """A plug-in's endpoint a statement reads with ``plugin()``, as the
    install's pinned definition declares it."""

    alias: str
    """The name the statement reads it under."""
    fields: list[FieldDescription]
    """Its columns, described as a dataset's fields are."""


class QueryShapeResponse(SanitizedBaseModel):
    """What a statement would return, without returning it."""

    columns: list[QueryColumnDescription]
    relations: list[str]
    """The datasets the statement reads."""
    sheets: list[QuerySheetDescription] = []
    """The ranges of spreadsheets it reads."""
    plugins: list[QueryPluginDescription] = []
    """The plug-in endpoints it reads."""


class QueryResponse(SanitizedBaseModel):
    """What the statement returned."""

    columns: list[QueryColumnDescription]
    """The columns, in order, named and typed. Two may have the same name."""
    rows: list[list[Any]]
    """One list per row, in the order of ``columns``."""
    truncated: bool
    """Whether there were more rows than one query returns."""
    relations: list[str]
    """The datasets the statement read."""


class QueryColumnSpec(SanitizedBaseModel):
    """One thing a built query returns."""

    field: str = Field(min_length=1, max_length=100)
    aggregate: str | None = Field(default=None, max_length=20)
    """Reduce the column across the group rather than returning it as it is: ``count``,
    ``count_distinct`` (its different values), ``sum``, ``avg``, ``min`` or ``max``."""
    bucket: str | None = Field(default=None, max_length=20)
    """Round a date down before grouping by it."""
    alias: str | None = Field(default=None, max_length=100)
    running: bool = False
    """Add a count or a total up along the grouping."""


class QueryConditionSpec(SanitizedBaseModel):
    """One comparison, in the vocabulary the filter DSL already uses."""

    field: str = Field(min_length=1, max_length=100)
    op: FilterOp = FilterOp.eq
    value: Any = None
    negate: bool = False
    """Match the rows this condition leaves out instead."""


class QueryFilterGroupSpec(SanitizedBaseModel):
    """Comparisons held together by one word.

    ``conditions`` is required rather than defaulted, so a comparison cannot
    read as an empty group: the two shapes are told apart by which key they
    carry.
    """

    logic: Literal["and", "or"] = "and"
    conditions: list[QueryFilterNode] = Field(max_length=20)


#: One line of a filter: a comparison, or a bracket around more of them. The
#: group comes first so a bracket is read as one.
QueryFilterNode = QueryFilterGroupSpec | QueryConditionSpec

QueryFilterGroupSpec.model_rebuild()


class QuerySortSpec(SanitizedBaseModel):
    field: str = Field(min_length=1, max_length=100)
    descending: bool = False


class QuerySheetSpec(SanitizedBaseModel):
    """A range of a spreadsheet a built query reads."""

    file: int = Field(gt=0)
    """The spreadsheet's id."""
    range: str | None = Field(default=None, min_length=1, max_length=200)
    """The range in A1 notation, its sheet before the last ``!``. Omitted reads the
    first visible sheet's filled area."""


class QueryPluginSpec(SanitizedBaseModel):
    """A plug-in's read endpoint a built query reads."""

    plugin: str = Field(min_length=1, max_length=100)
    """The plug-in's public id, ``<publisher>.<slug>``."""
    endpoint: str = Field(min_length=1, max_length=100)
    """The endpoint's name after the plug-in's prefix."""
    params: dict[str, str | int | bool | list[str | int | bool]] = Field(
        default_factory=dict, max_length=12
    )
    """Its parameters by name: a value, or a list of them."""


class QueryBuildRequest(SanitizedBaseModel):
    """What somebody clicked, before it is a statement.

    The builder describes; the server writes the SQL. A statement built by
    clicking is therefore always one this surface will run, because it is built
    in the parse tree rather than assembled as text. It reads one dataset, one
    range of a spreadsheet, or one of a plug-in's read endpoints.
    """

    dataset: str | None = Field(default=None, min_length=1, max_length=100)
    sheet: QuerySheetSpec | None = None
    plugin: QueryPluginSpec | None = None
    columns: list[QueryColumnSpec] = Field(min_length=1, max_length=20)
    where: list[QueryFilterNode] = Field(default_factory=list, max_length=20)
    group_by: list[str] = Field(default_factory=list, max_length=20)
    """The columns shown that it is grouped by."""
    having: list[QueryFilterNode] = Field(default_factory=list, max_length=20)
    """What each group's counts and totals must be: conditions naming a counted or
    totalled column by the name the statement gives it."""
    order_by: QuerySortSpec | None = None
    limit: int | None = Field(default=None, gt=0, le=10_000)
    initiative_id: int | None = Field(default=None, gt=0)
    """The initiative whose rows it reads. Omitted, the whole community the reader
    reaches."""


class QueryVocabulary(SanitizedBaseModel):
    """The words a statement may contain, beside the fields of a dataset.

    A statement is checked against an allow-list, so what may be written is a
    closed set and a client that has to help somebody write one needs to know
    it. Served rather than restated on the client, so the surface cannot offer
    a name the validator would refuse — nor stop offering one it accepts.
    """

    datasets: list[str]
    """The datasets a statement may read."""
    functions: list[str]
    """The functions it may call, spelled as they are written."""
    tokens: list[str] = []
    """Names filled in from the request. ``me`` is the reader, so a saved statement that
    uses it answers for each person."""


class QueryBuildResponse(SanitizedBaseModel):
    """The statement, and what it would return."""

    sql: str
    columns: list[QueryColumnDescription]
    names: list[str] = []
    """What the description calls each column, in order: the name its sort, grouping and
    group conditions name it by."""
    relations: list[str]
    sheets: list[QuerySheetDescription] = []
    """The range it reads, when it reads one."""
    plugins: list[QueryPluginDescription] = []
    """The plug-in endpoint it reads, when it reads one."""


class QueryFollowWidget(SanitizedBaseModel):
    """One widget's statement, as written or as the builder saved it."""

    id: str = Field(min_length=1, max_length=100)
    sql: str | None = Field(default=None, min_length=1, max_length=20_000)
    spec: QueryBuildRequest | None = None
    """What the builder saved, for a statement made in it."""
    rewrite: bool = False
    """Rewrite it to follow the control by ``column``, or by nothing when that is null.
    Left false, only what it could follow is answered."""
    column: str | None = Field(default=None, max_length=200)


class QueryFollowRequest(SanitizedBaseModel):
    """One of a dashboard's controls, and its widgets' statements."""

    control: str = Field(min_length=1, max_length=120)
    """``dates`` (the Date range), ``grain`` (the Date grouping) or ``filter:<key>``
    (the Filter of that kind)."""
    unit: DateBucket = DateBucket.week
    """What a statement that stops following the Date grouping is grouped by."""
    widgets: list[QueryFollowWidget] = Field(max_length=50)


class QueryFollowCandidate(SanitizedBaseModel):
    """A column a statement could follow a control by."""

    column: str
    """As the statement names it: ``t.completed_at``, or the field alone in a statement
    made in the builder."""
    dataset: str
    field: str


class QueryFollowAnswer(SanitizedBaseModel):
    """What one statement could follow the control by, what it follows it by
    now, and, when asked, the statement following it as chosen."""

    candidates: list[QueryFollowCandidate] = []
    column: str | None = None
    suggested: str | None = None
    """The date it rounds with ``date_trunc``: what it would start on."""
    sql: str | None = None
    spec: dict[str, Any] | None = None
    """What the builder saves for it: a description ``/query/build`` takes."""
    error: str | None = None
    """The code a statement that cannot be read was refused with."""


class QueryFollowResponse(SanitizedBaseModel):
    """Each widget's answer, by its id."""

    widgets: dict[str, QueryFollowAnswer]
