import { effect } from "@lexical/extension";
import {
  $computeTableMapSkipCellCheck,
  $findCellNode,
  $getTableNodeFromLexicalNodeOrThrow,
  $insertTableRowAtSelection,
  $isTableCellNode,
  $isTableNode,
  $isTableRowNode,
  TableCellHeaderStates,
  TableNode,
} from "@lexical/table";
import { mergeRegister } from "@lexical/utils";
import {
  $getNodeByKey,
  $getSelection,
  $getState,
  $isElementNode,
  $isRangeSelection,
  $setState,
  COMMAND_PRIORITY_CRITICAL,
  createState,
  defineExtension,
  KEY_TAB_COMMAND,
  type LexicalEditor,
  type NodeKey,
} from "lexical";

import { $cellBlock, $selectedCells } from "@/ui/editor/extensions/table-cell-format-extension";
import { $hasTotalRow } from "@/ui/editor/extensions/table-style";
import { rowHeight } from "@/ui/editor/page-flow";
import { SuggestionsExtension } from "@/ui/editor/suggestions/suggestions-extension";
import { host } from "@/ui/host";

/**
 * How a table's columns take their widths, under Word's names: as wide as
 * their words (`contents`), as wide as the page between them (`window`), or
 * at widths of their own (`fixed`). The first two are node state; without it a
 * table is fixed once it has widths, and until then fills the page.
 */
export const AUTO_FITS = ["contents", "window", "fixed"] as const;
export type AutoFit = (typeof AUTO_FITS)[number];

const autoFitState = createState("autoFit", {
  parse: (value): "contents" | "window" | undefined =>
    value === "contents" || value === "window" ? value : undefined,
});

export const $getAutoFit = (table: TableNode): AutoFit =>
  $getState(table, autoFitState) ?? (table.getColWidths() ? "fixed" : "window");

export function $setAutoFit(editor: LexicalEditor, table: TableNode, fit: AutoFit) {
  if (fit === "fixed") table.setColWidths($columnWidths(editor, table));
  else if (fit === "contents") table.setColWidths(undefined);
  // Filling the page, the widths it has are its columns' shares of it.
  const kept = fit === "contents" || (fit === "window" && table.getColWidths());
  $setState(table, autoFitState, kept ? (fit as "contents" | "window") : undefined);
}

/** The narrowest a column is set to, in the editor's pixels. */
const MIN_COLUMN_WIDTH = 32;

/** Set columns `left` to `right` to one width, in the editor's pixels; the
 *  table's columns then keep the widths they have. */
export function $setColumnWidth(
  editor: LexicalEditor,
  table: TableNode,
  left: number,
  right: number,
  px: number
) {
  const widths = $columnWidths(editor, table);
  table.setColWidths(
    widths.map((width, index) =>
      index >= left && index <= right ? Math.max(MIN_COLUMN_WIDTH, Math.round(px)) : width
    )
  );
  $setState(table, autoFitState, undefined);
}

/** Draw how a table's columns take their widths. Lexical writes each width
 *  it keeps in pixels; filling the page, each is a share of them all. */
function drawAutoFit(editor: LexicalEditor, key: NodeKey) {
  const table = $getNodeByKey(key);
  const dom = editor.getElementByKey(key);
  if (!$isTableNode(table) || !dom) return;
  const element = dom instanceof HTMLTableElement ? dom : dom.querySelector("table");
  if (!element) return;
  const fit = $getState(table, autoFitState);
  if (fit) element.dataset.autofit = fit;
  else delete element.dataset.autofit;
  const widths = table.getColWidths();
  if (!widths) return;
  const all = widths.reduce((sum, width) => sum + width, 0);
  element.querySelectorAll<HTMLElement>(":scope > colgroup > col").forEach((col, index) => {
    const width = widths[index];
    if (width) col.style.width = fit === "window" ? `${(width / all) * 100}%` : `${width}px`;
  });
}

/** A column nothing measures on its own, under one merged cell. */
const DEFAULT_COLUMN_WIDTH = 92;

/** A table's column widths as it keeps them, or as they are drawn where it
 *  keeps none or only their shares of the page. */
export function $columnWidths(editor: LexicalEditor, table: TableNode): number[] {
  const kept = $getState(table, autoFitState) === "window" ? undefined : table.getColWidths();
  if (kept) return [...kept];
  const [map] = $computeTableMapSkipCellCheck(table, null, null);
  return (map[0] ?? []).map((_, index) => {
    const alone = map.find(
      (row) => row[index]?.startColumn === index && row[index].cell.getColSpan() === 1
    );
    const dom = alone && editor.getElementByKey(alone[index].cell.getKey());
    return dom ? dom.offsetWidth : DEFAULT_COLUMN_WIDTH;
  });
}

/** How far a column's right edge may be dragged, in px: down to the narrowest
 *  a column is, and up to the edge of the `page`. `room` is what the page has
 *  left; past it, the next column narrows by as much. A table already wider
 *  than the page has none. */
export function columnDragLimits(widths: number[], index: number, page: number) {
  // A table's outer lines add a pixel to its columns' widths. Columns that
  // share out a page are measured rounded, up to a pixel over each.
  const left = page - 1 - widths.reduce((sum, width) => sum + width, 0);
  const room = left < -widths.length ? 0 : left;
  const next = widths[index + 1] ?? MIN_COLUMN_WIDTH;
  return {
    room,
    least: Math.min(0, MIN_COLUMN_WIDTH - widths[index]),
    most: Math.max(0, room + Math.max(0, next - MIN_COLUMN_WIDTH)),
  };
}

/** The table the selection is in, and the block of its grid the selection
 *  covers. */
export function $selectedTable() {
  const cells = $selectedCells();
  const [first] = cells;
  if (!first) return null;
  return { table: $getTableNodeFromLexicalNodeOrThrow(first), first, ...$cellBlock(cells) };
}

/** Sort a table's rows by what one column holds, as the app's spreadsheet
 *  sorts (`host.sortCells`). Its header rows stay on top, and its total row
 *  last. */
export function $sortTable(table: TableNode, column: number, descending: boolean) {
  const rows = table.getChildren().filter($isTableRowNode);
  const header = rows.findIndex(
    (row) =>
      !row
        .getChildren()
        .every((cell) => $isTableCellNode(cell) && cell.hasHeaderState(TableCellHeaderStates.ROW))
  );
  if (header < 0) return;
  const total = $hasTotalRow(table) ? rows.splice(Math.max(header, rows.length - 1)) : [];
  const body = rows.slice(header);
  const texts = body.map((row) => row.getChildAtIndex(column)?.getTextContent() ?? "");
  for (const index of host.sortCells(texts, descending)) table.append(body[index]);
  table.append(...total);
}

/** Give columns `left` to `right` one width between them, keeping the
 *  width they take together. */
export function $distributeColumns(
  editor: LexicalEditor,
  table: TableNode,
  left: number,
  right: number
) {
  const widths = $columnWidths(editor, table);
  const share = widths.slice(left, right + 1);
  const each = Math.round(share.reduce((sum, width) => sum + width, 0) / share.length);
  table.setColWidths(
    widths.map((width, index) => (index >= left && index <= right ? each : width))
  );
}

/** Give rows `top` to `bottom` one height: the tallest's, since a row grows
 *  to fit its words and a shorter one would leave them uneven. */
export function $distributeRows(
  editor: LexicalEditor,
  table: TableNode,
  top: number,
  bottom: number
) {
  const rows = table
    .getChildren()
    .filter($isTableRowNode)
    .slice(top, bottom + 1);
  const height = Math.max(
    ...rows.map((row) => {
      const element = editor.getElementByKey(row.getKey());
      return element ? rowHeight(element) : 0;
    })
  );
  if (height > 0) for (const row of rows) row.setHeight(height);
}

/** How a table's columns take their widths, drawn on it. And Tab in its last
 *  cell adds a row and moves into it, as a word processor does; anywhere else
 *  Lexical's own Tab moves between cells. A row is structure, which is edited,
 *  never suggested. */
export const TableCommandsExtension = defineExtension({
  name: "@initiative/table-commands",
  dependencies: [SuggestionsExtension],
  register: (editor, _config, state) => {
    const { mode } = state.getDependency(SuggestionsExtension).output;
    const tab = effect(() =>
      mode.value !== "editing"
        ? undefined
        : editor.registerCommand(
            KEY_TAB_COMMAND,
            (event) => {
              const selection = $getSelection();
              if (event.shiftKey || !$isRangeSelection(selection) || !selection.isCollapsed()) {
                return false;
              }
              const cell = $findCellNode(selection.anchor.getNode());
              if (!cell) return false;
              const [map] = $computeTableMapSkipCellCheck(
                $getTableNodeFromLexicalNodeOrThrow(cell),
                null,
                null
              );
              if (!map.at(-1)?.at(-1)?.cell.is(cell)) return false;
              event.preventDefault();
              const first = $insertTableRowAtSelection(true)?.getFirstChild();
              if ($isElementNode(first)) first.selectStart();
              return true;
            },
            COMMAND_PRIORITY_CRITICAL
          )
    );
    return mergeRegister(
      tab,
      // Dragged wider, a column no longer takes its width from its words.
      editor.registerNodeTransform(TableNode, (table) => {
        if (table.getColWidths() && $getState(table, autoFitState) === "contents") {
          $setState(table, autoFitState, undefined);
        }
      }),
      editor.registerMutationListener(
        TableNode,
        (mutations) =>
          editor.getEditorState().read(() => {
            for (const [key, mutation] of mutations) {
              if (mutation !== "destroyed") drawAutoFit(editor, key);
            }
          }),
        { skipInitialization: false }
      )
    );
  },
});
