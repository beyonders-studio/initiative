/**
 * Every scene, as a table.
 *
 * A chart that can only be read by looking at it is a chart some people cannot
 * read at all — and a tooltip is not a remedy, because it gates the value
 * behind a pointer. The remedy is a table with the same numbers in it.
 *
 * The leverage is *where* this sits. It derives from the validated `SceneSpec`,
 * not from the widget, so one implementation gives a tabular twin to every
 * widget — the built-ins, and equally a marketplace widget nobody here has
 * seen, with no cooperation required from either. A widget author cannot
 * forget to provide it and cannot opt out of it.
 *
 * Output is `TableNode`s, which is the vocabulary the trusted table renderer
 * already draws. A `stack` becomes one table per child rather than a merged
 * grid: the children are separate pictures, and interleaving their rows would
 * invent a relationship the scene never claimed. Words are not pictures: text,
 * rich text and an item's picture read the same either way, so they stay.
 */

import type { TFunction } from "i18next";

import { factNames, formatTimeBucket } from "./format";
import type { BoardCard, SceneNode, TableCell, TableColumn, TimelineLane } from "./sceneSpec";

type TableScene = Extract<SceneNode, { kind: "table" }>;

export type SceneTableT = TFunction<"ui">;

const table = (columns: TableColumn[], rows: Record<string, TableCell>[]): TableScene => ({
  kind: "table",
  columns,
  rows,
});

/** Lanes carry their nesting in the label, since a table has no fold. The
 *  indent is text, so it survives copy-paste and a screen reader reads it as
 *  part of the name rather than as layout. */
const flattenLanes = (
  lanes: TimelineLane[],
  depth: number,
  into: Record<string, TableCell>[]
): void => {
  for (const lane of lanes) {
    const first = lane.spans[0];
    into.push({
      lane: `${"— ".repeat(depth)}${lane.label ?? ""}`.trimEnd(),
      start: first?.start ?? null,
      end: first?.end ?? null,
      progress: first?.progress ?? null,
      caption: lane.caption ?? null,
    });
    if (lane.children?.length) flattenLanes(lane.children, depth + 1, into);
  }
};

/** A card's date for a column of local dates: a calendar date (UTC midnight)
 *  moves to its own day's local midnight, so it reads as that day anywhere. */
function cardDate(card: BoardCard): number | null {
  if (card.date === undefined) return null;
  if (!card.date_only) return card.date;
  const day = new Date(card.date);
  return new Date(day.getUTCFullYear(), day.getUTCMonth(), day.getUTCDate()).getTime();
}

/**
 * The scene as tables, in the order it drew its parts: each picture as its
 * table, words as they are.
 *
 * Returns an empty list for a scene with nothing in it — the caller draws the
 * scene's own empty state rather than an empty grid.
 */
export function sceneAsTables(node: SceneNode, t: SceneTableT): SceneNode[] {
  switch (node.kind) {
    case "stack":
      return node.children.flatMap((child) => sceneAsTables(child, t));
    case "text":
    case "rich":
    case "image":
      return [node];
    default:
      return sceneToTables(node, t);
  }
}

/** One picture as its table, or nothing for a node that is not one. */
export function sceneToTables(node: SceneNode, t: SceneTableT): TableScene[] {
  switch (node.kind) {
    case "table":
      return [node];

    case "metric":
      return [
        table(
          [
            { key: "label", label: t("scene.table.label") },
            {
              key: "value",
              label: t("scene.table.value"),
              align: "end",
              format: node.format,
            },
          ],
          [{ label: node.label ?? node.caption ?? "", value: node.value }]
        ),
      ];

    case "series": {
      // One row per x, one column per series — the same merge the chart does,
      // so the table and the picture agree row for row.
      const order: (string | number)[] = [];
      const byX = new Map<string | number, Record<string, TableCell>>();
      node.series.forEach((series, index) => {
        for (const point of series.points) {
          let row = byX.get(point.x);
          if (!row) {
            row = { x: node.xTime ? formatTimeBucket(point.x, node.xTime) : point.x };
            byX.set(point.x, row);
            order.push(point.x);
          }
          // First value wins for a given (series, x), matching the chart — the
          // table and the picture must not disagree about which one is real.
          if (row[`s${index}`] === undefined) row[`s${index}`] = point.y;
        }
      });
      const columns: TableColumn[] = [
        { key: "x", label: node.xLabel ?? t("scene.table.category") },
        ...node.series.map((series, index) => ({
          key: `s${index}`,
          label: series.name ?? `${t("scene.table.series")} ${index + 1}`,
          align: "end" as const,
          format: node.format,
        })),
      ];
      return [
        table(
          columns,
          order.map((x) => byX.get(x) as Record<string, TableCell>)
        ),
      ];
    }

    case "timeline": {
      const rows: Record<string, TableCell>[] = [];
      flattenLanes(node.lanes, 0, rows);
      return [
        table(
          [
            { key: "lane", label: t("scene.table.lane") },
            { key: "start", label: t("scene.table.start"), align: "end", format: "date" },
            { key: "end", label: t("scene.table.end"), align: "end", format: "date" },
            {
              key: "progress",
              label: t("scene.table.progress"),
              align: "end",
              format: "percent",
            },
          ],
          rows
        ),
      ];
    }

    case "funnel":
      return [
        table(
          [
            { key: "stage", label: t("scene.table.stage") },
            {
              key: "value",
              label: t("scene.table.value"),
              align: "end",
              format: node.format,
            },
          ],
          node.stages.map((stage) => ({ stage: stage.label, value: stage.value }))
        ),
      ];

    case "progress":
      return [
        table(
          [
            { key: "label", label: t("scene.table.label") },
            {
              key: "value",
              label: t("scene.table.value"),
              align: "end",
              format: node.format,
            },
          ],
          [{ label: node.label ?? node.caption ?? "", value: node.value }]
        ),
      ];

    case "matrix":
      return [
        table(
          [
            { key: "x", label: node.xLabels?.length ? "" : t("scene.table.column") },
            { key: "y", label: t("scene.table.lane") },
            { key: "value", label: t("scene.table.value"), align: "end" },
          ],
          node.cells.map((cell) => ({
            x: node.xLabels?.[cell.x] ?? cell.x,
            y: node.yLabels?.[cell.y] ?? cell.y,
            value: cell.value,
          }))
        ),
      ];

    case "board":
      // One row per card, with its column beside it — the reading a board makes
      // you do with your eyes, done in the table instead. Column order is kept,
      // so the two carry the same story in the same sequence.
      return [
        table(
          [
            { key: "column", label: t("scene.table.column") },
            { key: "card", label: t("scene.table.card") },
            { key: "chips", label: t("scene.table.label") },
            { key: "date", label: t("scene.due"), align: "end", format: "date" },
          ],
          node.columns.flatMap((column) =>
            column.cards.map((card) => ({
              column: column.label,
              card: card.title,
              chips: card.chips?.length ? card.chips.join(", ") : null,
              date: cardDate(card),
            }))
          )
        ),
      ];

    case "facts":
      // One table of every fact, a row each, its values as one line.
      return [
        table(
          [
            { key: "label", label: t("scene.table.field") },
            { key: "value", label: t("scene.table.value") },
          ],
          [...(node.lines ?? []), ...(node.badges ?? [])].map((fact) => ({
            label: fact.label ?? "",
            value: Array.isArray(fact.value) ? factNames(fact.value) : fact.value,
          }))
        ),
      ];

    case "list":
      return [
        table(
          [
            { key: "card", label: t("scene.table.card") },
            { key: "chips", label: t("scene.table.label") },
            { key: "date", label: t("scene.due"), align: "end", format: "date" },
          ],
          node.items.map((card) => ({
            card: card.title,
            chips: card.chips?.length ? card.chips.join(", ") : null,
            date: cardDate(card),
          }))
        ),
      ];

    default:
      return [];
  }
}
