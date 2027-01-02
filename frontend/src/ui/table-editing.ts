/**
 * The table a selection is in, for any editor with tables: a document, whose
 * cells can be merged and filled, and a text kept as Markdown, whose can't.
 */

import {
  $computeTableMapSkipCellCheck,
  $findCellNode,
  $getTableCellNodeRect,
  $getTableNodeFromLexicalNodeOrThrow,
  $insertTableRowAtSelection,
  $isTableCellNode,
  $isTableRowNode,
  $isTableSelection,
  TableCellHeaderStates,
  type TableCellNode,
  type TableNode,
} from "@lexical/table";
import { $findMatchingParent } from "@lexical/utils";
import { $getSelection, $isElementNode, $isRangeSelection } from "lexical";

import { $hasTotalRow } from "@/ui/editor/extensions/table-style";
import { host } from "@/ui/host";

export type SelectedTable = NonNullable<ReturnType<typeof $selectedTable>>;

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

/** Tab in a table's last cell adds a row and moves into it, as a word
 *  processor does; anywhere else Lexical's own Tab moves between cells. */
export function $tabAddsRow(event: KeyboardEvent): boolean {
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
}
