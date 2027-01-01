import { useCallback, useMemo, useState } from "react";
import type * as Y from "yjs";

import {
  type CellRange,
  type CellValue,
  rangeContains,
  rangesOverlap,
} from "@/lib/spreadsheet/coords";
import { SPREADSHEET_ORIGINS } from "@/lib/spreadsheet/origins";
import type { SheetId } from "@/lib/spreadsheet/sheets";
import type { RowFmt } from "@/lib/spreadsheet/styles";
import {
  regionAround,
  type SheetTable,
  tableAt,
  tableLooks,
  tableOver,
  tableRange,
} from "@/lib/spreadsheet/tables";
import { writeTable } from "@/lib/spreadsheet/workbookDoc";
import { newPlacedWidgetId } from "@/lib/widgets/definition";
import type { TableFormat, TableSwitch } from "@/ui/table-style";

import type { SpreadsheetSelection } from "./useSpreadsheetSelection";

/** What a table starts with, as Excel's do. */
const NEW_TABLE: TableFormat = { style: "header-primary", headerRow: true, rowStripes: true };

/** What the ribbon does with the sheet's tables. */
export interface TableTools {
  /** The format of the table the active cell is in, or null outside one. */
  current: TableFormat | null;
  /** What picking a style would start from: the table's own format, or a new
   *  one's. */
  format: TableFormat;
  /** Give the table a style, or make one of the selected cells. */
  pick: (style: string | undefined) => void;
  toggle: (part: TableSwitch, on: boolean) => void;
  /** Draw the table as a format would leave it; null draws it as it is. */
  preview: (format: TableFormat | null) => void;
  /** Make the table cover the selected cells, where they are more than one. */
  resize: (() => void) | null;
  /** Make the table plain cells, which keep what is in them. */
  remove: () => void;
}

/**
 * A sheet's tables: what they draw on its cells, and what the ribbon does with
 * the one the active cell is in. Outside a table, a style makes one: of the
 * selected cells, or of the filled block around a single one.
 */
export const useSpreadsheetTables = ({
  yDoc,
  sheetId,
  tables,
  cells,
  extent,
  rows,
  sel,
  selBox,
}: {
  yDoc: Y.Doc;
  sheetId: SheetId | null;
  tables: Record<string, SheetTable>;
  cells: ReadonlyMap<string, CellValue>;
  /** How far the sheet's cells reach, which a whole row or column is cut to. */
  extent: { rows: number; cols: number } | undefined;
  rows: Record<string, RowFmt>;
  sel: SpreadsheetSelection;
  selBox: CellRange;
}) => {
  const id = tableOver(tables, sel.focus.row, sel.focus.col);
  const current = id ? tables[id] : null;

  // Worked out as it is asked for, not on every move of the cursor.
  const target = useCallback((): CellRange => {
    if (current) return tableRange(current);
    if (sel.mode === "range") {
      const one = selBox.r1 === selBox.r2 && selBox.c1 === selBox.c2;
      return one ? regionAround(cells, selBox.r1, selBox.c1) : selBox;
    }
    return {
      ...selBox,
      r2: Math.max(selBox.r1, Math.min(selBox.r2, (extent?.rows ?? 1) - 1)),
      c2: Math.max(selBox.c1, Math.min(selBox.c2, (extent?.cols ?? 1) - 1)),
    };
  }, [current, sel.mode, selBox, cells, extent]);

  const write = useCallback(
    (next: Parameters<typeof writeTable>[3], tableId = id) => {
      if (sheetId && tableId) writeTable(yDoc, sheetId, tableId, next, SPREADSHEET_ORIGINS.TABLE);
    },
    [yDoc, sheetId, id]
  );

  /** Cover `range` with a table, which takes the place of any it overlaps. */
  const cover = useCallback(
    (range: CellRange, tableId: string, format?: TableFormat) =>
      yDoc.transact(() => {
        for (const [other, table] of Object.entries(tables)) {
          if (other !== tableId && rangesOverlap(tableRange(table), range)) write(null, other);
        }
        write({ range, format }, tableId);
      }, SPREADSHEET_ORIGINS.TABLE),
    [yDoc, tables, write]
  );

  const [previewed, setPreviewed] = useState<TableFormat | null>(null);
  const looks = useMemo(() => {
    if (!previewed) return tableLooks(tables, rows);
    const range = target();
    const others = Object.entries(tables).filter(
      ([, table]) => !rangesOverlap(tableRange(table), range)
    );
    return tableLooks({ ...Object.fromEntries(others), preview: tableAt(range, previewed) }, rows);
  }, [tables, rows, previewed, target]);

  const own: TableFormat | null = current;
  const canResize =
    current &&
    sel.mode === "range" &&
    (selBox.r1 !== selBox.r2 || selBox.c1 !== selBox.c2) &&
    rangeContains(selBox, sel.focus.row, sel.focus.col);
  const tools: TableTools = {
    current: own,
    format: own ?? NEW_TABLE,
    pick: (style) => {
      if (current) write({ format: { style } });
      else if (style) cover(target(), newPlacedWidgetId(), { ...NEW_TABLE, style });
    },
    toggle: (part, on) => write({ format: { [part]: on } }),
    preview: setPreviewed,
    resize: canResize && id ? () => cover(selBox, id) : null,
    remove: () => write(null),
  };
  return { looks, tools };
};
