import {
  $createTableCellNode,
  $createTableNode,
  $createTableRowNode,
  $findTableNode,
  $isTableCellNode,
  $isTableRowNode,
  registerTableCellUnmergeTransform,
  registerTablePlugin,
  registerTableSelectionObserver,
  setScrollableTablesActive,
  TableCellHeaderStates,
  TableCellNode,
  TableNode,
  TableRowNode,
} from "@lexical/table";
import { mergeRegister } from "@lexical/utils";
import {
  $createParagraphNode,
  $createTextNode,
  $isElementNode,
  $isLineBreakNode,
  $isParagraphNode,
  COMMAND_PRIORITY_CRITICAL,
  type ElementNode,
  INSERT_LINE_BREAK_COMMAND,
  INSERT_PARAGRAPH_COMMAND,
  KEY_TAB_COMMAND,
  type LexicalEditor,
  type LexicalNode,
} from "lexical";

import type { ColumnAlign } from "@/ui/markdown/table";
import { $selectedTable, $tabAddsRow } from "@/ui/table-editing";

export const TABLE_NODES = [TableNode, TableRowNode, TableCellNode];

const headerOf = (row: number) =>
  row === 0 ? TableCellHeaderStates.ROW : TableCellHeaderStates.NO_STATUS;

/** A table of `rows`, each cell's words in a line of its own. */
export const $createTable = (
  rows: readonly (readonly ElementNode[])[],
  aligns: readonly ColumnAlign[] = []
): TableNode => {
  const width = Math.max(1, ...rows.map((row) => row.length));
  return $createTableNode().append(
    ...rows.map((lines, row) =>
      $createTableRowNode().append(
        ...Array.from({ length: width }, (_, column) => {
          const cell = $createTableCellNode(headerOf(row));
          cell.setFormat(aligns[column] ?? "");
          return cell.append(lines[column] ?? $createParagraphNode());
        })
      )
    )
  );
};

/** A table's rows, each its cells. */
export const $rowsOf = (table: TableNode): TableCellNode[][] =>
  table
    .getChildren()
    .filter($isTableRowNode)
    .map((row) => row.getChildren().filter($isTableCellNode));

/** Keep a table what Markdown can say: its first row its header, a column's
 *  words on one side, and no widths, heights or colors. */
const $keepPlain = (table: TableNode) => {
  const rows = $rowsOf(table);
  for (const [index, cells] of rows.entries()) {
    for (const [column, cell] of cells.entries()) {
      if (cell.getHeaderStyles() !== headerOf(index)) cell.setHeaderStyles(headerOf(index));
      if (cell.getBackgroundColor()) cell.setBackgroundColor(null);
      const align = rows[0][column]?.getFormatType() ?? "";
      if (cell.getFormatType() !== align) cell.setFormat(align);
    }
  }
  for (const row of table.getChildren().filter($isTableRowNode)) {
    if (row.getHeight()) row.setHeight(undefined);
  }
  if (table.getColWidths()) table.setColWidths(undefined);
};

/** What is in `node`, as the words of one line. */
const $inLine = (node: LexicalNode): LexicalNode[] => {
  if ($isLineBreakNode(node)) return [$createTextNode(" ")];
  if (!$isElementNode(node) || node.isInline()) return [node];
  return node.getChildren().flatMap((child, index) => {
    const block = $isElementNode(child) && !child.isInline();
    return [...(block && index ? [$createTextNode(" ")] : []), ...$inLine(child)];
  });
};

/** `nodes` as one line of words. */
export const $oneLine = (nodes: readonly LexicalNode[]) => {
  const line = $createParagraphNode().append(...nodes);
  const words = $inLine(line);
  return line.clear().append(...words);
};

/** A cell holds one line, which is all a row of Markdown has room for. */
const $keepLine = (cell: TableCellNode) => {
  const [first, ...more] = cell.getChildren();
  if (
    $isParagraphNode(first) &&
    !more.length &&
    first.getChildren().every((child) => !$isLineBreakNode(child))
  ) {
    return;
  }
  cell.append($oneLine(cell.getChildren()));
};

/** Enter goes to the cell below, and from the last row out of the table. */
const $enter = (): boolean => {
  const selected = $selectedTable();
  if (!selected) return false;
  const { table, bottom, left } = selected;
  const below = $rowsOf(table)[bottom + 1]?.[left];
  if (below) below.selectEnd();
  else table.selectNext(0, 0);
  return true;
};

/** Tables, each of whose cells holds a line of words. */
export const registerTables = (editor: LexicalEditor): (() => void) => {
  const $tidy = (node: TableRowNode | TableCellNode) => {
    const table = $findTableNode(node);
    if (table) $keepPlain(table);
  };
  setScrollableTablesActive(editor, true);
  return mergeRegister(
    registerTablePlugin(editor),
    registerTableSelectionObserver(editor),
    registerTableCellUnmergeTransform(editor),
    editor.registerNodeTransform(TableNode, (table) => {
      $keepPlain(table);
      // Somewhere to go on writing after it.
      if (editor.isEditable() && !table.getNextSibling()) table.insertAfter($createParagraphNode());
    }),
    editor.registerNodeTransform(TableRowNode, $tidy),
    editor.registerNodeTransform(TableCellNode, (cell) => {
      $keepLine(cell);
      $tidy(cell);
    }),
    editor.registerCommand(KEY_TAB_COMMAND, $tabAddsRow, COMMAND_PRIORITY_CRITICAL),
    editor.registerCommand(INSERT_PARAGRAPH_COMMAND, $enter, COMMAND_PRIORITY_CRITICAL),
    editor.registerCommand(
      INSERT_LINE_BREAK_COMMAND,
      () => $selectedTable() !== null,
      COMMAND_PRIORITY_CRITICAL
    )
  );
};
