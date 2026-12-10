import { effect } from "@lexical/extension";
import {
  $computeTableMapSkipCellCheck,
  $findCellNode,
  $getTableNodeFromLexicalNodeOrThrow,
  $insertTableRowAtSelection,
  $isTableCellNode,
  $isTableRowNode,
  TableCellHeaderStates,
  type TableNode,
} from "@lexical/table";
import {
  $getSelection,
  $isElementNode,
  $isRangeSelection,
  COMMAND_PRIORITY_CRITICAL,
  defineExtension,
  KEY_TAB_COMMAND,
  type LexicalEditor,
} from "lexical";

import { $cellBlock, $selectedCells } from "@/ui/editor/extensions/table-cell-format-extension";
import { SuggestionsExtension } from "@/ui/editor/suggestions/suggestions-extension";

/** A column nothing measures on its own, under one merged cell. */
const DEFAULT_COLUMN_WIDTH = 92;

/** A table's column widths as it keeps them, or as they are drawn where it
 *  keeps none yet. */
export function $columnWidths(editor: LexicalEditor, table: TableNode): number[] {
  const kept = table.getColWidths();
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

/** The table the selection is in, and the block of its grid the selection
 *  covers. */
export function $selectedTable() {
  const cells = $selectedCells();
  const [first] = cells;
  if (!first) return null;
  return { table: $getTableNodeFromLexicalNodeOrThrow(first), first, ...$cellBlock(cells) };
}

/** Sort a table's rows by what one column holds. Its header rows stay on top,
 *  numbers sort by value ahead of text, and empty cells go last either way,
 *  as a spreadsheet sorts. */
export function $sortTable(
  table: TableNode,
  column: number,
  compare: (a: string, b: string) => number,
  descending: boolean
) {
  const rows = table.getChildren().filter($isTableRowNode);
  const header = rows.findIndex(
    (row) =>
      !row
        .getChildren()
        .every((cell) => $isTableCellNode(cell) && cell.hasHeaderState(TableCellHeaderStates.ROW))
  );
  if (header < 0) return;
  const keyed = rows.slice(header).map((row) => {
    const key = row.getChildAtIndex(column)?.getTextContent().trim() ?? "";
    const value = Number(key);
    return { row, key, number: key !== "" && Number.isFinite(value) ? value : null };
  });
  keyed.sort((a, b) => {
    if (a.key === b.key) return 0;
    if (!a.key) return 1;
    if (!b.key) return -1;
    const order =
      a.number !== null && b.number !== null
        ? a.number - b.number
        : a.number !== null
          ? -1
          : b.number !== null
            ? 1
            : compare(a.key, b.key);
    return descending ? -order : order;
  });
  for (const { row } of keyed) table.append(row);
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
    ...rows.map((row) => editor.getElementByKey(row.getKey())?.offsetHeight ?? 0)
  );
  if (height > 0) for (const row of rows) row.setHeight(height);
}

/** Tab in a table's last cell adds a row and moves into it, as a word
 *  processor does; anywhere else Lexical's own Tab moves between cells. A
 *  row is structure, which is edited, never suggested. */
export const TableCommandsExtension = defineExtension({
  name: "@initiative/table-commands",
  dependencies: [SuggestionsExtension],
  register: (editor, _config, state) => {
    const { mode } = state.getDependency(SuggestionsExtension).output;
    return effect(() =>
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
  },
});
