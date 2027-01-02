import { type Dispatch, type SetStateAction, useCallback, useMemo } from "react";
import { useTranslation } from "react-i18next";
import type * as Y from "yjs";

import { toast } from "@/lib/mascotToast";
import type { LineAxis } from "@/lib/spreadsheet/axis";
import type { SheetGrid } from "@/lib/spreadsheet/bounds";
import { type SheetWidget, widgetRange } from "@/lib/spreadsheet/content";
import {
  type CellRange,
  type CellValue,
  parseKey,
  rangeContains,
  rangesOverlap,
} from "@/lib/spreadsheet/coords";
import { type DataBars, dataBarsRange } from "@/lib/spreadsheet/dataBars";
import { type FilterPanel, filterPanelRange } from "@/lib/spreadsheet/filterPanels";
import { SPREADSHEET_ORIGINS } from "@/lib/spreadsheet/origins";
import type { SheetMeta } from "@/lib/spreadsheet/sheets";
import { type SortDirection, sortSheetByColumn } from "@/lib/spreadsheet/sort";
import type { RowFmt } from "@/lib/spreadsheet/styles";
import { type SheetTable, sortedTable, tableBody, tableRange } from "@/lib/spreadsheet/tables";
import {
  deleteLines as deleteDocLines,
  insertLines as insertDocLines,
  reorderLines,
  writeCells,
  writeDataBars,
  writeFilterPanel,
  writeFormats,
  writeTable,
  writeWidget,
} from "@/lib/spreadsheet/workbookDoc";

import { runsLeft } from "./useSpreadsheetFilters";
import type { SpreadsheetFormattingStore } from "./useSpreadsheetFormatting";
import type { SpreadsheetSelection } from "./useSpreadsheetSelection";

/** A run of whole rows or columns: the ones a header menu acts on. */
export interface LineBand {
  start: number;
  count: number;
}

interface UseSpreadsheetStructureArgs {
  readOnly: boolean;
  doc: Y.Doc;
  activeSheet: SheetMeta | undefined;
  cells: ReadonlyMap<string, CellValue>;
  formatting: SpreadsheetFormattingStore;
  /** The sheet's widgets, by id. */
  widgets: Record<string, SheetWidget>;
  /** The sheet's tables, by id. */
  tables: Record<string, SheetTable>;
  /** Filter panels and data bars, by id. */
  filterPanels: Record<string, FilterPanel>;
  dataBars: Record<string, DataBars>;
  /** The rows as drawn, and those of them a filter hides: a sort leaves them
   *  where they are, and a delete passes over them. */
  rows: Record<string, RowFmt>;
  filtered: ReadonlySet<number>;
  /** Where the selection starts: a sort is of the table it is in, where a column has more
   *  than one. */
  focus: { row: number; col: number };
  grid: SheetGrid;
  setSel: Dispatch<SetStateAction<SpreadsheetSelection>>;
  /** Called before a sort: a pending copy's block would be scattered by it. */
  dropClip: () => void;
}

/**
 * What the header menus do to whole lines: insert, delete, hide, sort. Rows
 * and columns are ids in the document, so each of these writes only the
 * entries of the lines it adds, deletes or moves; the cursor, an open edit
 * and every formula follow their lines by id (``SpreadsheetFileEditor``).
 */
export const useSpreadsheetStructure = ({
  readOnly,
  doc,
  activeSheet,
  cells,
  formatting,
  widgets,
  tables,
  filterPanels,
  dataBars,
  rows,
  filtered,
  focus,
  grid,
  setSel,
  dropClip,
}: UseSpreadsheetStructureArgs) => {
  const { t } = useTranslation("files");
  const sheetId = activeSheet?.id ?? null;

  // Sort the whole sheet by a column. Rows are reordered as records: their
  // cells, styles, row formatting and the formulas pointing at them all
  // travel with the row. Frozen header rows stay pinned (the sort starts
  // below them). By a column of a table, only the table's own cells move,
  // between its header and its total.
  const sortColumn = useCallback(
    (col: number, direction: SortDirection) => {
      if (readOnly || !sheetId) return;
      const inColumn = Object.values(tables).filter((table) => {
        const { c1, c2 } = tableRange(table);
        return col >= c1 && col <= c2;
      });
      const table =
        inColumn.find((each) => rangeContains(tableRange(each), focus.row, focus.col)) ??
        inColumn[0];
      if (table) {
        const body = tableBody(table);
        const merged = Object.entries(formatting.merges).some(([key, span]) => {
          const [r1, c1] = parseKey(key) ?? [0, 0];
          const block = { r1, c1, r2: r1 + span.rows - 1, c2: c1 + span.cols - 1 };
          return rangesOverlap(block, body);
        });
        if (merged) {
          toast.info(t("spreadsheet.table.sortMergedBlocked"));
          return;
        }
        dropClip();
        const sorted = sortedTable(table, cells, formatting.cellStyles, rows, col, direction);
        if (!sorted) return;
        doc.transact(() => {
          writeCells(doc, sheetId, sorted.cells, SPREADSHEET_ORIGINS.SORT);
          for (const [key, format] of sorted.formats) {
            writeFormats(doc, sheetId, "cellStyles", [key], () => format, SPREADSHEET_ORIGINS.SORT);
          }
        }, SPREADSHEET_ORIGINS.SORT);
        return;
      }
      // Moving the rows of a merged block one by one would tear it apart.
      const torn = Object.entries(formatting.merges).some(
        ([key, span]) =>
          span.rows > 1 && Number(key.split(":")[0]) + span.rows > formatting.frozen.rows
      );
      if (torn) {
        toast.info(t("spreadsheet.sortMergedBlocked"));
        return;
      }
      dropClip();
      const order = sortSheetByColumn(cells, formatting.cellStyles, formatting.rows, {
        column: col,
        direction,
        startRow: formatting.frozen.rows,
      });
      if (!order) return;
      doc.transact(() => {
        reorderLines(doc, sheetId, "row", order, SPREADSHEET_ORIGINS.SORT);
        // What is placed over the cells isn't in a row, so it
        // stays where it was.
        for (const [id, widget] of Object.entries(widgets)) {
          writeWidget(doc, sheetId, id, { range: widgetRange(widget) }, SPREADSHEET_ORIGINS.SORT);
        }
        for (const [id, each] of Object.entries(tables)) {
          writeTable(doc, sheetId, id, { range: tableRange(each) }, SPREADSHEET_ORIGINS.SORT);
        }
        for (const [id, panel] of Object.entries(filterPanels)) {
          const range = filterPanelRange(panel);
          writeFilterPanel(doc, sheetId, id, { range }, SPREADSHEET_ORIGINS.SORT);
        }
        for (const [id, bars] of Object.entries(dataBars)) {
          writeDataBars(doc, sheetId, id, { range: dataBarsRange(bars) }, SPREADSHEET_ORIGINS.SORT);
        }
      }, SPREADSHEET_ORIGINS.SORT);
    },
    [
      readOnly,
      sheetId,
      cells,
      formatting,
      widgets,
      tables,
      filterPanels,
      dataBars,
      rows,
      focus,
      doc,
      dropClip,
      t,
    ]
  );

  // Insert ``count`` lines before (left/above, at the band start) or after
  // (right/below, just past the band end) the band. After a table's last one,
  // the table takes them in, unless they are rows under its total.
  const insertLines = useCallback(
    (axis: LineAxis, band: LineBand, count: number, after: boolean) => {
      if (readOnly || !sheetId) return;
      const at = after ? band.start + band.count : band.start;
      doc.transact(() => {
        if (!insertDocLines(doc, sheetId, axis, at, count, SPREADSHEET_ORIGINS.STRUCTURE)) {
          // Something would be pushed past the last row or column there can be.
          toast.info(
            t(axis === "row" ? "spreadsheet.maxRowsReached" : "spreadsheet.maxColumnsReached")
          );
          return;
        }
        if (!after) return;
        for (const [id, table] of Object.entries(tables)) {
          const range = tableRange(table);
          const grown: CellRange | null =
            axis === "col"
              ? range.c2 + 1 === at
                ? { ...range, c2: range.c2 + count }
                : null
              : range.r2 + 1 === at && !table.totalRow
                ? { ...range, r2: range.r2 + count }
                : null;
          if (grown) writeTable(doc, sheetId, id, { range: grown }, SPREADSHEET_ORIGINS.STRUCTURE);
        }
      }, SPREADSHEET_ORIGINS.STRUCTURE);
    },
    [readOnly, sheetId, tables, doc, t]
  );

  const deleteLines = useCallback(
    (axis: LineAxis, band: LineBand) => {
      if (readOnly || !sheetId) return;
      doc.transact(() => {
        for (const { start, count } of axis === "row" ? runsLeft(band, filtered) : [band]) {
          deleteDocLines(doc, sheetId, axis, start, count, SPREADSHEET_ORIGINS.STRUCTURE);
        }
      }, SPREADSHEET_ORIGINS.STRUCTURE);
    },
    [readOnly, sheetId, doc, filtered]
  );

  // Hiding is formatting, not deletion: the cells keep their values, keep
  // being read by formulas, and keep their place in the coordinate space.
  // Only the drawing and the cursor skip them.
  const setLinesHidden = useCallback(
    (axis: LineAxis, band: LineBand, hidden: boolean) => {
      if (readOnly) return;
      formatting.batch(() => {
        for (let i = band.start; i < band.start + band.count; i++) {
          if (axis === "row") formatting.updateRow(i, { hidden });
          else formatting.updateColumn(i, { hidden });
        }
      });
      // The cursor can't stay on a line that is no longer drawn.
      if (!hidden) return;
      setSel((p) => {
        const inBand = (i: number) => i >= band.start && i < band.start + band.count;
        if (axis === "row" ? !inBand(p.focus.row) : !inBand(p.focus.col)) return p;
        const focus = grid.step(p.focus, axis === "row" ? 1 : 0, axis === "row" ? 0 : 1);
        return { anchor: focus, focus, mode: "range" };
      });
    },
    [readOnly, formatting, grid, setSel]
  );

  const hiddenRowIndexes = useMemo(
    () =>
      Object.entries(formatting.rows)
        .filter(([, fmt]) => fmt?.hidden)
        .map(([index]) => Number(index)),
    [formatting.rows]
  );
  const hiddenColIndexes = useMemo(
    () =>
      Object.entries(formatting.columns)
        .filter(([, fmt]) => fmt?.hidden)
        .map(([index]) => Number(index)),
    [formatting.columns]
  );

  const unhideAll = useCallback(
    (axis: LineAxis) => {
      if (readOnly) return;
      const indexes = axis === "row" ? hiddenRowIndexes : hiddenColIndexes;
      formatting.batch(() => {
        for (const i of indexes) {
          if (axis === "row") formatting.updateRow(i, { hidden: false });
          else formatting.updateColumn(i, { hidden: false });
        }
      });
    },
    [readOnly, formatting, hiddenRowIndexes, hiddenColIndexes]
  );

  const hasHidden = useCallback(
    (axis: LineAxis) => (axis === "row" ? hiddenRowIndexes : hiddenColIndexes).length > 0,
    [hiddenRowIndexes, hiddenColIndexes]
  );

  return { sortColumn, insertLines, deleteLines, setLinesHidden, unhideAll, hasHidden };
};
