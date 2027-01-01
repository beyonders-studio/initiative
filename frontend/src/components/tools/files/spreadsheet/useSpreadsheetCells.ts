import { useCallback, useMemo, useState } from "react";
import type * as Y from "yjs";

import { DEFAULT_COLS, DEFAULT_ROWS } from "@/lib/spreadsheet/bounds";
import { widgetRange } from "@/lib/spreadsheet/content";
import { type CellValue, keyOf, parseKey, rangeContains } from "@/lib/spreadsheet/coords";
import type { CellInput } from "@/lib/spreadsheet/csv";
import { dataBarsRange } from "@/lib/spreadsheet/dataBars";
import { SPREADSHEET_ORIGINS } from "@/lib/spreadsheet/origins";
import type { SheetId } from "@/lib/spreadsheet/sheets";
import { type CellFmt, resolveCellFormat, sanitizeCellFmt } from "@/lib/spreadsheet/styles";
import { grownTables, tableRange } from "@/lib/spreadsheet/tables";
import {
  type SheetView,
  writeCells,
  writeDataBars,
  writeFormats,
  writeTable,
} from "@/lib/spreadsheet/workbookDoc";

/**
 * Write access to one sheet's cells by position, plus its grid dimensions.
 *
 * Reads come from ``useSpreadsheetSheets``, which keeps every sheet's view
 * (a formula can reach across sheets, so something has to). This hook owns
 * the *writes* for the sheet on screen — and, because a formula edit can land
 * on a sheet the user isn't looking at, the ``…On`` variants that target any
 * sheet by id. Each write is one transaction, so peers receive a single
 * update however many cells it touched, and the document turns positions
 * into the ids of the lines there now.
 *
 * Every write to a cell comes through here, so here is where the cells under
 * a widget take none: typing, pasting, filling and clearing pass over them.
 * What they already hold stays, and formulas still read it.
 *
 * Dimensions are a hybrid on purpose. The persisted value lives in the
 * sheet's ``meta`` map and only structural operations write it; scroll- and
 * cell-driven *growth* is local, because broadcasting it would mean one
 * peer's scrolling restarted every other peer's autosave debounce, and
 * because every peer's grow rule derives the same answer from the shared
 * cells anyway.
 */
export interface SpreadsheetCellsStore {
  dimensions: { rows: number; cols: number };
  setCell: (row: number, col: number, value: CellValue) => void;
  setDimensions: (next: { rows: number; cols: number }) => void;
  bulkUpdate: (mutator: (draft: Map<string, CellValue>) => void) => void;
  /** Write what was typed or pasted, by ``"r:c"``: each value, and the number
   *  format it was written in (a date, an amount) unless the cell already
   *  shows that kind of value, so a date typed into a day-first column keeps
   *  the column's order. A table takes in the empty row under it as it is
   *  written in. */
  setInputsOn: (sheetId: SheetId, inputs: Iterable<[string, CellInput]>, origin?: string) => void;
}

interface UseSpreadsheetCellsArgs {
  yDoc: Y.Doc;
  /** The sheet on screen, or ``null`` before the workbook is bootstrapped. */
  sheetId: SheetId | null;
  views: Map<SheetId, SheetView>;
}

/** Whether a cell of ``view``, by ``"r:c"``, takes writes: none does under a
 *  widget. */
const writableIn = (view: SheetView | undefined): ((key: string) => boolean) => {
  const covered = Object.values(view?.widgets ?? {}).map(widgetRange);
  return (key) => {
    const at = parseKey(key);
    return !at || !covered.some((range) => rangeContains(range, at[0], at[1]));
  };
};

export const useSpreadsheetCells = ({
  yDoc,
  sheetId,
  views,
}: UseSpreadsheetCellsArgs): SpreadsheetCellsStore => {
  const persisted = (sheetId ? views.get(sheetId)?.dimensions : undefined) ?? {
    rows: DEFAULT_ROWS,
    cols: DEFAULT_COLS,
  };

  // Local-only growth, scoped to the sheet it was measured on so switching
  // tabs doesn't carry one sheet's scroll extent onto another.
  const [grown, setGrown] = useState<{ sheetId: SheetId; rows: number; cols: number } | null>(null);

  const { rows: persistedRows, cols: persistedCols } = persisted;
  const dimensions = useMemo(() => {
    if (!grown || grown.sheetId !== sheetId) return { rows: persistedRows, cols: persistedCols };
    return {
      rows: Math.max(persistedRows, grown.rows),
      cols: Math.max(persistedCols, grown.cols),
    };
  }, [persistedRows, persistedCols, grown, sheetId]);

  const setDimensions = useCallback(
    (next: { rows: number; cols: number }) => {
      if (!sheetId) return;
      setGrown((prev) =>
        prev && prev.sheetId === sheetId && prev.rows === next.rows && prev.cols === next.cols
          ? prev
          : { sheetId, rows: next.rows, cols: next.cols }
      );
    },
    [sheetId]
  );

  const setCell = useCallback(
    (row: number, col: number, value: CellValue) => {
      const key = keyOf(row, col);
      if (!sheetId || !writableIn(views.get(sheetId))(key)) return;
      writeCells(yDoc, sheetId, [[key, value]], SPREADSHEET_ORIGINS.EDIT);
    },
    [yDoc, sheetId, views]
  );

  const bulkUpdate = useCallback(
    (mutator: (draft: Map<string, CellValue>) => void) => {
      const prev = sheetId ? views.get(sheetId)?.cells : undefined;
      if (!sheetId || !prev) return;
      // The mutator works on a plain copy; only the cells it actually
      // changed are written, so peers don't receive N writes for a block
      // that was mostly unchanged.
      const next = new Map(prev);
      mutator(next);
      const writes: [string, CellValue][] = [];
      for (const [key, value] of next) if (prev.get(key) !== value) writes.push([key, value]);
      for (const key of prev.keys()) if (!next.has(key)) writes.push([key, null]);
      const writable = writableIn(views.get(sheetId));
      writeCells(
        yDoc,
        sheetId,
        writes.filter(([key]) => writable(key)),
        SPREADSHEET_ORIGINS.BULK
      );
    },
    [yDoc, sheetId, views]
  );

  const setInputsOn = useCallback(
    (
      target: SheetId,
      inputs: Iterable<[string, CellInput]>,
      origin: string = SPREADSHEET_ORIGINS.EDIT
    ) => {
      const view = views.get(target);
      if (!view) return;
      const writable = writableIn(view);
      const list = [...inputs].filter(([key]) => writable(key));
      yDoc.transact(() => {
        writeCells(
          yDoc,
          target,
          list.map(([key, input]) => [key, input.value]),
          origin
        );
        const grownLooks = new Map<string, CellFmt>();
        const filled = list.filter(([, { value }]) => value !== null && value !== "");
        for (const [id, range] of grownTables(
          view.tables,
          view.cells,
          filled.map(([key]) => key)
        )) {
          writeTable(yDoc, target, id, { range }, origin);
          // Its new rows look as its last one does, and the data bars that
          // reached it reach them.
          const last = tableRange(view.tables[id]).r2;
          for (const [barsId, bars] of Object.entries(view.dataBars)) {
            const over = dataBarsRange(bars);
            if (over.r2 !== last || over.c1 < range.c1 || over.c2 > range.c2) continue;
            writeDataBars(yDoc, target, barsId, { range: { ...over, r2: range.r2 } }, origin);
          }
          for (let col = range.c1; col <= range.c2; col++) {
            const look = view.formatting.cellStyles[keyOf(last, col)];
            if (!look) continue;
            const below = Array.from({ length: range.r2 - last }, (_, n) =>
              keyOf(last + 1 + n, col)
            );
            writeFormats(yDoc, target, "cellStyles", below, (prev) => prev ?? look, origin);
            for (const key of below) grownLooks.set(key, look);
          }
        }
        for (const [key, { format }] of list) {
          const [row, col] = parseKey(key) ?? [-1, -1];
          const own = view.formatting.cellStyles[key];
          const shown =
            (own ? undefined : grownLooks.get(key)?.format) ??
            resolveCellFormat(row, col, view.formatting);
          // The kind of value the cell already shows keeps its own way of
          // showing it (a day-first date stays day-first); a currency typed
          // is that currency.
          const same =
            shown?.type === format?.type &&
            (shown?.type !== "currency" ||
              (format?.type === "currency" && shown.currency === format.currency));
          if (!format || same) continue;
          writeFormats(
            yDoc,
            target,
            "cellStyles",
            [key],
            (prev) =>
              sanitizeCellFmt({ ...(prev && typeof prev === "object" ? prev : {}), format }),
            origin
          );
        }
      }, origin);
    },
    [yDoc, views]
  );

  return { dimensions, setCell, setDimensions, bulkUpdate, setInputsOn };
};
