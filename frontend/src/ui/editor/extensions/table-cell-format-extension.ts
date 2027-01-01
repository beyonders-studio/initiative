import {
  $computeTableMapSkipCellCheck,
  $findCellNode,
  $getTableCellNodeRect,
  $getTableNodeFromLexicalNodeOrThrow,
  $isTableCellNode,
  $isTableSelection,
  TableCellNode,
} from "@lexical/table";
import { $findMatchingParent } from "@lexical/utils";
import {
  $getNodeByKey,
  $getSelection,
  $getState,
  $isRangeSelection,
  $setState,
  createState,
  type DOMConversion,
  defineExtension,
  isHTMLElement,
  type LexicalEditor,
  type LexicalNode,
} from "lexical";
import type { CSSProperties } from "react";

import {
  type BorderEdge,
  type BorderPreset,
  type BorderSide,
  borderAfterPreset,
  type CellBorder,
  type CellStyle,
  cellInk,
  clearedSides,
  cssColorToHex,
  NO_LINE,
  portableStyle,
  presetDraws,
  sanitizeStyle,
  styleFromCss,
  styleToCss,
} from "@/ui/cell-format";

/**
 * A document table cell's format: the kit's {@link CellStyle}, kept on the
 * cell.
 *
 * Fill and vertical alignment are Lexical's own fields on the cell. The
 * borders, the cell style and the defaults for the cell's text are node
 * state, a key each, so they save in the document's JSON and two people
 * formatting one cell at once each keep what they set. Formatting set on the
 * text itself wins over the cell's, as CSS inheritance has it.
 */
type StateKey = Exclude<keyof CellStyle, "fill" | "valign">;

const STATE_KEYS: readonly StateKey[] = [
  "bold",
  "italic",
  "underline",
  "strike",
  "color",
  "align",
  "fontSize",
  "fontFamily",
  "border",
  "style",
];

const cellStates = new Map(
  STATE_KEYS.map(
    (key) =>
      [
        key,
        createState(key, {
          parse: (value) => sanitizeStyle({ [key]: value })?.[key],
          isEqual: (a, b) => JSON.stringify(a) === JSON.stringify(b),
        }),
      ] as const
  )
);

/** The part of a cell's format its node state holds. */
const $stateStyle = (cell: TableCellNode): CellStyle =>
  sanitizeStyle(
    Object.fromEntries([...cellStates].map(([key, state]) => [key, $getState(cell, state)]))
  ) ?? {};

/** A table cell's fill as it is kept, from Lexical's field: what a picker
 *  set, or the CSS colour a paste brought in. */
const $fill = (cell: TableCellNode): string | undefined => {
  const background = cell.getBackgroundColor() ?? "";
  return sanitizeStyle({ fill: background })?.fill ?? cssColorToHex(background);
};

/** A table cell's whole format. */
export const $getCellStyle = (cell: TableCellNode): CellStyle =>
  sanitizeStyle({
    ...$stateStyle(cell),
    fill: $fill(cell),
    valign: cell.getVerticalAlign(),
  }) ?? {};

/** Change a table cell's format; a key given as `undefined` is cleared. */
export function $setCellStyle(cell: TableCellNode, patch: Partial<CellStyle>): void {
  if ("fill" in patch) cell.setBackgroundColor(patch.fill ?? null);
  // Lexical's cell knows only middle and bottom; top is its default.
  if ("valign" in patch) cell.setVerticalAlign(patch.valign === "top" ? null : patch.valign);
  for (const [key, state] of cellStates) {
    if (key in patch) $setState(cell, state, patch[key]);
  }
}

/** The cells a format applies to: those selected, or the one the caret is
 *  in, with the one the selection starts in first. */
export function $selectedCells(): TableCellNode[] {
  const selection = $getSelection();
  if ($isRangeSelection(selection)) {
    const cell = $findMatchingParent(selection.anchor.getNode(), $isTableCellNode);
    return cell ? [cell] : [];
  }
  if (!$isTableSelection(selection)) return [];
  const cells = selection.getNodes().filter($isTableCellNode);
  const anchor = $findCellNode(selection.anchor.getNode());
  return anchor ? [anchor, ...cells.filter((cell) => !cell.is(anchor))] : cells;
}

/** Where each cell sits on its table's grid, and the block they make
 *  together, from its first row and column to its last. */
export function $cellBlock(cells: TableCellNode[]) {
  const spans = cells.map((cell) => {
    const rect = $getTableCellNodeRect(cell);
    const top = rect?.rowIndex ?? 0;
    const left = rect?.columnIndex ?? 0;
    return {
      cell,
      top,
      left,
      bottom: top + (rect?.rowSpan ?? 1) - 1,
      right: left + (rect?.colSpan ?? 1) - 1,
    };
  });
  return {
    spans,
    top: Math.min(...spans.map((span) => span.top)),
    left: Math.min(...spans.map((span) => span.left)),
    bottom: Math.max(...spans.map((span) => span.bottom)),
    right: Math.max(...spans.map((span) => span.right)),
  };
}

const FACING: Record<BorderSide, BorderSide> = {
  top: "bottom",
  right: "left",
  bottom: "top",
  left: "right",
};

/** Draw a border preset over cells, as the block they make on their table's
 *  grid. The line between two cells is both's, so one taken off a cell comes
 *  off the cell across it, as it does in Word. */
export function $borderCells(cells: TableCellNode[], preset: BorderPreset, edge: BorderEdge) {
  const [first] = cells;
  if (!first) return;
  const { spans, top, left, bottom, right } = $cellBlock(cells);
  const block = spans.map((span) => ({
    ...span,
    border: $getCellStyle(span.cell).border,
    onEdge: {
      top: span.top === top,
      left: span.left === left,
      bottom: span.bottom === bottom,
      right: span.right === right,
    },
  }));
  const draws = presetDraws(preset, block);
  const [map] = draws
    ? [[]]
    : $computeTableMapSkipCellCheck($getTableNodeFromLexicalNodeOrThrow(first), null, null);
  for (const span of block) {
    // Read again: the cell before it may have taken a line they share.
    const border = $getCellStyle(span.cell).border;
    $setCellStyle(span.cell, {
      border: borderAfterPreset(preset, edge, { ...span, border }, draws, NO_LINE),
    });
    const rows = map.slice(span.top, span.bottom + 1);
    const across = {
      top: map[span.top - 1]?.slice(span.left, span.right + 1) ?? [],
      right: rows.map((row) => row[span.right + 1]),
      bottom: map[span.bottom + 1]?.slice(span.left, span.right + 1) ?? [],
      left: rows.map((row) => row[span.left - 1]),
    };
    for (const cleared of clearedSides(preset, span.onEdge, draws)) {
      for (const { cell } of across[cleared].filter(Boolean)) {
        $setCellStyle(cell, {
          border: { ...$getCellStyle(cell).border, [FACING[cleared]]: NO_LINE },
        });
      }
    }
  }
}

/** What Lexical reads off a pasted cell and presses into the cell's words,
 *  where {@link styleFromCss} reads it whenever Lexical would. */
const TEXT_CSS = ["font-weight", "font-style", "text-decoration"];

const BARE: CellBorder = { top: NO_LINE, right: NO_LINE, bottom: NO_LINE, left: NO_LINE };

/** A pasted `td` or `th`: Lexical's own conversion, with the cell's format
 *  read from its inline CSS and kept on the cell. */
const importCell =
  (tag: "td" | "th") =>
  (element: HTMLElement): DOMConversion | null => {
    const lexical = TableCellNode.importDOM?.()?.[tag]?.(element);
    if (!lexical) return null;
    return {
      priority: 1,
      conversion: (dom) => {
        let style = styleFromCss(dom.style);
        // Word writes a cell's lines on the cell, so one it leaves out is none.
        if (dom.closest('table[class^="Mso"]')) {
          style = { ...style, border: { ...BARE, ...style?.border } };
        }
        const css = dom.style.cssText;
        for (const property of TEXT_CSS) dom.style.removeProperty(property);
        // A colour named rather than given is left to Lexical's own reading.
        if (style?.color) dom.style.removeProperty("color");
        const output = lexical.conversion(dom);
        dom.style.cssText = css;
        if (style && output?.node instanceof TableCellNode) $setCellStyle(output.node, style);
        return output;
      },
    };
  };

/** A cell copied out: Lexical's `td`, carrying the cell's format and nothing
 *  of Lexical's own look (its black grid, a header's grey, a default width),
 *  so it pastes back, here or into a spreadsheet, as it was. */
function exportCell(editor: LexicalEditor, node: LexicalNode) {
  const cell = node as TableCellNode;
  const output = cell.exportDOM(editor);
  const element = output.element;
  if (isHTMLElement(element)) {
    element.style.removeProperty("border");
    if (!cell.getWidth()) element.style.removeProperty("width");
    if (cell.getBackgroundColor() === null) element.style.removeProperty("background-color");
    // A theme color or font is one of the file's variables, which another app
    // lacks: it goes out as the page has it.
    const root = editor.getRootElement();
    const page = root && getComputedStyle(root);
    const css = styleToCss(portableStyle({ ...$stateStyle(cell), fill: $fill(cell) }));
    Object.assign(
      element.style,
      Object.fromEntries(
        Object.entries(css).map(([key, value]) => [
          key,
          page && typeof value === "string" ? withVariables(value, page) : value,
        ])
      )
    );
  }
  return output;
}

/** `value` with each `var(--name, fallback)` in it put in as `page` has the
 *  variable, else its fallback. */
const withVariables = (value: string, page: CSSStyleDeclaration): string =>
  value.replace(
    /var\((--[\w-]+)(?:,\s*([^)]*))?\)/g,
    (whole, name: string, fallback: string | undefined) =>
      page.getPropertyValue(name).trim() || fallback?.trim() || whole
  );

/** The CSS last drawn on each cell, so a format taken off is undrawn. */
const drawn = new WeakMap<HTMLElement, CSSProperties>();

/** Draw a cell's format on it. Text on its fill is drawn to be read there,
 *  unless the cell says its color, and the cell marked `data-ink` for what in
 *  it has a background of its own. A side with its line taken off is marked
 *  too, for the gridlines an editor may show there (`editor-theme.css`). */
function drawCell(dom: HTMLElement, style: CellStyle) {
  const ink = cellInk(style);
  const css = { ...(ink ? { color: ink } : {}), ...styleToCss(style) };
  if (ink) dom.style.setProperty("--cell-ink", ink);
  else dom.style.removeProperty("--cell-ink");
  dom.toggleAttribute("data-ink", Boolean(ink && !style.color));
  const undrawn = Object.fromEntries(Object.keys(drawn.get(dom) ?? {}).map((key) => [key, ""]));
  Object.assign(dom.style, undrawn, css);
  drawn.set(dom, css);
  const bare = Object.entries(style.border ?? {}).filter(([, edge]) => edge.style === "none");
  if (bare.length) dom.dataset.noLine = bare.map(([side]) => side).join(" ");
  else delete dom.dataset.noLine;
}

/** Draw the selected cells as `patch` would leave them, writing nothing to
 *  the document; null draws them as they are. */
export function previewCellStyle(editor: LexicalEditor, patch: Partial<CellStyle> | null) {
  editor.getEditorState().read(() => {
    for (const cell of $selectedCells()) {
      const dom = editor.getElementByKey(cell.getKey());
      if (dom) drawCell(dom, { ...$stateStyle(cell), fill: $fill(cell), ...patch });
    }
  });
}

/** Table cells' formats: kept on the cell, drawn on it, and carried through
 *  copy and paste. */
export const TableCellFormatExtension = defineExtension({
  name: "@initiative/table-cell-format",
  html: {
    export: new Map([[TableCellNode, exportCell]]),
    import: { td: importCell("td"), th: importCell("th") },
  },
  register: (editor) =>
    editor.registerMutationListener(
      TableCellNode,
      (mutations) => {
        editor.getEditorState().read(() => {
          for (const [key, mutation] of mutations) {
            const cell = $getNodeByKey(key);
            const dom = editor.getElementByKey(key);
            if (mutation !== "destroyed" && $isTableCellNode(cell) && dom) {
              // The fill too: Lexical draws its field as written, and a
              // preset is drawn in the theme's color for it.
              drawCell(dom, { ...$stateStyle(cell), fill: $fill(cell) });
            }
          }
        });
      },
      { skipInitialization: false }
    ),
});
