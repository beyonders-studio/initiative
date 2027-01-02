import { useCallback, useEffect, useMemo, useState } from "react";
import type * as Y from "yjs";

import type { SpreadsheetContent } from "@/lib/spreadsheet/content";
import type { CellValue } from "@/lib/spreadsheet/coords";
import { isFormula } from "@/lib/spreadsheet/formula-refs";
import { SPREADSHEET_ORIGINS } from "@/lib/spreadsheet/origins";
import {
  MAX_SHEETS,
  newSheetId,
  nextSheetName,
  type SheetId,
  type SheetMeta,
  sanitizeSheetName,
  sheetNameKey,
  uniqueSheetName,
} from "@/lib/spreadsheet/sheets";
import { renameInFormula, tableNameKey } from "@/lib/spreadsheet/table-refs";
import { nameTables } from "@/lib/spreadsheet/tables";
import {
  copySheet,
  ensureSheetContainer,
  ensureWorkbook,
  extentOf,
  isPlacedKey,
  readCellAt,
  readSheetOrder,
  readSheetView,
  readTableStyles,
  renderContent,
  type SheetView,
  sheetsRoot,
  workbookFormulas,
  writeSheetMeta,
  writeWorkbook,
} from "@/lib/spreadsheet/workbookDoc";
import type { OwnTableStyles } from "@/ui/table-style";

/**
 * The workbook level of a spreadsheet file: which sheets exist, what
 * they're called, what order the tabs sit in — and, because a formula can
 * reach across sheets, every sheet's view at once (by position, formulas in
 * A1; ``workbookDoc.ts``).
 *
 * The views are kept up to date as the document changes, as cheaply as each
 * change allows: a cell edit patches the cells it touched, a format change
 * re-reads that sheet's formats, and only a change to which lines exist or
 * what sheets are called re-reads every sheet (their formulas show positions
 * and names).
 */
export interface SpreadsheetSheetsStore {
  /** Sheets in tab order. Never empty once the doc is bootstrapped. */
  sheets: SheetMeta[];
  /** Every sheet's view, keyed by sheet id. */
  views: Map<SheetId, SheetView>;
  /** Table styles the workbook has of its own. */
  tableStyles: OwnTableStyles;
  /** Every sheet's cells, keyed by sheet id — the evaluator's workbook. */
  cellsBySheet: Map<SheetId, Map<string, CellValue>>;
  /** Bumped on any change anywhere in the workbook. */
  version: number;
  /** Append a sheet after ``afterId`` (or at the end) and return its id.
   *  Returns ``null`` at {@link MAX_SHEETS}. */
  addSheet: (afterId?: SheetId) => SheetId | null;
  /** Rename a sheet. Formulas keep pointing at it: they name sheets by id.
   *  Returns the name actually applied (sanitized and de-duplicated), or
   *  ``null`` if nothing changed. */
  renameSheet: (id: SheetId, name: string) => string | null;
  /** Delete a sheet. Refuses to remove the last one. */
  deleteSheet: (id: SheetId) => boolean;
  /** Show or hide a sheet's tab. Refuses to hide the last visible one —
   *  a workbook with nothing to show has nothing to render. */
  setSheetHidden: (id: SheetId, hidden: boolean) => boolean;
  /** Move a sheet ``delta`` positions in the tab order. */
  moveSheet: (id: SheetId, delta: number) => void;
  /** Copy a sheet (content, formatting, formulas verbatim) in right after
   *  the original. Returns the new id. */
  duplicateSheet: (id: SheetId) => SheetId | null;
  /** Add whole sheets, content and all, as new tabs. Reports the ids added
   *  and how many the workbook had no room for, so a partial import is never
   *  announced as a whole one. */
  importSheets: (file: ImportedSheets) => {
    added: SheetId[];
    skipped: number;
  };
  /** The whole workbook as saved content. */
  snapshot: () => SpreadsheetContent;
}

/** What a file brings: its sheets, and the table styles they use of its own. */
export type ImportedSheets = Pick<SpreadsheetContent, "sheets" | "tableStyles">;

/** Rewrite ``order`` so the tabs are 0..n-1 in ``ids`` order. Must run
 *  inside a transaction. */
const renumber = (doc: Y.Doc, ids: SheetId[]): void => {
  ids.forEach((id, index) => {
    writeSheetMeta(doc, id, { order: index });
  });
};

const readViews = (doc: Y.Doc, order: SheetMeta[]): Map<SheetId, SheetView> => {
  const formulas = workbookFormulas(doc, order);
  return new Map(order.map((s) => [s.id, readSheetView(doc, s.id, formulas(s.id))]));
};

const sameJson = (a: unknown, b: unknown): boolean => JSON.stringify(a) === JSON.stringify(b);

const sameSheets = (a: SheetMeta[], b: SheetMeta[]): boolean =>
  a.length === b.length &&
  a.every(
    (s, i) => s.id === b[i].id && s.name === b[i].name && Boolean(s.hidden) === Boolean(b[i].hidden)
  );

/** Meta fields that reach other sheets: formulas show sheet names, and the
 *  tab strip shows all three. */
const WORKBOOK_META = ["name", "order", "hidden"];

interface UseSpreadsheetSheetsArgs {
  yDoc: Y.Doc | null;
  /** Parsed content, used only to seed a doc that has no workbook yet. */
  initialContent: SpreadsheetContent;
  /** Gate for the one-shot seed. A collaborative doc must not be seeded
   *  before the provider's initial sync completes: the doc looks empty
   *  only because the server state hasn't arrived yet, and seeding it
   *  from the (possibly stale) REST snapshot creates writes concurrent
   *  with everything other users did since — which last-write-wins can
   *  resolve in the stale seed's favor, for every connected client.
   *  Pass ``false`` until the provider reports synced; defaults to
   *  ``true`` for local (non-collaborative) docs. */
  seedAllowed?: boolean;
}

export const useSpreadsheetSheets = ({
  yDoc,
  initialContent,
  seedAllowed = true,
}: UseSpreadsheetSheetsArgs): SpreadsheetSheetsStore => {
  // Seeding runs during render, not in an effect, because the per-sheet
  // hooks called after this one read the views during *their* render — an
  // effect would leave them pointed at nothing for the first frame.
  // ``ensureWorkbook`` returns immediately once the doc is current, so a
  // re-render (or StrictMode's double invoke) costs nothing.
  useMemo(() => {
    if (seedAllowed) ensureWorkbook(yDoc, initialContent);
  }, [yDoc, initialContent, seedAllowed]);

  const [sheets, setSheets] = useState<SheetMeta[]>(() => readSheetOrder(yDoc));
  const [views, setViews] = useState<Map<SheetId, SheetView>>(() =>
    yDoc ? readViews(yDoc, readSheetOrder(yDoc)) : new Map()
  );
  const [tableStyles, setTableStyles] = useState(() => readTableStyles(yDoc));
  const [version, setVersion] = useState(0);

  useEffect(() => {
    if (!yDoc) return;
    const root = sheetsRoot(yDoc);
    const reread = () => {
      const order = readSheetOrder(yDoc);
      setSheets((prev) => (sameSheets(prev, order) ? prev : order));
      setViews(readViews(yDoc, order));
      setTableStyles(readTableStyles(yDoc));
    };

    const handler = (events: Y.YEvent<Y.AbstractType<unknown>>[]) => {
      // ``path`` is relative to the root: the sheet id, then the map. Which
      // lines exist and what sheets are called shape every formula, so a
      // change to either re-reads everything; the rest stays in its sheet.
      const cellKeys = new Map<SheetId, Set<string>>();
      const formats = new Set<SheetId>();
      let everything = false;
      for (const event of events) {
        const [id, part] = event.path as [SheetId | undefined, string | undefined];
        // A widget or a table placed or removed is a key of its sheet's container.
        if (
          id !== undefined &&
          part === undefined &&
          Array.from(event.keys.keys()).every(isPlacedKey)
        ) {
          formats.add(id);
        } else if (
          id === undefined ||
          part === undefined ||
          part === "rowOrder" ||
          part === "colOrder"
        ) {
          everything = true;
        } else if (part === "cells") {
          const keys = cellKeys.get(id) ?? new Set<string>();
          for (const key of event.keys.keys()) keys.add(key);
          cellKeys.set(id, keys);
        } else if (part === "meta" && WORKBOOK_META.some((key) => event.keys.has(key))) {
          everything = true;
        } else {
          formats.add(id);
        }
      }
      // Only real changes bump the version. Adoption must not, or opening a
      // file would arm the autosave timer with no user interaction.
      setVersion((v) => v + 1);
      if (everything) {
        reread();
        return;
      }
      setViews((prev) => {
        const formulas = workbookFormulas(yDoc);
        const next = new Map(prev);
        for (const id of formats) {
          const was = prev.get(id);
          const view = readSheetView(yDoc, id, formulas(id));
          // Lines and cells didn't change: keep them, so whatever follows
          // their identity (the evaluator, the cursor) is left alone.
          next.set(
            id,
            was
              ? {
                  ...view,
                  rowAxis: was.rowAxis,
                  colAxis: was.colAxis,
                  cells: was.cells,
                  extent: was.extent,
                }
              : view
          );
        }
        for (const [id, keys] of cellKeys) {
          const view = next.get(id);
          if (!view) continue;
          const cells = new Map(view.cells);
          const added: string[] = [];
          for (const key of keys) {
            const cell = readCellAt(yDoc, id, key, view, formulas(id));
            if (!cell) continue;
            if (cell.value === null) cells.delete(cell.at);
            else {
              cells.set(cell.at, cell.value);
              added.push(cell.at);
            }
          }
          // The extent only grows here; a full re-read settles a shrink.
          next.set(id, { ...view, cells, extent: extentOf(added, view.extent) });
        }
        return next;
      });
    };

    // The layout's version changes once, when a document from before ids is
    // converted: every formula reads differently after it. Table styles are
    // kept beside it.
    const layout = yDoc.getMap("workbook");
    root.observeDeep(handler);
    layout.observe(reread);
    // A doc swap (provider reconnect) hands us a different, already-seeded
    // tree; adopt it rather than waiting for the first edit.
    reread();
    return () => {
      root.unobserveDeep(handler);
      layout.unobserve(reread);
    };
  }, [yDoc]);

  const cellsBySheet = useMemo(
    () => new Map(Array.from(views, ([id, view]) => [id, view.cells])),
    [views]
  );

  const addSheet = useCallback(
    (afterId?: SheetId): SheetId | null => {
      if (!yDoc) return null;
      const current = readSheetOrder(yDoc);
      if (current.length >= MAX_SHEETS) return null;
      const id = newSheetId();
      const name = nextSheetName(current.map((s) => s.name));
      const at = afterId ? current.findIndex((s) => s.id === afterId) : -1;
      const ids = current.map((s) => s.id);
      ids.splice(at < 0 ? ids.length : at + 1, 0, id);
      yDoc.transact(() => {
        ensureSheetContainer(yDoc, id);
        writeSheetMeta(yDoc, id, { name });
        renumber(yDoc, ids);
      }, SPREADSHEET_ORIGINS.SHEET_ADD);
      return id;
    },
    [yDoc]
  );

  const renameSheet = useCallback(
    (id: SheetId, raw: string): string | null => {
      if (!yDoc) return null;
      const current = readSheetOrder(yDoc);
      const target = current.find((s) => s.id === id);
      if (!target) return null;
      const cleaned = sanitizeSheetName(raw);
      if (!cleaned) return null;
      const others = current.filter((s) => s.id !== id).map((s) => s.name);
      const name = uniqueSheetName(cleaned, others);
      if (sheetNameKey(name) === sheetNameKey(target.name) && name === target.name) return null;
      yDoc.transact(() => writeSheetMeta(yDoc, id, { name }), SPREADSHEET_ORIGINS.SHEET_RENAME);
      return name;
    },
    [yDoc]
  );

  const deleteSheet = useCallback(
    (id: SheetId): boolean => {
      if (!yDoc) return false;
      const current = readSheetOrder(yDoc);
      if (current.length <= 1 || !current.some((s) => s.id === id)) return false;
      yDoc.transact(() => {
        sheetsRoot(yDoc).delete(id);
        renumber(
          yDoc,
          current.filter((s) => s.id !== id).map((s) => s.id)
        );
      }, SPREADSHEET_ORIGINS.SHEET_DELETE);
      return true;
    },
    [yDoc]
  );

  const setSheetHidden = useCallback(
    (id: SheetId, hidden: boolean): boolean => {
      if (!yDoc) return false;
      const current = readSheetOrder(yDoc);
      if (!current.some((s) => s.id === id)) return false;
      const visibleAfter = current.filter((s) => (s.id === id ? !hidden : !s.hidden));
      if (visibleAfter.length === 0) return false;
      yDoc.transact(() => writeSheetMeta(yDoc, id, { hidden }), SPREADSHEET_ORIGINS.SHEET_HIDDEN);
      return true;
    },
    [yDoc]
  );

  const moveSheet = useCallback(
    (id: SheetId, delta: number) => {
      if (!yDoc) return;
      const ids = readSheetOrder(yDoc).map((s) => s.id);
      const from = ids.indexOf(id);
      if (from < 0) return;
      const to = Math.max(0, Math.min(ids.length - 1, from + delta));
      if (to === from) return;
      ids.splice(to, 0, ...ids.splice(from, 1));
      yDoc.transact(() => renumber(yDoc, ids), SPREADSHEET_ORIGINS.SHEET_MOVE);
    },
    [yDoc]
  );

  const importSheets = useCallback(
    ({ sheets: brought, tableStyles: looks = {} }: ImportedSheets) => {
      if (!yDoc || brought.length === 0) return { added: [], skipped: 0 };
      const current = readSheetOrder(yDoc);
      const room = Math.max(MAX_SHEETS - current.length, 0);
      const skipped = Math.max(brought.length - room, 0);
      if (room <= 0) return { added: [], skipped };

      // Ids are minted here rather than taken from the file, so an imported
      // sheet can never land on top of one already open; a name already
      // taken gets a free variant. The file's formulas keep meaning the
      // file's own sheets, under whatever names they had to take.
      const taken = current.map((s) => s.name);
      // So do its tables, and a style of its own that is not the one the
      // workbook has by its name.
      const held = [...readViews(yDoc, current).values()].flatMap(({ tables }) =>
        Object.values(tables).flatMap(({ name }) => (name ? [tableNameKey(name)] : []))
      );
      const named = nameTables(brought.slice(0, room), new Set(held));
      const styles = readTableStyles(yDoc);
      const styleNames = new Map<string, string>();
      for (const [look, parts] of Object.entries(looks)) {
        let free = look;
        for (let n = 2; styles[free] && !sameJson(styles[free], parts); n++) free = `${look} ${n}`;
        styles[free] = parts;
        styleNames.set(look, free);
      }
      // Last first: one's new name can be what a later one was called.
      const renames = [...named.renamed].reverse();
      const renamed = (formula: string) => {
        let out = formula;
        for (const [table, name] of renames) out = renameInFormula(out, { table, name }, false);
        return out;
      };
      const names = new Map<string, SheetId>();
      const sheets = named.sheets.map((sheet) => {
        const id = newSheetId();
        const name = uniqueSheetName(sheet.name, taken);
        taken.push(name);
        names.set(sheetNameKey(sheet.name), id);
        return {
          ...sheet,
          id,
          name,
          cells: Object.fromEntries(
            Object.entries(sheet.cells).map(([at, value]) => [
              at,
              renames.length > 0 && isFormula(value) ? renamed(value) : value,
            ])
          ),
          tables: Object.fromEntries(
            Object.entries(sheet.tables ?? {}).map(([tableId, table]) => [
              tableId,
              { ...table, style: styleNames.get(table.style ?? "") ?? table.style },
            ])
          ),
        };
      });
      // One transaction for the whole file: peers receive the import as a
      // single change, and it is one thing to undo however many tabs it
      // brought.
      writeWorkbook(yDoc, sheets, {
        replace: false,
        firstOrder: current.length,
        names,
        tableStyles: styles,
        origin: SPREADSHEET_ORIGINS.IMPORT,
      });
      return { added: sheets.map((s) => s.id), skipped };
    },
    [yDoc]
  );

  const duplicateSheet = useCallback(
    (id: SheetId): SheetId | null => {
      if (!yDoc) return null;
      const current = readSheetOrder(yDoc);
      if (current.length >= MAX_SHEETS) return null;
      const original = current.find((s) => s.id === id);
      if (!original) return null;
      const copyId = newSheetId();
      const name = uniqueSheetName(
        `${original.name} copy`,
        current.map((s) => s.name)
      );
      const ids = current.map((s) => s.id);
      ids.splice(ids.indexOf(id) + 1, 0, copyId);
      yDoc.transact(() => {
        copySheet(yDoc, id, copyId);
        writeSheetMeta(yDoc, copyId, { name, hidden: false });
        renumber(yDoc, ids);
      }, SPREADSHEET_ORIGINS.SHEET_DUPLICATE);
      return copyId;
    },
    [yDoc]
  );

  const snapshot = useCallback(
    (): SpreadsheetContent =>
      yDoc ? renderContent(yDoc) : { schema_version: 3, kind: "spreadsheet", sheets: [] },
    [yDoc]
  );

  return {
    sheets,
    views,
    tableStyles,
    cellsBySheet,
    version,
    addSheet,
    renameSheet,
    deleteSheet,
    setSheetHidden,
    moveSheet,
    duplicateSheet,
    importSheets,
    snapshot,
  };
};
