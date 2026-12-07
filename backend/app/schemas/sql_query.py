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

    #: The statement. Bounded so that reading it is bounded: everything this
    #: surface accepts fits comfortably, and a payload past it is not a query
    #: anybody wrote by hand.
    sql: str = Field(min_length=1, max_length=20_000)
    #: Which initiative the answer is about. A statement names datasets, not a
    #: scope, so a surface that belongs to one initiative says so and the rows
    #: come back narrowed to it. Omitted means the whole guild the reader
    #: reaches.
    initiative_id: int | None = Field(default=None, gt=0)
    #: What the widget the statement is being written for sits on, as a
    #: reference: ``dashboard:7``, ``file:12``. A statement that reads a
    #: plug-in is run only for somebody who may change it, and in its
    #: initiative, as the widget's preview is.
    subject: str | None = Field(default=None, min_length=1, max_length=200)
    #: What the dashboard's controls show, so a preview reads what its tile
    #: does. A word with no control to follow reads as it would without one.
    controls: ControlPicks | None = None


class QueryColumnDescription(SanitizedBaseModel):
    """One output column, as the database describes it before running."""

    name: str
    #: The same vocabulary the field registry uses, so a client reading a
    #: query's shape and a client reading a dataset's fields read one thing.
    type: FieldType
    #: For a date rounded with ``date_trunc``, the unit it is rounded to —
    #: ``day``, ``week``, ``month``, ``quarter`` or ``year``. A chart labels
    #: its points by this rather than by guessing from the dates.
    grain: str | None = None
    #: A SQL DATE is a calendar label, encoded at UTC midnight rather than a
    #: timestamp to convert into the viewer's timezone.
    date_only: bool = False


class QuerySheetDescription(SanitizedBaseModel):
    """A range a statement reads with ``sheet()``, as the file holds it now."""

    #: The name the statement reads it under.
    alias: str
    #: The workbook's visible sheets, for picking one.
    sheets: list[str]
    #: Its columns, described as a dataset's fields are.
    fields: list[FieldDescription]


class QueryPluginDescription(SanitizedBaseModel):
    """A plug-in's endpoint a statement reads with ``plugin()``, as the
    install's pinned definition declares it."""

    #: The name the statement reads it under.
    alias: str
    #: Its columns, described as a dataset's fields are.
    fields: list[FieldDescription]


class QueryShapeResponse(SanitizedBaseModel):
    """What a statement would return, without returning it."""

    columns: list[QueryColumnDescription]
    #: The datasets the statement reads.
    relations: list[str]
    #: The ranges of spreadsheets it reads.
    sheets: list[QuerySheetDescription] = []
    #: The plug-in endpoints it reads.
    plugins: list[QueryPluginDescription] = []


class QueryResponse(SanitizedBaseModel):
    """What the statement returned."""

    #: The output columns, in order, named and typed. Names are not necessarily
    #: distinct; the statement is prepared to run either way, so saying what it
    #: returns costs nothing extra here.
    columns: list[QueryColumnDescription]
    #: One list per row, positional against ``columns``.
    rows: list[list[Any]]
    #: Whether there were more rows than one query returns.
    truncated: bool
    #: The datasets the statement read.
    relations: list[str]


class QueryColumnSpec(SanitizedBaseModel):
    """One thing a built query returns."""

    field: str = Field(min_length=1, max_length=100)
    #: Reduce the column across the group rather than returning it as it is:
    #: ``count``, ``count_distinct`` (its different values), ``sum``, ``avg``,
    #: ``min`` or ``max``.
    aggregate: str | None = Field(default=None, max_length=20)
    #: Round a date down before grouping by it.
    bucket: str | None = Field(default=None, max_length=20)
    alias: str | None = Field(default=None, max_length=100)
    #: Add a count or a total up along the grouping: a running total.
    running: bool = False


class QueryConditionSpec(SanitizedBaseModel):
    """One comparison, in the vocabulary the filter DSL already uses."""

    field: str = Field(min_length=1, max_length=100)
    op: FilterOp = FilterOp.eq
    value: Any = None
    #: The same comparison, answered the other way.
    negate: bool = False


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

    #: The spreadsheet's id.
    file: int = Field(gt=0)
    #: The range in A1 notation, its sheet before the last ``!``. Omitted
    #: reads the first visible sheet's filled area.
    range: str | None = Field(default=None, min_length=1, max_length=200)


class QueryPluginSpec(SanitizedBaseModel):
    """A plug-in's read endpoint a built query reads."""

    #: The plug-in's public id, ``<publisher>.<slug>``.
    plugin: str = Field(min_length=1, max_length=100)
    #: The endpoint's name after the plug-in's prefix.
    endpoint: str = Field(min_length=1, max_length=100)
    #: Its parameters by name: a value, or a list of them.
    params: dict[str, str | int | bool | list[str | int | bool]] = Field(
        default_factory=dict, max_length=12
    )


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
    # As many as there are columns: what a statement is grouped by is drawn
    # from what it shows.
    group_by: list[str] = Field(default_factory=list, max_length=20)
    #: What each group's counts and totals must be: conditions naming a counted
    #: or totalled column by the name the statement gives it.
    having: list[QueryFilterNode] = Field(default_factory=list, max_length=20)
    order_by: QuerySortSpec | None = None
    limit: int | None = Field(default=None, gt=0, le=10_000)
    #: Which initiative the answer is about. A statement names datasets, not a
    #: scope, so a surface that belongs to one initiative says so and the rows
    #: come back narrowed to it. Omitted means the whole guild the reader
    #: reaches.
    initiative_id: int | None = Field(default=None, gt=0)


class QueryVocabulary(SanitizedBaseModel):
    """The words a statement may contain, beside the fields of a dataset.

    A statement is checked against an allow-list, so what may be written is a
    closed set and a client that has to help somebody write one needs to know
    it. Served rather than restated on the client, so the surface cannot offer
    a name the validator would refuse — nor stop offering one it accepts.
    """

    #: The relations a statement may name. The registry's own datasets.
    datasets: list[str]
    #: The functions it may call, spelled as they are written.
    functions: list[str]
    #: The names that are not columns and are resolved from the request rather
    #: than from the statement. ``me`` is the reader, so a saved statement that
    #: uses it answers per person without holding anybody's id.
    tokens: list[str] = []


class QueryBuildResponse(SanitizedBaseModel):
    """The statement, and what it would return."""

    sql: str
    columns: list[QueryColumnDescription]
    #: What the description calls each column, in order: the name its sort,
    #: grouping and group conditions name it by.
    names: list[str] = []
    relations: list[str]
    #: The range it reads, when it reads one.
    sheets: list[QuerySheetDescription] = []
    #: The plug-in endpoint it reads, when it reads one.
    plugins: list[QueryPluginDescription] = []


class QueryFollowWidget(SanitizedBaseModel):
    """One widget's statement, as written or as the builder saved it."""

    id: str = Field(min_length=1, max_length=100)
    sql: str | None = Field(default=None, min_length=1, max_length=20_000)
    #: What the builder saved, for a statement made in it.
    spec: QueryBuildRequest | None = None
    #: Rewrite it to follow the control by ``column``, or by nothing when
    #: that is null. Left false, only what it could follow is answered.
    rewrite: bool = False
    column: str | None = Field(default=None, max_length=200)


class QueryFollowRequest(SanitizedBaseModel):
    """One of a dashboard's controls, and its widgets' statements."""

    #: ``dates`` (the Date range), ``grain`` (the Date grouping) or
    #: ``filter:<key>`` (the Filter of that kind).
    control: str = Field(min_length=1, max_length=120)
    #: What a statement that stops following the Date grouping is grouped by.
    unit: DateBucket = DateBucket.week
    widgets: list[QueryFollowWidget] = Field(max_length=50)


class QueryFollowCandidate(SanitizedBaseModel):
    """A column a statement could follow a control by."""

    #: As the statement names it: ``t.completed_at``, or the field alone in a
    #: statement made in the builder.
    column: str
    dataset: str
    field: str


class QueryFollowAnswer(SanitizedBaseModel):
    """What one statement could follow the control by, what it follows it by
    now, and, when asked, the statement following it as chosen."""

    candidates: list[QueryFollowCandidate] = []
    column: str | None = None
    #: The date it rounds with ``date_trunc``: what it would start on.
    suggested: str | None = None
    sql: str | None = None
    #: What the builder saves for it, as a binding stores it: a
    #: :class:`QueryBuildRequest`, left untyped so the request's schema stays
    #: one shape for both directions.
    spec: dict[str, Any] | None = None
    #: The code a statement that cannot be read was refused with.
    error: str | None = None


class QueryFollowResponse(SanitizedBaseModel):
    """Each widget's answer, by its id."""

    widgets: dict[str, QueryFollowAnswer]
