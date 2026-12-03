import { type Dispatch, type SetStateAction, useCallback, useMemo } from "react";
import { useTranslation } from "react-i18next";
import type * as Y from "yjs";

import { toast } from "@/lib/mascotToast";
import type { LineAxis } from "@/lib/spreadsheet/axis";
import type { SheetGrid } from "@/lib/spreadsheet/bounds";
import { type SheetWidget, widgetRange } from "@/lib/spreadsheet/content";
import type { CellValue } from "@/lib/spreadsheet/coords";
import { SPREADSHEET_ORIGINS } from "@/lib/spreadsheet/origins";
import type { SheetMeta } from "@/lib/spreadsheet/sheets";
import { type SortDirection, sortSheetByColumn } from "@/lib/spreadsheet/sort";
import {
  deleteLines as deleteDocLines,
  insertLines as insertDocLines,
  reorderLines,
  writeWidget,
} from "@/lib/spreadsheet/workbookDoc";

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
  grid,
  setSel,
  dropClip,
}: UseSpreadsheetStructureArgs) => {
  const { t } = useTranslation("files");
  const sheetId = activeSheet?.id ?? null;

  // Sort the whole sheet by a column. Rows are reordered as records: their
  // cells, styles, row formatting and the formulas pointing at them all
  // travel with the row. Frozen header rows stay pinned (the sort starts
  // below them).
  const sortColumn = useCallback(
    (col: number, direction: SortDirection) => {
      if (readOnly || !sheetId) return;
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
        // A widget sits over the cells rather than in a row, so it stays where
        // it was.
        for (const [id, widget] of Object.entries(widgets)) {
          writeWidget(doc, sheetId, id, { range: widgetRange(widget) }, SPREADSHEET_ORIGINS.SORT);
        }
      }, SPREADSHEET_ORIGINS.SORT);
    },
    [readOnly, sheetId, cells, formatting, widgets, doc, dropClip, t]
  );

  // Insert ``count`` lines before (left/above, at the band start) or after
  // (right/below, just past the band end) the band.
  const insertLines = useCallback(
    (axis: LineAxis, band: LineBand, count: number, after: boolean) => {
      if (readOnly || !sheetId) return;
      const at = after ? band.start + band.count : band.start;
      if (!insertDocLines(doc, sheetId, axis, at, count, SPREADSHEET_ORIGINS.STRUCTURE)) {
        // Something would be pushed past the last row or column there can be.
        toast.info(
          t(axis === "row" ? "spreadsheet.maxRowsReached" : "spreadsheet.maxColumnsReached")
        );
      }
    },
    [readOnly, sheetId, doc, t]
  );

  const deleteLines = useCallback(
    (axis: LineAxis, band: LineBand) => {
      if (readOnly || !sheetId) return;
      deleteDocLines(doc, sheetId, axis, band.start, band.count, SPREADSHEET_ORIGINS.STRUCTURE);
    },
    [readOnly, sheetId, doc]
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
