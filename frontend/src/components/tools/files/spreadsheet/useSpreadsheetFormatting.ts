import { useCallback } from "react";
import type * as Y from "yjs";

import type { CellSpan } from "@/lib/spreadsheet/content";
import type { CellRange } from "@/lib/spreadsheet/coords";
import { SPREADSHEET_ORIGINS } from "@/lib/spreadsheet/origins";
import type { SheetId } from "@/lib/spreadsheet/sheets";
import {
  type CellFmt,
  type ColumnFmt,
  type NumberFormat,
  type RowFmt,
  type SpreadsheetFormatting,
  sanitizeCellFmt,
  sanitizeColumnFmt,
  sanitizeRowFmt,
} from "@/lib/spreadsheet/styles";
import {
  type FormatPart,
  type SheetView,
  writeFormats,
  writeFrozen,
  writeMerge,
} from "@/lib/spreadsheet/workbookDoc";
import type { CellStyle } from "@/ui/cell-format";

/**
 * One sheet's formatting, by position: per-column, per-row and per-cell
 * style and number format, the frozen panes and the merged blocks. Reads come
 * from the sheet's view (``useSpreadsheetSheets``); writes go to the entries
 * of the lines there now.
 *
 * Parallel to — deliberately not merged into — ``useSpreadsheetCells.ts``.
 * Cells are a hot path of scalar writes; formatting is bursty struct
 * writes. Each entry is a small plain JSON object replaced wholesale.
 *
 * Mutators do a **read-merge-write** inside one ``yDoc.transact`` so a
 * concurrent edit to a *different* field of the same column/row isn't
 * clobbered (narrows the last-write-wins window to truly-concurrent
 * same-field edits).
 */
export interface SpreadsheetFormattingStore extends SpreadsheetFormatting {
  /** Merge a patch into a column entry. ``null`` deletes the entry.
   *  ``patch.style`` shallow-merges into the existing style; a style
   *  property set to ``undefined`` removes just that property. */
  updateColumn: (col: number, patch: ColumnPatch | null) => void;
  updateRow: (row: number, patch: RowPatch | null) => void;
  updateCell: (row: number, col: number, patch: CellPatch | null) => void;
  setFrozen: (next: { rows: number; cols: number }) => void;
  /** Merged blocks, by their top-left cell. */
  merges: Record<string, CellSpan>;
  /** Merge a block's cells into one, or unmerge every block anchored in it. */
  setMerged: (range: CellRange, merged: boolean) => void;
  /** Run several mutators as one collaborative transaction / undo step.
   *  The per-mutator ``transact`` calls flatten into this outer one, so
   *  applying a style to a whole selection is a single broadcast. */
  batch: (fn: () => void) => void;
}

export interface ColumnPatch {
  width?: number;
  format?: NumberFormat | null;
  style?: Partial<CellStyle>;
  hidden?: boolean;
}
export interface RowPatch {
  height?: number;
  style?: Partial<CellStyle>;
  hidden?: boolean;
}
export interface CellPatch {
  format?: NumberFormat | null;
  style?: Partial<CellStyle>;
}

/** Shallow-merge a style patch; ``undefined`` values remove their key. */
const mergeStyle = (
  base: CellStyle | undefined,
  patch: Partial<CellStyle> | undefined
): Record<string, unknown> | undefined => {
  if (patch === undefined) return base as Record<string, unknown> | undefined;
  const merged: Record<string, unknown> = { ...(base ?? {}) };
  for (const [k, v] of Object.entries(patch)) {
    if (v === undefined) delete merged[k];
    else merged[k] = v;
  }
  return merged;
};

const applyColumnPatch = (
  prev: ColumnFmt | undefined,
  patch: ColumnPatch
): ColumnFmt | undefined => {
  const draft: Record<string, unknown> = { ...(prev ?? {}) };
  if ("width" in patch) draft.width = patch.width;
  if ("format" in patch) {
    if (patch.format == null) delete draft.format;
    else draft.format = patch.format;
  }
  if ("style" in patch) draft.style = mergeStyle(prev?.style, patch.style);
  // ``hidden: false`` removes the flag rather than storing it, so an
  // unhidden line leaves nothing behind in the saved workbook.
  if ("hidden" in patch) {
    if (patch.hidden) draft.hidden = true;
    else delete draft.hidden;
  }
  return sanitizeColumnFmt(draft);
};

const applyRowPatch = (prev: RowFmt | undefined, patch: RowPatch): RowFmt | undefined => {
  const draft: Record<string, unknown> = { ...(prev ?? {}) };
  if ("height" in patch) draft.height = patch.height;
  if ("style" in patch) draft.style = mergeStyle(prev?.style, patch.style);
  if ("hidden" in patch) {
    if (patch.hidden) draft.hidden = true;
    else delete draft.hidden;
  }
  return sanitizeRowFmt(draft);
};

const applyCellPatch = (prev: CellFmt | undefined, patch: CellPatch): CellFmt | undefined => {
  const draft: Record<string, unknown> = { ...(prev ?? {}) };
  if ("format" in patch) {
    if (patch.format == null) delete draft.format;
    else draft.format = patch.format;
  }
  if ("style" in patch) draft.style = mergeStyle(prev?.style, patch.style);
  return sanitizeCellFmt(draft);
};

interface UseSpreadsheetFormattingArgs {
  yDoc: Y.Doc;
  /** The sheet on screen, or ``null`` before the workbook is bootstrapped. */
  sheetId: SheetId | null;
  view: SheetView | undefined;
}

const NO_MERGES: Record<string, CellSpan> = {};

const NO_FORMATTING: SpreadsheetFormatting = {
  columns: {},
  rows: {},
  cellStyles: {},
  frozen: { rows: 0, cols: 0 },
};

export const useSpreadsheetFormatting = ({
  yDoc,
  sheetId,
  view,
}: UseSpreadsheetFormattingArgs): SpreadsheetFormattingStore => {
  const formatting = view?.formatting ?? NO_FORMATTING;
  const merges = view?.merges ?? NO_MERGES;

  const write = useCallback(
    (part: FormatPart, at: string, next: (prev: unknown) => unknown) => {
      if (sheetId) writeFormats(yDoc, sheetId, part, [at], next, SPREADSHEET_ORIGINS.FMT_EDIT);
    },
    [yDoc, sheetId]
  );

  const updateColumn = useCallback(
    (col: number, patch: ColumnPatch | null) =>
      write("columns", String(col), (prev) =>
        patch === null ? undefined : applyColumnPatch(prev as ColumnFmt | undefined, patch)
      ),
    [write]
  );

  const updateRow = useCallback(
    (row: number, patch: RowPatch | null) =>
      write("rows", String(row), (prev) =>
        patch === null ? undefined : applyRowPatch(prev as RowFmt | undefined, patch)
      ),
    [write]
  );

  const updateCell = useCallback(
    (row: number, col: number, patch: CellPatch | null) =>
      write("cellStyles", `${row}:${col}`, (prev) =>
        patch === null ? undefined : applyCellPatch(prev as CellFmt | undefined, patch)
      ),
    [write]
  );

  const setFrozen = useCallback(
    (next: { rows: number; cols: number }) => {
      if (sheetId) writeFrozen(yDoc, sheetId, next, SPREADSHEET_ORIGINS.FMT_EDIT);
    },
    [yDoc, sheetId]
  );

  const setMerged = useCallback(
    (range: CellRange, merged: boolean) => {
      if (sheetId) writeMerge(yDoc, sheetId, range, merged, SPREADSHEET_ORIGINS.FMT_EDIT);
    },
    [yDoc, sheetId]
  );

  const batch = useCallback(
    (fn: () => void) => yDoc.transact(fn, SPREADSHEET_ORIGINS.FMT_BATCH),
    [yDoc]
  );

  return {
    ...formatting,
    merges,
    updateColumn,
    updateRow,
    updateCell,
    setFrozen,
    setMerged,
    batch,
  };
};
