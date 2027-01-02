import { useCallback, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import type * as Y from "yjs";

import { toast } from "@/lib/mascotToast";
import { MAX_COLS, MAX_ROWS } from "@/lib/spreadsheet/bounds";
import {
  type CellRange,
  type CellValue,
  rangeContains,
  rangesOverlap,
} from "@/lib/spreadsheet/coords";
import { type DataBars, dataBarsRange, MAX_DATA_BARS } from "@/lib/spreadsheet/dataBars";
import {
  type FilterPanel,
  filterPanelRange,
  MAX_FILTER_PANELS,
} from "@/lib/spreadsheet/filterPanels";
import type { ColumnFilter } from "@/lib/spreadsheet/filters";
import { SPREADSHEET_ORIGINS } from "@/lib/spreadsheet/origins";
import type { SheetId } from "@/lib/spreadsheet/sheets";
import type { RowFmt } from "@/lib/spreadsheet/styles";
import { columnNames, isTableName } from "@/lib/spreadsheet/table-refs";
import {
  MAX_TABLES,
  regionAround,
  type SheetTable,
  type TableSettings,
  tableAt,
  tableLooks,
  tableOver,
  tableRange,
} from "@/lib/spreadsheet/tables";
import { writeDataBars, writeFilterPanel, writeTable } from "@/lib/spreadsheet/workbookDoc";
import { newPlacedWidgetId } from "@/lib/widgets/definition";
import type { OwnTableStyles, TableFormat, TableSwitch } from "@/ui/table-style";

import type { SpreadsheetSelection } from "./useSpreadsheetSelection";

/** The parts a table starts with, as Excel's do. */
const NEW_TABLE: TableSettings = { headerRow: true, rowStripes: true, filterButtons: true };

/** What the ribbon does with the sheet's tables. */
export interface TableTools {
  /** The format of the table the selection starts in, or null outside one. */
  current: TableSettings | null;
  /** What picking a style would start from: the table's own format, or a new
   *  one's parts. */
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
  /** Give the table the name formulas know it by. */
  rename: (name: string) => void;
  /** Show its filter buttons, or take them off with its filters. */
  setFilterButtons: (on: boolean) => void;
  /** Its columns' names, and a panel beside it that filters by one of them. */
  columns: string[];
  addPanel: (column: number) => void;
  /** Table styles of the workbook's own. */
  own: OwnTableStyles;
  /** The color of the data bars the selection starts in, if any. */
  barColor: string | undefined;
  /** Draw data bars in the selected cells, or with no color take off those
   *  there. */
  setBars: (color: string | undefined) => void;
}

/** Cells a filter panel starts with: wide enough for a name, and room for
 *  several values. */
const PANEL = { rows: 8, cols: 2 };

/**
 * A sheet's tables: what they draw on its cells, and what the ribbon does with
 * the one the selection starts in. Outside a table, a style makes one: of the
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
  own,
  filterPanels,
  dataBars,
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
  /** Table styles of the workbook's own. */
  own: OwnTableStyles;
  filterPanels: Record<string, FilterPanel>;
  dataBars: Record<string, DataBars>;
}) => {
  // Where the selection starts, so one dragged out of the table can resize it.
  const id = tableOver(tables, sel.anchor.row, sel.anchor.col);
  const current = id ? tables[id] : null;
  const { t } = useTranslation("files");

  /** The selected cells, whole rows and columns cut to what is in them. */
  const selected = useCallback(
    (): CellRange =>
      sel.mode === "range"
        ? selBox
        : {
            ...selBox,
            r2: Math.max(selBox.r1, Math.min(selBox.r2, (extent?.rows ?? 1) - 1)),
            c2: Math.max(selBox.c1, Math.min(selBox.c2, (extent?.cols ?? 1) - 1)),
          },
    [sel.mode, selBox, extent]
  );
  // Worked out as it is asked for, not on every move of the cursor.
  const target = useCallback((): CellRange => {
    if (current) return tableRange(current);
    const one = selBox.r1 === selBox.r2 && selBox.c1 === selBox.c2;
    return sel.mode === "range" && one ? regionAround(cells, selBox.r1, selBox.c1) : selected();
  }, [current, sel.mode, selBox, cells, selected]);

  const write = useCallback(
    (next: Parameters<typeof writeTable>[3], tableId = id) => {
      if (sheetId && tableId) writeTable(yDoc, sheetId, tableId, next, SPREADSHEET_ORIGINS.TABLE);
    },
    [yDoc, sheetId, id]
  );

  /** Cover `range` with a table, which takes the place of any it overlaps. */
  const cover = useCallback(
    (range: CellRange, tableId: string, format?: TableSettings) => {
      const others = Object.keys(tables).filter((other) => other !== tableId);
      const under = others.filter((other) => rangesOverlap(tableRange(tables[other]), range));
      if (others.length - under.length >= MAX_TABLES) {
        toast.info(t("spreadsheet.table.cap", { max: MAX_TABLES }));
        return;
      }
      yDoc.transact(() => {
        for (const other of under) write(null, other);
        write({ range, format }, tableId);
      }, SPREADSHEET_ORIGINS.TABLE);
    },
    [yDoc, tables, write, t]
  );

  const [previewed, setPreviewed] = useState<TableFormat | null>(null);
  const looks = useMemo(() => {
    if (!previewed) return tableLooks(tables, rows, own);
    const range = target();
    const others = Object.entries(tables).filter(
      ([, table]) => !rangesOverlap(tableRange(table), range)
    );
    return tableLooks(
      { ...Object.fromEntries(others), preview: tableAt(range, previewed) },
      rows,
      own
    );
  }, [tables, rows, previewed, target, own]);

  const columns = current ? columnNames(tableRange(current), current.headerRow, cells) : [];
  const addPanel = (column: number) => {
    if (!current || !id || !sheetId) return;
    if (Object.keys(filterPanels).length >= MAX_FILTER_PANELS) {
      toast.info(t("spreadsheet.filterPanel.cap", { max: MAX_FILTER_PANELS }));
      return;
    }
    const { r1, c2 } = tableRange(current);
    const at = { r1: Math.min(r1, MAX_ROWS - PANEL.rows), c1: c2 + 2 };
    // Beside the table, past the panels already there.
    for (const range of Object.values(filterPanels)
      .map(filterPanelRange)
      .sort((a, b) => a.c1 - b.c1)) {
      const box = { ...at, r2: at.r1 + PANEL.rows - 1, c2: at.c1 + PANEL.cols - 1 };
      if (rangesOverlap(box, range)) at.c1 = range.c2 + 1;
    }
    at.c1 = Math.min(at.c1, MAX_COLS - PANEL.cols);
    writeFilterPanel(
      yDoc,
      sheetId,
      newPlacedWidgetId(),
      {
        range: { ...at, r2: at.r1 + PANEL.rows - 1, c2: at.c1 + PANEL.cols - 1 },
        of: { table: id, col: tableRange(current).c1 + column },
      },
      SPREADSHEET_ORIGINS.TABLE
    );
  };
  const barsHere = Object.values(dataBars).find((bars) =>
    rangeContains(dataBarsRange(bars), sel.anchor.row, sel.anchor.col)
  );
  const setBars = (color: string | undefined) => {
    if (!sheetId) return;
    const range = selected();
    const under = Object.keys(dataBars).filter((bars) =>
      rangesOverlap(dataBarsRange(dataBars[bars]), range)
    );
    if (color && Object.keys(dataBars).length - under.length >= MAX_DATA_BARS) {
      toast.info(t("spreadsheet.dataBars.cap", { max: MAX_DATA_BARS }));
      return;
    }
    yDoc.transact(() => {
      for (const bars of under) writeDataBars(yDoc, sheetId, bars, null, SPREADSHEET_ORIGINS.TABLE);
      if (!color) return;
      const look = { color };
      writeDataBars(yDoc, sheetId, newPlacedWidgetId(), { range, look }, SPREADSHEET_ORIGINS.TABLE);
    }, SPREADSHEET_ORIGINS.TABLE);
  };

  const canResize =
    current && sel.mode === "range" && (selBox.r1 !== selBox.r2 || selBox.c1 !== selBox.c2);
  const tools: TableTools = {
    current,
    format: current ?? NEW_TABLE,
    pick: (style) => {
      if (current) write({ format: { style } });
      else if (style) cover(target(), newPlacedWidgetId(), { ...NEW_TABLE, style });
    },
    toggle: (part, on) => write({ format: { [part]: on } }),
    preview: setPreviewed,
    resize: canResize && id ? () => cover(selBox, id) : null,
    remove: () => write(null),
    rename: (name) => {
      if (isTableName(name)) write({ format: { name } });
      else toast.info(t("spreadsheet.table.nameRules"));
    },
    setFilterButtons: (filterButtons) => write({ format: { filterButtons } }),
    columns,
    addPanel,
    own,
    barColor: barsHere?.color,
    setBars,
  };
  const setFilter = useCallback(
    (tableId: string, column: number, filter: ColumnFilter | undefined) =>
      write({ filters: { [column]: filter } }, tableId),
    [write]
  );
  return { looks, tools, setFilter };
};
