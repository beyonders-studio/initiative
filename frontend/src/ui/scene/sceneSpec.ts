/**
 * The SceneSpec — the vocabulary every widget draws in.
 *
 * A widget is a module exposing `render(data, config) -> SceneSpec`, evaluated
 * in a QuickJS sandbox (see `runtime/`). Its output is *data describing a
 * picture*, never markup and never a DOM node: our React components map each
 * node onto trusted primitives and escape every string on the way out. That is
 * what makes running an untrusted widget safe — there is no `innerHTML` in the
 * path, no way to name a URL, and no event handler can arrive from a widget.
 *
 * The built-in widgets are written against this same vocabulary and get no
 * privileged path, so it has to be expressive enough for all seven of them
 * before any of them ships. If a built-in needs something the vocabulary can't
 * say, the vocabulary grows and every widget gains it in the same release.
 *
 * Three rules keep it safe to render:
 *
 * 1. **No free-form styling.** Colors are `Tone` names resolved to theme tokens
 *    by the renderer, so a widget can't paint itself invisible on a dark theme
 *    or imitate app chrome.
 * 2. **Text is text.** Strings are length-capped and rendered as children, so
 *    they cannot become elements.
 * 3. **Everything is bounded.** Node count, nesting depth, series points, and
 *    table cells all have caps (below). The sandbox limits what a widget may
 *    *compute*; these limit what it may *emit*, which is the part that crosses
 *    into the render tree.
 */

/** Widget API version. Bumped when the contract changes shape, independently of
 *  the dashboard definition's `schema_version`. A widget declaring a version we
 *  don't support renders a "needs a newer app version" tile. */
export const WIDGET_API_VERSION = 4;

// --- limits ----------------------------------------------------------------
//
// Sized for the widest legitimate scene each primitive produces, not for
// theoretical headroom: a year of daily heatmap cells is ~366, a Gantt over a
// large project is a few hundred bars, a table page is 100 rows.

/** Abuse backstops, not display budgets.
 *
 * Large data is normal on a dashboard — a busy initiative's table or timeline
 * legitimately runs to thousands of entries, and a widget that faithfully
 * renders its binding must never hit these. They exist so a hostile widget
 * module cannot emit an effectively unbounded scene, and they are sized an
 * order of magnitude past real content: reaching one is a malfunctioning
 * widget, which is exactly what the error tile says.
 *
 * The structural limits (nodes, depth) stay tight — they bound composition,
 * which no amount of data grows.
 */
export const SCENE_LIMITS = {
  /** Total nodes in one scene, across all nesting. Leaf collections (rows,
   *  points, cells…) are budgeted by their own caps below, not per item. */
  maxNodes: 200,
  /** `stack` nesting depth. Composition is useful; recursion is not. */
  maxDepth: 4,
  /** Rendered length of any single string (truncated, never rejected). */
  maxTextLength: 200,
  /** Series per `series` node, and points per series. */
  maxSeries: 24,
  maxPoints: 10_000,
  /** Lanes per `timeline` — counted across the whole tree, not per level, and
   *  spans per lane. */
  maxLanes: 2_000,
  maxSpansPerLane: 2_000,
  /** How deeply lanes may nest. A work breakdown is a few levels
   *  (portfolio → project → task → subtask); past that a lane label has no room
   *  left to indent into. */
  maxLaneDepth: 4,
  /** `matrix` cells (a decade of daily activity is ~3,700). */
  maxCells: 10_000,
  /** `table` shape. */
  maxColumns: 32,
  maxRows: 10_000,
  /** `board` shape — columns across, and cards counted across the whole board
   *  rather than per column, since a card costs the same wherever it sits. A
   *  `list` counts its cards against the same cap. */
  maxBoardColumns: 32,
  maxCards: 10_000,
  /** `funnel` stages. */
  maxStages: 32,
  /** `facts`: facts in each of its two groups (a thing's fields, every one of
   *  its properties among them), and the values one fact lists (an event's
   *  whole guest list). */
  maxFacts: 1_000,
  maxFactValues: 10_000,
  /** `rich` text: the characters of its Markdown, or of its editor JSON, and
   *  the editor nodes in it, nested no deeper than `maxRichDepth`. A summary
   *  carries a page of a few hundred kilobytes at most. */
  maxRichLength: 512_000,
  maxRichNodes: 20_000,
  maxRichDepth: 24,
} as const;

// --- vocabulary ------------------------------------------------------------

/** Semantic colors. The renderer maps these to theme tokens, so widgets stay
 *  themable and can't collide with app chrome. `series-N` is the categorical
 *  palette, used when a scene needs several distinguishable colors. */
export const TONES = [
  "accent",
  "positive",
  "negative",
  "warning",
  "neutral",
  "muted",
  "series-1",
  "series-2",
  "series-3",
  "series-4",
  "series-5",
] as const;
export type Tone = (typeof TONES)[number];

/** The categorical palette, in the order the renderer cycles it when a scene
 *  gives several series no tone of their own. Five deep because the theme
 *  defines five chart colors; a sixth series wraps rather than inventing one. */
export const SERIES_TONES: readonly Tone[] = [
  "series-1",
  "series-2",
  "series-3",
  "series-4",
  "series-5",
];

/** How the renderer formats a bare number. Locale resolution is ours, not the
 *  widget's — the sandbox has no locale and no timezone. */
export const NUMBER_FORMATS = [
  "plain",
  "compact",
  "percent",
  "currency",
  "duration",
  "date",
  "date-only",
] as const;
export type NumberFormat = (typeof NUMBER_FORMATS)[number];

export const SERIES_MARKS = ["bar", "line", "area", "pie"] as const;
export type SeriesMark = (typeof SERIES_MARKS)[number];

export const TEXT_VARIANTS = ["heading", "body", "caption"] as const;
export type TextVariant = (typeof TEXT_VARIANTS)[number];

export const STACK_DIRECTIONS = ["row", "column"] as const;
export type StackDirection = (typeof STACK_DIRECTIONS)[number];

// --- nodes -----------------------------------------------------------------

/** One big number with a label — the stat shape. `delta` is drawn as a trend
 *  chip; its sign carries the meaning, and `deltaGood` says which sign is good
 *  (falling cycle time is good, falling revenue is not). */
export interface MetricNode {
  kind: "metric";
  value: number;
  label?: string;
  format?: NumberFormat;
  /** Fraction, not percentage points: 0.12 renders as +12%. */
  delta?: number;
  deltaGood?: "up" | "down";
  caption?: string;
  tone?: Tone;
}

export interface SeriesPoint {
  /** Category label (bar/pie) or axis position (line/area). */
  x: string | number;
  y: number;
  /** What the point is, where it is drawn at another's x: a comparison's own
   *  day, drawn against the current period's. Formatted as x is, and named in
   *  the tooltip beside its value. */
  label?: string | number;
}

export interface Series {
  name?: string;
  points: SeriesPoint[];
  tone?: Tone;
  /** This series is the comparison of `series[comparisonOf]`: the same measure
   *  over other days. It takes that series' color, is drawn dashed as a line or
   *  an area and faint as a bar, and stacks apart from it. Indexes into the
   *  node's `series`. */
  comparisonOf?: number;
}

/** Where a series draws its values on the marks themselves.
 *
 *  Never "every point": a number beside every mark is chaos and goes unread,
 *  which is why there is no such value here. The axis, the legend, and the
 *  table view carry the rest. */
export const SERIES_LABELS = ["none", "extremes", "end"] as const;

/** How far apart the x positions of a time series are, when x is a moment.
 *  The renderer labels each point at that grain ("Mar 2026", "Q1 2026"). */
export const SERIES_TIME_UNITS = ["day", "week", "month", "quarter", "year"] as const;
export type SeriesTimeUnit = (typeof SERIES_TIME_UNITS)[number];
export type SeriesLabels = (typeof SERIES_LABELS)[number];

/** Bars, lines, areas, or slices — the `chart` primitive's shape, and the one
 *  most custom widgets will reach for. */
export interface SeriesNode {
  kind: "series";
  mark: SeriesMark;
  series: Series[];
  stacked?: boolean;
  format?: NumberFormat;
  xLabel?: string;
  yLabel?: string;
  /** The x values are epoch milliseconds, one per this unit — a day, a week,
   *  a month… The renderer formats them, because the sandbox has no locale. */
  xTime?: SeriesTimeUnit;
  showLegend?: boolean;
  /** Direct labels on the marks. Omitted means none. */
  labels?: SeriesLabels;
  /** A horizontal reference line — a goal, a budget, a threshold. Drawn on the
   *  same single axis as the data, because a second scale would let a chart
   *  invent a relationship the numbers do not have. */
  target?: number;
  targetLabel?: string;
  /** Draw everything except this series in the de-emphasis gray. The honest
   *  form when the story is one series and the rest are context — a full
   *  categorical palette buries exactly that. Indexes into `series`. */
  emphasis?: number;
  /** Bars along the y-axis instead of the x, so long category names get room
   *  to be read instead of being turned on their side. */
  horizontal?: boolean;
}

/** How a span is drawn.
 *
 *  - `bar` — ordinary work, a block from start to end.
 *  - `summary` — a rolled-up parent, drawn as a bracket spanning what is nested
 *    under it, so a folded group still reads as "everything below me".
 *  - `milestone` — a dated instant with no duration (a due date with no start,
 *    a launch), drawn as a diamond at `start`.
 */
export const TIMELINE_SPAN_KINDS = ["bar", "summary", "milestone"] as const;
export type TimelineSpanKind = (typeof TIMELINE_SPAN_KINDS)[number];

/** What was originally planned, when the bar shows what actually happened.
 *  Drawn as a thin ghost beneath the bar so the two can be read against each
 *  other — the slip is the offset between them. */
export interface TimelineBaseline {
  start: number;
  end: number;
}

/** A time span on a lane — the Gantt bar. Times are epoch milliseconds; the
 *  renderer owns formatting them, because the sandbox has no timezone. */
export interface TimelineSpan {
  label?: string;
  start: number;
  end: number;
  tone?: Tone;
  /** 0..1, drawn as a fill inside the bar — the share of this span's work that
   *  is finished, not the share of its time that has elapsed. */
  progress?: number;
  kind?: TimelineSpanKind;
  baseline?: TimelineBaseline;
  /** A short read-out drawn beside the bar ("8/20"). Text, so a widget can say
   *  what its own denominator means rather than every renderer guessing. */
  caption?: string;
}

/** A row, and everything grouped under it.
 *
 *  Nesting is what makes a Gantt readable at more than a few dozen rows: a lane
 *  with children folds to a single summary bar, and opens to the work it stands
 *  for. Depth is capped by `maxLaneDepth`, and the total lane count by
 *  `maxLanes` across the whole tree. */
export interface TimelineLane {
  label?: string;
  spans: TimelineSpan[];
  children?: TimelineLane[];
  /** Whether the lane starts folded. Only a starting state — which lanes are
   *  open afterwards belongs to the viewer, not to the widget. */
  collapsed?: boolean;
  /** Read-out beside the label — a count, a percentage, an owner. */
  caption?: string;
  tone?: Tone;
}

export interface TimelineNode {
  kind: "timeline";
  lanes: TimelineLane[];
  /** Explicit window; omitted means "fit the spans". */
  start?: number;
  end?: number;
  /** Tick density hint. The renderer may coarsen it to fit the tile. */
  scale?: "day" | "week" | "month" | "quarter" | "year";
  /** The instant to mark with the "today" line, as the widget saw it.
   *
   *  Carried on the scene rather than read from the renderer's own clock so a
   *  preview over frozen sample rows keeps a frozen marker: the host hands the
   *  sandbox the minute it should treat as now, and this is that same minute
   *  arriving back. Omitted means "draw no marker". */
  now?: number;
}

export interface FunnelStage {
  label: string;
  value: number;
  tone?: Tone;
}

export interface FunnelNode {
  kind: "funnel";
  stages: FunnelStage[];
  format?: NumberFormat;
}

export interface ProgressNode {
  kind: "progress";
  value: number;
  min?: number;
  max?: number;
  label?: string;
  caption?: string;
  tone?: Tone;
  format?: NumberFormat;
  /** A goal marked on the track, so "where we are" reads against "where we
   *  said we would be" rather than against the bar's own end. */
  target?: number;
}

/** A cell in a 2-D grid. `x`/`y` are integer grid coordinates — the widget has
 *  already decided the layout (e.g. week column, weekday row); the renderer
 *  just paints. `value` drives intensity within [0, max]. */
export interface MatrixCell {
  x: number;
  y: number;
  value: number;
  label?: string;
}

export interface MatrixNode {
  kind: "matrix";
  cells: MatrixCell[];
  /** Intensity ceiling. Omitted means "use the largest cell". */
  max?: number;
  xLabels?: string[];
  yLabels?: string[];
  tone?: Tone;
}

export interface TableColumn {
  key: string;
  label?: string;
  align?: "start" | "end";
  format?: NumberFormat;
  /** Its cells name their row, as a field's name does beside its value. A
   *  table with one is a record, read whole, so its cells wrap rather than
   *  clip. */
  header?: boolean;
}

/** A cell that carries a state as well as a value — an overdue date in the
 *  negative tone, a finished count in the positive one.
 *
 *  Still a scalar plus a `Tone` name: the tone resolves to a theme token like
 *  every other, so a table cannot paint itself an arbitrary color. */
export interface TonedCell {
  value: string | number | boolean | null;
  tone?: Tone;
  /** How this cell's number reads, where its column's format does not say:
   *  a table whose rows are each a different kind of value. */
  format?: NumberFormat;
}

/** Cells are scalars, optionally toned. A cell cannot be a node, so a table can
 *  never become a nesting vector. */
export type TableCell = string | number | boolean | null | TonedCell;

/** A table whose every column's label is `""` draws no header row. */
export interface TableNode {
  kind: "table";
  columns: TableColumn[];
  rows: Record<string, TableCell>[];
}

/** An Initiative item a scene names: its community, its kind and its id. A
 *  reference rather than an address, so a scene still names no URL: the host
 *  turns it into one of its own pages, where the item's own access applies. */
export interface ItemRef {
  community_id: number;
  kind: string;
  id: number;
  /** A heading on the item's page to open it at. */
  anchor?: string;
}

/** One card on a board — a work item reduced to what a column can show.
 *
 *  `date` is epoch milliseconds and the renderer formats it, like every other
 *  timestamp here; `tone` colours the card's edge, which is how an overdue card
 *  reads as late without the widget naming a colour. */
export interface BoardCard {
  title: string;
  /** Short labels under the title — an assignee, a tag, a priority. */
  chips?: string[];
  /** A date to show on the card. */
  date?: number;
  /** A calendar day encoded at UTC midnight, rather than a viewer-local instant. */
  date_only?: boolean;
  /** 0..1, drawn as a hairline across the card's foot — the share of this
   *  card's own checklist that is finished. */
  progress?: number;
  /** A short read-out at the card's right ("3/8"). Text, so a widget says what
   *  its own denominator means rather than every renderer guessing. */
  caption?: string;
  tone?: Tone;
  /** The item the card stands for, which opening the card shows. */
  open?: ItemRef;
}

/** A column, and the cards in it.
 *
 *  `total` is the column's real size when `cards` is a leading slice of it, so
 *  a column that draws twenty of two hundred can still say two hundred. */
export interface BoardColumn {
  label: string;
  cards: BoardCard[];
  total?: number;
  /** A read-out beside the count — what the column adds up to. */
  caption?: string;
  tone?: Tone;
}

/** Rows dealt into columns — the board shape. What a column *stands for* is the
 *  widget's decision and arrives already made: this draws columns of cards and
 *  knows nothing about statuses or assignees. */
export interface BoardNode {
  kind: "board";
  columns: BoardColumn[];
}

/** Cards one under another: a board's column without the board, the shape a
 *  list of things to do or to open takes. `total` is the list's real size when
 *  `items` is a leading slice of it. */
export interface ListNode {
  kind: "list";
  items: BoardCard[];
  total?: number;
}

/** One fact about a thing: a value, or several (its tags, its people), named
 *  by its label where it has one. */
export interface Fact {
  label?: string;
  value: TableCell | string[];
}

/** Short facts about one thing, as a card shows them under its title: who
 *  has it and when as small muted lines, then the rest as a row of badges,
 *  where each of several values is a badge of its own after the list's label.
 *  A toned value tones
 *  its line or its badge, and the host formats its dates and numbers, as a
 *  table's. */
export interface FactsNode {
  kind: "facts";
  lines?: Fact[];
  badges?: Fact[];
}

export interface TextNode {
  kind: "text";
  text: string;
  variant?: TextVariant;
  tone?: Tone;
  /** The item the text names, which it opens. */
  open?: ItemRef;
}

/** Words as the kit's editor writes them, drawn read-only by the editor:
 *  Markdown, or the editor's own JSON (`{root: {...}}`). Only the kit's own
 *  nodes draw, a link goes where `sanitizeUrl` lets it, and a picture is drawn
 *  only from the community's own uploads. */
export interface RichNode {
  kind: "rich";
  markdown?: string;
  doc?: { root: Record<string, unknown> };
}

/** A picture of an item: a picture file, or a whiteboard as its export draws
 *  it. The host draws it from the item, under the reader's own access, so
 *  the scene still names no URL. */
export interface ImageNode {
  kind: "image";
  item: ItemRef;
}

/** The "nothing to show" tile. Explicit rather than an empty scene, so a widget
 *  can say *why* it is empty. */
export interface EmptyNode {
  kind: "empty";
  message?: string;
}

/** The composition primitive — how a widget builds something we didn't
 *  anticipate (a metric above a sparkline, three stats in a row) out of parts we
 *  trust. Bounded by `maxDepth`. */
export interface StackNode {
  kind: "stack";
  direction: StackDirection;
  children: SceneNode[];
  gap?: "none" | "sm" | "md";
  /** Relative flex weights, positionally matched to `children`. */
  weights?: number[];
  /** Each child at its own size, the stack scrolling, rather than all of them
   *  sharing its space: for one long read, such as a summary. */
  scroll?: boolean;
}

export type SceneNode =
  | MetricNode
  | SeriesNode
  | TimelineNode
  | FunnelNode
  | ProgressNode
  | MatrixNode
  | TableNode
  | BoardNode
  | ListNode
  | FactsNode
  | TextNode
  | RichNode
  | ImageNode
  | EmptyNode
  | StackNode;

/** What a widget module returns. */
export interface SceneSpec {
  /** Widget API version the module was written against. */
  v: number;
  scene: SceneNode;
}
