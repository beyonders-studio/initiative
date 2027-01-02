import { type ClipboardEvent, type CSSProperties, useCallback, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import type * as Y from "yjs";

import { toast } from "@/lib/mascotToast";
import type { LineMover } from "@/lib/spreadsheet/axis";
import { CEILING, type CellPos, type SheetGrid } from "@/lib/spreadsheet/bounds";
import {
  type Clip,
  type ClipMode,
  type ClipReader,
  clipFromSelection,
  clipMatchesClipboard,
  filledCells,
  type HtmlReader,
  placeClip,
  rangeToHtml,
  readHtmlTable,
} from "@/lib/spreadsheet/clipboard";
import { widgetRange } from "@/lib/spreadsheet/content";
import {
  type CellRange,
  type CellValue,
  cellRange,
  keyOf,
  parseKey,
  rangeContains,
  rangesOverlap,
} from "@/lib/spreadsheet/coords";
import {
  type CellInput,
  clipboardToCells,
  offsetCells,
  parseCellInput,
} from "@/lib/spreadsheet/csv";
import { type Evaluator, isFormula } from "@/lib/spreadsheet/formula";
import { showFormula, storeFormula, translateFormula } from "@/lib/spreadsheet/formula-refs";
import { SPREADSHEET_ORIGINS } from "@/lib/spreadsheet/origins";
import type { SheetId, SheetMeta } from "@/lib/spreadsheet/sheets";
import {
  type CellFmt,
  formatCellValue,
  formatStoredValue,
  resolveCellFmt,
  resolveCellFormat,
  resolveCellStyle,
} from "@/lib/spreadsheet/styles";
import type { tableLooks } from "@/lib/spreadsheet/tables";
import {
  followMovedCells,
  type SheetView,
  workbookFormulas,
  writeFormats,
  writeMerge,
} from "@/lib/spreadsheet/workbookDoc";
import {
  type CellStyle,
  portableStyle,
  sanitizeStyle,
  styleFromCss,
  styleToCss,
} from "@/ui/cell-format";
import { useFileTheme } from "@/ui/theme";

import type { SpreadsheetCellsStore } from "./useSpreadsheetCells";
import type { SpreadsheetFormattingStore } from "./useSpreadsheetFormatting";
import type { SpreadsheetSelection } from "./useSpreadsheetSelection";

/** ``cells`` with each formula put through ``rewrite``. */
const rewriteFormulas = (
  cells: Record<string, CellValue>,
  rewrite: (formula: string) => string
): Record<string, CellValue> =>
  Object.fromEntries(
    Object.entries(cells).map(([key, value]) => [key, isFormula(value) ? rewrite(value) : value])
  );

interface UseSpreadsheetClipboardArgs {
  readOnly: boolean;
  doc: Y.Doc;
  activeSheet: SheetMeta | undefined;
  cells: ReadonlyMap<string, CellValue>;
  evaluator: Evaluator;
  formatting: SpreadsheetFormattingStore;
  sel: SpreadsheetSelection;
  selBox: CellRange;
  setSel: (sel: SpreadsheetSelection) => void;
  grid: SheetGrid;
  colWidth: (col: number) => number;
  rowHeight: (row: number) => number;
  setInputsOn: SpreadsheetCellsStore["setInputsOn"];
  /** Every sheet as it reads now, for the widgets over its cells. */
  views: ReadonlyMap<SheetId, SheetView>;
  /** What the sheet's tables draw on a cell, which goes along as its look. */
  tableLookAt: ReturnType<typeof tableLooks>;
  /** Rows a filter hides, which a copy leaves out. */
  filtered: ReadonlySet<number>;
}

/** Inline CSS, as an element's ``style`` attribute spells it. */
const cssText = (props: CSSProperties): string => {
  const element = document.createElement("td");
  Object.assign(element.style, props);
  return element.style.cssText;
};

/** A cell format read back from inline CSS. A side with its line taken off
 *  shows the sheet's grid, so it is left out. */
const cssStyle = (css: string) => {
  const element = document.createElement("td");
  element.style.cssText = css;
  const style = styleFromCss(element.style);
  const lines = Object.entries(style?.border ?? {}).filter(([, edge]) => edge.style !== "none");
  return style && sanitizeStyle({ ...style, border: Object.fromEntries(lines) });
};

/** A block to write: the rectangle it covers, by ``"r:c"`` what its cells
 *  hold (one it leaves out is blank), and the formatting it brings, replacing
 *  what the rectangle wore. */
interface Block {
  range: CellRange;
  inputs: Record<string, CellInput>;
  styles?: { values: Record<string, CellFmt>; merges: CellRange[] };
}

/**
 * Copy, cut and paste. The block most recently copied or cut is kept here
 * with its formulas, formatting and merged blocks. The OS clipboard gets the
 * same block twice: as TSV of what the cells show, and as an HTML table with
 * their look, which other spreadsheets and documents read. A paste takes our
 * own block first, then an HTML table, then text.
 */
export const useSpreadsheetClipboard = ({
  readOnly,
  doc,
  activeSheet,
  cells,
  evaluator,
  formatting,
  sel,
  selBox,
  setSel,
  grid,
  colWidth,
  rowHeight,
  setInputsOn,
  views,
  tableLookAt,
  filtered,
}: UseSpreadsheetClipboardArgs) => {
  const { t } = useTranslation("files");
  const theme = useFileTheme()?.theme;
  // A cut isn't destructive until a paste consumes it, so the marquee is a
  // promise rather than a change; Escape drops it. Both modes survive a
  // sheet switch, which is what makes copying between tabs work.
  const [clip, setClip] = useState<Clip | null>(null);

  const dropClip = useCallback(() => setClip(null), []);
  // An edit or a clear cancels a pending cut (Excel); a copy stays.
  const dropCut = useCallback(() => setClip((c) => (c?.mode === "cut" ? null : c)), []);

  // What leaves the editor is what the cells show: a formula's result (or
  // error token) in the cell's number format, never raw ``=...`` text whose
  // relative refs wouldn't survive the trip.
  const clipReader = useMemo<ClipReader & HtmlReader>(() => {
    // Other apps have no theme to draw a preset, a theme color or a cell
    // style in: they get the look spelled out, in hexes.
    const lookCss = (row: number, col: number, table?: CellStyle) =>
      cssText(
        styleToCss(portableStyle(resolveCellStyle(row, col, formatting, undefined, table), theme))
      );
    return {
      raw: (row, col) => cells.get(keyOf(row, col)) ?? null,
      style: (row, col) => resolveCellFmt(row, col, formatting),
      display: (row, col) => {
        const v = cells.get(keyOf(row, col)) ?? null;
        const format = resolveCellFormat(row, col, formatting);
        if (v !== null && !isFormula(v)) return formatStoredValue(v, format);
        const { value, error } = evaluator.evaluate(row, col);
        if (error) return error;
        return value == null ? null : formatCellValue(value, format);
      },
      css: (row, col) => lookCss(row, col, tableLookAt(row, col, grid.blockAt(row, col))),
      ownCss: (row, col) => (tableLookAt(row, col) ? lookCss(row, col) : null),
      span: (row, col) => {
        const block = grid.blockAt(row, col);
        if (!block) return { rows: 1, cols: 1 };
        if (block.r1 !== row || block.c1 !== col) return null;
        return { rows: block.r2 - block.r1 + 1, cols: block.c2 - block.c1 + 1 };
      },
      width: colWidth,
      height: rowHeight,
    };
  }, [cells, formatting, evaluator, grid, colWidth, rowHeight, theme, tableLookAt]);

  // A whole-column or whole-row selection has no bounded rectangle, so it
  // takes the focus cell.
  const takenRange = sel.mode === "range" ? selBox : cellRange(sel.focus.row, sel.focus.col);
  // A copy takes the rows a filter shows, one under the other, from the block
  // as big as they are at the top of the selection.
  const copied = useMemo(() => {
    const { r1, r2 } = takenRange;
    const shown: number[] = [];
    for (let row = r1; filtered.size > 0 && row <= r2; row++) {
      if (!filtered.has(row)) shown.push(row);
    }
    if (shown.length === 0 || shown.length === r2 - r1 + 1) return null;
    const at = (row: number) => shown[row - r1];
    const reader: typeof clipReader = {
      raw: (row, col) => {
        const value = clipReader.raw(at(row), col);
        return isFormula(value) ? translateFormula(value, row - at(row), 0) : value;
      },
      style: (row, col) => clipReader.style(at(row), col),
      display: (row, col) => clipReader.display(at(row), col),
      css: (row, col) => clipReader.css(at(row), col),
      ownCss: (row, col) => clipReader.ownCss(at(row), col),
      span: () => ({ rows: 1, cols: 1 }),
      width: clipReader.width,
      height: (row) => clipReader.height(at(row)),
    };
    return { range: { ...takenRange, r2: r1 + shown.length - 1 }, at, reader };
  }, [takenRange, filtered, clipReader]);

  const takeClip = useCallback(
    (mode: ClipMode): Clip | null => {
      if (!activeSheet) return null;
      const part = mode === "copy" ? copied : null;
      const filled = filledCells(evaluator.results(activeSheet.id), takenRange);
      const read = part?.reader ?? clipReader;
      const taken = clipFromSelection(
        mode,
        {
          sheetId: activeSheet.id,
          sheetName: activeSheet.name,
          range: part?.range ?? takenRange,
          merges: part ? [] : grid.blocks,
        },
        {
          ...read,
          raw: (row, col) => read.raw(row, col) ?? filled(part ? part.at(row) : row, col),
        }
      );
      // Held by id until the paste, so its formulas go on meaning the cells
      // they did while lines are added, moved or deleted meanwhile.
      const formulas = workbookFormulas(doc)(activeSheet.id);
      return { ...taken, cells: rewriteFormulas(taken.cells, (f) => storeFormula(f, formulas)) };
    },
    [activeSheet, takenRange, copied, grid, clipReader, evaluator, doc]
  );

  // Cut is driven from the keyboard because a non-editable grid gets no
  // native ``cut`` event; copy and paste use theirs.
  const cut = useCallback(() => {
    if (readOnly) return;
    const taken = takeClip("cut");
    if (!taken) return;
    setClip(taken);
    if (!taken.text) return;
    // Writing to the OS clipboard is asynchronous and refusable. Whether it
    // landed decides how a later paste breaks the tie with content copied
    // somewhere else, so the answer is recorded rather than assumed.
    void navigator.clipboard
      ?.writeText(taken.text)
      .then(() => setClip((c) => (c === taken ? { ...c, textOnClipboard: true } : c)))
      .catch(() => {});
  }, [readOnly, takeClip]);

  const copy = useCallback(
    (e: ClipboardEvent<HTMLDivElement>) => {
      const taken = takeClip("copy");
      if (!taken || taken.text === "") return;
      e.preventDefault();
      e.clipboardData.setData("text/plain", taken.text);
      e.clipboardData.setData(
        "text/html",
        rangeToHtml(copied?.range ?? takenRange, copied?.reader ?? clipReader)
      );
      setClip({ ...taken, textOnClipboard: true }); // supersedes any pending cut
    },
    [takeClip, takenRange, copied, clipReader]
  );

  // Write a block into the sheet, clipped to the ceiling: cells past it can
  // neither be rendered nor saved, so they're dropped and counted rather
  // than written where nothing will ever show them. A cut's source clear
  // rides in the same transaction, so the move is one undo step and peers
  // never see the block in two places.
  const writeBlock = useCallback(
    (block: Block, move?: { sheetId: SheetId; keys: string[]; from: CellRange; to: CellPos }) => {
      if (!activeSheet) return;
      const fits = (key: string) => {
        const at = parseKey(key);
        return at !== null && at[0] < CEILING.rows && at[1] < CEILING.cols;
      };
      const inputs = Object.entries(block.inputs).filter(([key]) => fits(key));
      const dropped = Object.keys(block.inputs).length - inputs.length;
      const styles = block.styles;
      doc.transact(() => {
        // A cut is a move: the source loses its values and its formatting,
        // and every formula reading the moved cells follows them.
        // Written against the document, not the view: the source clear just
        // changed it, and a block cut onto itself writes back cells it cleared.
        if (move) {
          setInputsOn(
            move.sheetId,
            move.keys.map((key) => [key, { value: null }]),
            SPREADSHEET_ORIGINS.PASTE
          );
          writeFormats(
            doc,
            move.sheetId,
            "cellStyles",
            move.keys,
            () => undefined,
            SPREADSHEET_ORIGINS.PASTE
          );
          writeMerge(doc, move.sheetId, move.from, false, SPREADSHEET_ORIGINS.PASTE);
        }
        setInputsOn(activeSheet.id, inputs, SPREADSHEET_ORIGINS.PASTE);
        // What the block lands on gives way to it: a value where it is blank
        // and, when it brings its look, every look and merge. Only the cells
        // holding one are visited, however much the block covers.
        const under = (key: string) => {
          const at = parseKey(key);
          return at !== null && rangeContains(block.range, at[0], at[1]);
        };
        setInputsOn(
          activeSheet.id,
          [...cells.keys()]
            .filter((key) => under(key) && !(key in block.inputs))
            .map((key) => [key, { value: null }]),
          SPREADSHEET_ORIGINS.PASTE
        );
        if (move) {
          followMovedCells(
            doc,
            { sheetId: move.sheetId, range: move.from },
            { sheetId: activeSheet.id, ...move.to }
          );
        }
        if (styles) {
          writeFormats(
            doc,
            activeSheet.id,
            "cellStyles",
            Object.keys(formatting.cellStyles).filter(under),
            () => undefined,
            SPREADSHEET_ORIGINS.PASTE
          );
          formatting.setMerged(block.range, false);
          for (const [key, fmt] of Object.entries(styles.values)) {
            const at = parseKey(key);
            if (!at || !fits(key)) continue;
            formatting.updateCell(at[0], at[1], { style: fmt.style, format: fmt.format ?? null });
          }
          for (const merge of styles.merges) formatting.setMerged(merge, true);
        }
      }, SPREADSHEET_ORIGINS.PASTE);
      if (dropped > 0) toast.info(t("spreadsheet.pasteClipped", { count: dropped }));
    },
    [doc, activeSheet, setInputsOn, cells, formatting, t]
  );

  const paste = useCallback(
    (e: ClipboardEvent<HTMLDivElement>) => {
      if (readOnly || !activeSheet) return;
      const { row, col } = sel.focus;
      const text = e.clipboardData.getData("text/plain");
      const selectBlock = (range: CellRange) => {
        const target = grid.clampRange(range);
        setSel({
          anchor: { row: target.r1, col: target.c1 },
          focus: { row: target.r2, col: target.c2 },
          mode: "range",
        });
      };

      // Our own block, still on the clipboard: paste what was actually
      // copied — formulas, formatting, merged blocks — rather than what the
      // OS clipboard had to reduce it to.
      if (clipMatchesClipboard(clip, text)) {
        e.preventDefault();
        // As its sheet reads now, under the name it has now.
        const source = workbookFormulas(doc)(clip.sheetId);
        const placed = placeClip(
          {
            ...clip,
            sheetName: source.sheet(clip.sheetId)?.name ?? clip.sheetName,
            cells: rewriteFormulas(clip.cells, (f) => showFormula(f, source)),
          },
          { sheetId: activeSheet.id, row, col }
        );
        // A move would leave the cells under a widget where they are, and
        // the formulas reading them would follow cells that never left.
        const underWidget = (sheetId: SheetId, range: CellRange) =>
          Object.values(views.get(sheetId)?.widgets ?? {}).some((widget) =>
            rangesOverlap(widgetRange(widget), range)
          );
        if (
          placed.clear.length > 0 &&
          (underWidget(clip.sheetId, clip.origin) || underWidget(activeSheet.id, placed.target))
        ) {
          toast.info(t("spreadsheet.cutUnderWidget"));
          return;
        }
        writeBlock(
          {
            range: placed.target,
            inputs: Object.fromEntries(
              Object.entries(placed.cells)
                .filter(([, value]) => value !== null)
                .map(([key, value]) => [key, { value }])
            ),
            styles: { values: placed.styles, merges: placed.merges },
          },
          placed.clear.length > 0
            ? { sheetId: clip.sheetId, keys: placed.clear, from: clip.origin, to: { row, col } }
            : undefined
        );
        selectBlock(placed.target);
        if (clip.mode === "cut") setClip(null);
        return;
      }

      // Pasting something copied elsewhere: a marquee still pointing at our
      // own block is now stale and would only mislead.
      if (clip) setClip(null);

      // A table from another spreadsheet or a document brings its look and
      // its merged cells; each value is read as if typed, so ``$1,234.50``
      // arrives as an amount. A blank in it clears what it lands on.
      const html = e.clipboardData.getData("text/html");
      const table = html ? readHtmlTable(html) : null;
      if (table && table.cells.length > 0) {
        e.preventDefault();
        const inputs: Record<string, CellInput> = {};
        const values: Record<string, CellFmt> = {};
        const merges: CellRange[] = [];
        for (const cell of table.cells) {
          const key = keyOf(row + cell.row, col + cell.col);
          const { value, format } = parseCellInput(cell.text);
          inputs[key] = { value };
          const style = cssStyle(cell.css);
          if (style || format)
            values[key] = { ...(style ? { style } : {}), ...(format ? { format } : {}) };
          if (cell.rows > 1 || cell.cols > 1) {
            merges.push({
              r1: row + cell.row,
              c1: col + cell.col,
              r2: row + cell.row + cell.rows - 1,
              c2: col + cell.col + cell.cols - 1,
            });
          }
        }
        const range = { r1: row, c1: col, r2: row + table.rows - 1, c2: col + table.cols - 1 };
        writeBlock({ range, inputs, styles: { values, merges } });
        selectBlock(range);
        return;
      }

      if (!text) return;
      e.preventDefault();
      // One line is one cell, unless it is a cell another spreadsheet quoted.
      if (!/[\n\r\t]/.test(text) && !text.startsWith('"')) {
        setInputsOn(
          activeSheet.id,
          [[keyOf(row, col), parseCellInput(text)]],
          SPREADSHEET_ORIGINS.PASTE
        );
        return;
      }
      const parsed = clipboardToCells(text);
      const formats = offsetCells(parsed.formats, row, col);
      const inputs = Object.fromEntries(
        Object.entries(offsetCells(parsed.cells, row, col)).map(([key, value]) => [
          key,
          { value, format: formats[key] },
        ])
      );
      const range = { r1: row, c1: col, r2: row + parsed.rows - 1, c2: col + parsed.cols - 1 };
      writeBlock({ range, inputs });
      selectBlock(range);
    },
    [readOnly, activeSheet, clip, doc, sel.focus, grid, setSel, setInputsOn, writeBlock, views, t]
  );

  // A pending cut or copy points at its cells, not their positions: when
  // lines around it move, the marquee and the cut's source go with it. Once a
  // line inside it is added, deleted or moved apart, the block is no longer
  // what was taken, so it is let go.
  const follow = useCallback(
    (moverFor: (sheetId: SheetId) => LineMover | null) =>
      setClip((c) => {
        const move = c ? moverFor(c.sheetId) : null;
        if (!c || !move) return c;
        const { r1, c1, r2, c2 } = c.origin;
        const top = move.exactly({ row: r1, col: c1 });
        if (!top) return null;
        for (let r = r1 + 1; r <= r2; r++) {
          if (move.exactly({ row: r, col: c1 })?.row !== top.row + r - r1) return null;
        }
        for (let col = c1 + 1; col <= c2; col++) {
          if (move.exactly({ row: r1, col })?.col !== top.col + col - c1) return null;
        }
        if (top.row === r1 && top.col === c1) return c;
        return {
          ...c,
          origin: { r1: top.row, c1: top.col, r2: top.row + r2 - r1, c2: top.col + c2 - c1 },
        };
      }),
    []
  );

  return { clip, dropClip, dropCut, cut, copy, paste, follow };
};
