import {
  $computeTableMapSkipCellCheck,
  $isTableCellNode,
  $isTableRowNode,
  TableCellHeaderStates,
  type TableNode,
} from "@lexical/table";
import { $getState, $setState, createState, type NodeKey } from "lexical";

import type { CellStyle } from "@/ui/cell-format";
import { type TableFormat, tableCellLook, tableStyleOf } from "@/ui/table-style";

/**
 * A document table's style (`ui/table-style.ts`), kept on the table as node
 * state, a key each, so two people changing one table each keep what they set.
 * Its header rows and header column are its cells' own, which a screen reader
 * and an export read, and the style takes them from there.
 */
const styleState = createState("tableStyle", {
  parse: (value) => (typeof value === "string" && tableStyleOf(value) ? value : undefined),
});

const on = (value: unknown) => (value === true ? true : undefined);
const partStates = {
  totalRow: createState("totalRow", { parse: on }),
  lastColumn: createState("lastColumn", { parse: on }),
  rowStripes: createState("rowStripes", { parse: on }),
  columnStripes: createState("columnStripes", { parse: on }),
};
type KeptPart = keyof typeof partStates;
const KEPT_PARTS = Object.keys(partStates) as KeptPart[];

/** How many of a table's first rows are headers. */
const $headerRows = (table: TableNode): number => {
  const rows = table.getChildren().filter($isTableRowNode);
  const body = rows.findIndex(
    (row) =>
      !row
        .getChildren()
        .every((cell) => $isTableCellNode(cell) && cell.hasHeaderState(TableCellHeaderStates.ROW))
  );
  return body < 0 ? rows.length : body;
};

/** A table's style, and the parts of it that are on. */
export const $getTableFormat = (table: TableNode): TableFormat => {
  const [row] = table.getChildren().filter($isTableRowNode);
  const corner = row?.getFirstChild();
  return {
    style: $getState(table, styleState),
    headerRow: $headerRows(table) > 0,
    firstColumn: $isTableCellNode(corner) && corner.hasHeaderState(TableCellHeaderStates.COLUMN),
    ...Object.fromEntries(KEPT_PARTS.map((part) => [part, $getState(table, partStates[part])])),
  };
};

/** Change a table's style or the parts it keeps; its headers are set on its
 *  cells. A table's first style comes with its rows striped. */
export function $setTableFormat(
  table: TableNode,
  patch: Pick<TableFormat, "style" | KeptPart>
): void {
  if ("style" in patch) {
    if (patch.style && !$getState(table, styleState)) {
      $setState(table, partStates.rowStripes, true);
    }
    $setState(table, styleState, patch.style);
  }
  for (const part of KEPT_PARTS) {
    if (part in patch) $setState(table, partStates[part], patch[part] || undefined);
  }
}

/** Whether a table ends in a total row, which a sort leaves there. */
export const $hasTotalRow = (table: TableNode): boolean =>
  Boolean($getState(table, partStates.totalRow));

/** What a table's style draws on each of its cells, by key; null with no
 *  style. */
export function $tableLooks(
  table: TableNode,
  format: TableFormat = $getTableFormat(table)
): Map<NodeKey, CellStyle> | null {
  const spec = tableStyleOf(format.style);
  if (!spec) return null;
  const [map] = $computeTableMapSkipCellCheck(table, null, null);
  const shape = {
    ...format,
    rows: map.length,
    cols: map[0]?.length ?? 0,
    headerRows: $headerRows(table),
  };
  const looks = new Map<NodeKey, CellStyle>();
  for (const { cell, startRow, startColumn } of map.flat()) {
    if (!cell || looks.has(cell.getKey())) continue;
    looks.set(
      cell.getKey(),
      tableCellLook(spec, shape, {
        top: startRow,
        left: startColumn,
        bottom: startRow + cell.getRowSpan() - 1,
        right: startColumn + cell.getColSpan() - 1,
      })
    );
  }
  return looks;
}
