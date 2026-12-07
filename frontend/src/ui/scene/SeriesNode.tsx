/**
 * Bars, lines, areas and slices.
 *
 * The mark specs here are fixed rather than per-chart, so every widget's output
 * reads as one system: thin marks, a hairline solid grid, a 2px gap in the
 * surface color separating touching fills, and labels that appear only where
 * they carry the story. A widget chooses *what* is plotted; it does not get to
 * choose how loud it is drawn.
 *
 * Two of those are worth naming because they are easy to get backwards:
 *
 * - **The gap between touching fills is surface, not a border.** Stacked
 *   segments are separated by a 2px stroke painted in the card color, which is
 *   negative space rendered as a stroke — not an outline around the mark, which
 *   would add ink that is not data.
 * - **Values are labelled selectively or not at all.** A number beside every
 *   point is chaos and goes unread, so the scene can ask for the extremes or
 *   the line's end, and the axis, legend, tooltip and table view carry the rest.
 */

import { useMemo } from "react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  LabelList,
  Legend,
  Line,
  LineChart,
  Pie,
  PieChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { formatAxisValue, formatTimeBucket, formatValue } from "./format";
import type { NumberFormat, SceneNode, SeriesTimeUnit } from "./sceneSpec";
import { seriesColor, toneColor } from "./tone";

type Node = Extract<SceneNode, { kind: "series" }>;

/** Recharts wants one row per x with a column per series; a scene carries one
 *  list of points per series. Merging on x keeps series aligned even when they
 *  don't cover the same categories.
 *
 *  Within *one* series an x appears once — two points sharing it are two values
 *  for one mark, which a chart cannot draw. The first is kept rather than the
 *  last, so a widget that emits a duplicate cannot replace a value it already
 *  reported; the extra is dropped, which the table view shows identically. */
export const toRows = (node: Node) => {
  const byX = new Map<string | number, Record<string, string | number>>();
  const order: (string | number)[] = [];

  node.series.forEach((series, index) => {
    const key = `s${index}`;
    for (const point of series.points) {
      const x = point.x;
      let row = byX.get(x);
      if (!row) {
        row = { x };
        byX.set(x, row);
        // A moment only a comparison has goes where it falls among the rest.
        const next =
          series.comparisonOf !== undefined && node.xTime && typeof x === "number"
            ? order.findIndex((other) => typeof other === "number" && other > x)
            : -1;
        if (next < 0) order.push(x);
        else order.splice(next, 0, x);
      }
      if (row[key] === undefined) {
        row[key] = point.y;
        // A point drawn at another's x keeps its own, for the tooltip.
        if (point.label !== undefined) row[`l${index}`] = point.label;
      }
    }
  });

  return order.map((x) => byX.get(x) as Record<string, string | number>);
};

const axisProps = {
  stroke: "var(--muted-foreground)",
  fontSize: 12,
  tickLine: false,
  axisLine: false,
} as const;

/** Bars never fill their band — the leftover is the air that keeps a chart from
 *  reading as a wall of blocks. */
const MAX_BAR = 24;
/** The surface gap, painted as a stroke in the card color. */
const GAP = 2;
/** A comparison's line, and its bar's opacity: the same color, read second. */
const DASH = "4 3";
const FAINT = 0.4;

/**
 * One tooltip listing every series at the hovered x.
 *
 * The value leads and the series name follows — the legend's hierarchy
 * inverted, because a reader who has already found the series wants the number.
 * Identity is a short stroke of the series color rather than a filled box: at
 * this density a swatch is data-weight ink doing a label's job. A comparison's
 * point names its own x in place of the series, so both days are read.
 */
function SeriesTooltip({
  active,
  payload,
  label,
  format,
  xTime,
  colors,
  comparing,
  faint,
}: {
  active?: boolean;
  payload?: {
    name?: string;
    value?: number;
    dataKey?: string;
    payload?: Record<string, string | number>;
  }[];
  label?: string | number;
  format?: NumberFormat;
  xTime?: SeriesTimeUnit;
  colors: string[];
  comparing: boolean[];
  faint: boolean;
}) {
  if (!active || !payload?.length) return null;
  const place = (value: string | number) =>
    xTime ? formatTimeBucket(value, xTime) : formatAxisValue(value, format);
  return (
    <div className="rounded-md border bg-popover px-2.5 py-2 text-popover-foreground shadow-md">
      <p className="mb-1 font-medium text-xs">
        {label === undefined ? formatAxisValue("", format) : place(label)}
      </p>
      <ul className="space-y-0.5">
        {payload.map((entry, index) => {
          // The series an entry is, by its key in the row (`toRows`): the
          // tooltip leaves out a series with no value here, so its place in
          // the list is not its index.
          const at = entry.dataKey?.startsWith("s") ? Number(entry.dataKey.slice(1)) : index;
          const color = colors[at] ?? colors[0];
          const own = entry.payload?.[`l${at}`];
          return (
            <li key={entry.dataKey ?? index} className="flex items-center gap-2 text-xs">
              {comparing[at] && !faint ? (
                <span
                  aria-hidden
                  className="h-0 w-3 shrink-0 border-t-2 border-dashed"
                  style={{ borderColor: color }}
                />
              ) : (
                <span
                  aria-hidden
                  className="h-0.5 w-3 shrink-0 rounded-full"
                  style={{ backgroundColor: color, opacity: comparing[at] ? FAINT : undefined }}
                />
              )}
              <span className="font-semibold tabular-nums">
                {typeof entry.value === "number" ? formatValue(entry.value, format) : "—"}
              </span>
              <span className="truncate text-muted-foreground">
                {own === undefined ? entry.name : place(own)}
              </span>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

/**
 * Which points in a series get a number drawn on them.
 *
 * Direct labels work *because* they are sparing: `extremes` marks the highest
 * and lowest, `end` marks where a line finishes. Anything denser stops being a
 * label and becomes noise, which is why "all" is not a value the scene can ask
 * for.
 */
const labelledIndexes = (values: number[], mode: Node["labels"]): Set<number> => {
  if (!values.length || !mode || mode === "none") return new Set();
  if (mode === "end") return new Set([values.length - 1]);
  let lowest = 0;
  let highest = 0;
  values.forEach((value, index) => {
    if (value < values[lowest]) lowest = index;
    if (value > values[highest]) highest = index;
  });
  return new Set([lowest, highest]);
};

export function SeriesNode({ node }: { node: Node }) {
  const rows = useMemo(() => toRows(node), [node]);
  const names = node.series.map((series, index) => series.name ?? `Series ${index + 1}`);
  // A comparison is read against its series, so it stacks with the other
  // comparisons rather than on top of what it is compared with.
  const comparing = node.series.map((series) => series.comparisonOf !== undefined);
  const stackOf = (index: number) =>
    node.stacked ? (comparing[index] ? "compare" : "stack") : undefined;

  // Emphasis: one series keeps its color and the rest go to the de-emphasis
  // gray. Color still follows the entity — the emphasized index is a property
  // of the scene, not of the current sort order — so filtering never repaints
  // the survivors. A comparison wears its series' color, emphasis and all.
  const colorOf = (index: number) =>
    node.emphasis !== undefined && node.emphasis !== index
      ? toneColor("muted")
      : seriesColor(index, node.series[index]?.tone);
  const colors = node.series.map((series, index) => colorOf(series.comparisonOf ?? index));

  // Recharts hands its callbacks loosely-typed values, so these take `unknown`
  // and narrow, rather than asserting a shape the library does not promise.
  const tickFormatter = (value: unknown) =>
    typeof value === "string" || typeof value === "number"
      ? formatAxisValue(value, node.format)
      : "";
  // The category axis: a moment at the series' grain when x is a time, and
  // otherwise the same formatting as the values.
  const xFormatter = (value: unknown) =>
    node.xTime && (typeof value === "string" || typeof value === "number")
      ? formatTimeBucket(value, node.xTime)
      : tickFormatter(value);

  if (!rows.length) return null;

  /** A label list for one series, or nothing when the scene asked for none. A
   *  comparison is context, so its values go unlabelled. */
  const labelsFor = (index: number) => {
    if (comparing[index]) return null;
    const values = node.series[index].points.map((point) => point.y);
    const wanted = labelledIndexes(values, node.labels);
    if (!wanted.size) return null;
    return (
      <LabelList
        dataKey={`s${index}`}
        position={node.horizontal ? "right" : "top"}
        fontSize={11}
        // Values wear a text token; the colored mark beside them carries
        // identity. A light categorical hue is illegible as text.
        fill="var(--muted-foreground)"
        // Only the points the mode asked for. The rest return undefined, which
        // draws nothing rather than an empty label box.
        valueAccessor={(entry: unknown, position: number) =>
          wanted.has(position)
            ? formatValue((entry as { value?: number })?.value ?? 0, node.format)
            : undefined
        }
      />
    );
  };

  const tooltip = (
    <Tooltip
      cursor={{ fill: "var(--muted)", fillOpacity: 0.4 }}
      content={
        <SeriesTooltip
          format={node.format}
          xTime={node.xTime}
          colors={colors}
          comparing={comparing}
          faint={node.mark === "bar"}
        />
      }
    />
  );

  // A pie shows a single series as parts of a whole; extra series have no
  // meaning in that shape, so only the first is drawn.
  if (node.mark === "pie") {
    const slices = node.series[0]?.points ?? [];
    return (
      <ResponsiveContainer width="100%" height="100%">
        <PieChart>
          {tooltip}
          {node.showLegend && <Legend wrapperStyle={{ fontSize: 11 }} />}
          <Pie
            data={slices.map((point) => ({
              name: node.xTime ? formatTimeBucket(point.x, node.xTime) : String(point.x),
              value: point.y,
            }))}
            dataKey="value"
            nameKey="name"
            innerRadius="45%"
            outerRadius="80%"
          >
            {slices.map((point, index) => (
              <Cell
                key={String(point.x)}
                fill={seriesColor(index)}
                // The gap between slices is the surface showing through, the
                // same 2px every other touching fill gets.
                stroke="var(--card)"
                strokeWidth={GAP}
              />
            ))}
          </Pie>
        </PieChart>
      </ResponsiveContainer>
    );
  }

  const grid = (
    <CartesianGrid
      stroke="var(--border)"
      vertical={node.horizontal}
      horizontal={!node.horizontal}
    />
  );
  const legend = node.showLegend ? <Legend wrapperStyle={{ fontSize: 11 }} /> : null;
  const target =
    node.target === undefined ? null : (
      <ReferenceLine
        {...(node.horizontal ? { x: node.target } : { y: node.target })}
        stroke="var(--muted-foreground)"
        strokeWidth={1}
        label={
          node.targetLabel
            ? { value: node.targetLabel, position: "insideTopRight", fontSize: 11 }
            : undefined
        }
      />
    );

  if (node.mark === "line" || node.mark === "area") {
    const Chart = node.mark === "line" ? LineChart : AreaChart;
    return (
      <ResponsiveContainer width="100%" height="100%">
        <Chart data={rows}>
          {grid}
          <XAxis dataKey="x" {...axisProps} tickFormatter={xFormatter} />
          <YAxis {...axisProps} width={44} tickFormatter={tickFormatter} />
          {tooltip}
          {legend}
          {target}
          {node.series.map((series, index) =>
            node.mark === "line" ? (
              <Line
                key={names[index]}
                type="monotone"
                dataKey={`s${index}`}
                name={names[index]}
                stroke={colors[index]}
                strokeWidth={2}
                strokeDasharray={comparing[index] ? DASH : undefined}
                legendType={comparing[index] ? "plainline" : undefined}
                strokeLinecap="round"
                strokeLinejoin="round"
                dot={false}
                // The end marker carries a surface ring so it stays legible
                // where lines cross.
                activeDot={{ r: 4, strokeWidth: GAP, stroke: "var(--card)" }}
              >
                {labelsFor(index)}
              </Line>
            ) : (
              <Area
                key={names[index]}
                type="monotone"
                dataKey={`s${index}`}
                name={names[index]}
                stackId={stackOf(index)}
                stroke={colors[index]}
                strokeWidth={2}
                strokeDasharray={comparing[index] ? DASH : undefined}
                legendType={comparing[index] ? "plainline" : undefined}
                fill={colors[index]}
                // A comparison is its outline alone: a second fill over the
                // first would muddy both.
                fillOpacity={comparing[index] ? 0 : 0.1}
                activeDot={{ r: 4, strokeWidth: GAP, stroke: "var(--card)" }}
              >
                {labelsFor(index)}
              </Area>
            )
          )}
        </Chart>
      </ResponsiveContainer>
    );
  }

  return (
    <ResponsiveContainer width="100%" height="100%">
      <BarChart data={rows} layout={node.horizontal ? "vertical" : "horizontal"}>
        {grid}
        {node.horizontal ? (
          <>
            <XAxis type="number" {...axisProps} tickFormatter={tickFormatter} />
            <YAxis
              type="category"
              dataKey="x"
              {...axisProps}
              width={96}
              tickFormatter={node.xTime ? xFormatter : undefined}
            />
          </>
        ) : (
          <>
            <XAxis dataKey="x" {...axisProps} tickFormatter={xFormatter} />
            <YAxis {...axisProps} width={44} tickFormatter={tickFormatter} />
          </>
        )}
        {tooltip}
        {legend}
        {target}
        {node.series.map((series, index) => (
          <Bar
            key={names[index]}
            dataKey={`s${index}`}
            name={names[index]}
            stackId={stackOf(index)}
            fill={colors[index]}
            fillOpacity={comparing[index] ? FAINT : undefined}
            maxBarSize={MAX_BAR}
            // Rounded at the data end, square at the baseline.
            radius={node.horizontal ? [0, 4, 4, 0] : [4, 4, 0, 0]}
            // Surface-colored separation between touching fills — the stacked
            // segments here, and neighbouring bars at dense category counts.
            stroke="var(--card)"
            strokeWidth={node.stacked ? GAP : 0}
            activeBar={{ fillOpacity: (comparing[index] ? FAINT : 1) * 0.85 }}
          >
            {labelsFor(index)}
          </Bar>
        ))}
      </BarChart>
    </ResponsiveContainer>
  );
}
