import {
  $convertFromMarkdownString,
  $convertToMarkdownString,
  CHECK_LIST,
  ELEMENT_TRANSFORMERS,
  type ElementTransformer,
  MULTILINE_ELEMENT_TRANSFORMERS,
  TEXT_FORMAT_TRANSFORMERS,
  TEXT_MATCH_TRANSFORMERS,
  type Transformer,
} from "@lexical/markdown";
import {
  $computeTableMapSkipCellCheck,
  $createTableCellNode,
  $createTableNode,
  $createTableRowNode,
  $isTableCellNode,
  $isTableNode,
  $isTableRowNode,
  TableCellHeaderStates,
  TableCellNode,
  type TableMapType,
  TableNode,
  TableRowNode,
} from "@lexical/table";
import {
  $isElementNode,
  $isParagraphNode,
  $isTextNode,
  type ElementFormatType,
  type LexicalNode,
} from "lexical";

import type { CellAlign } from "@/ui/cell-format";
import { $getCellStyle, $setCellStyle } from "@/ui/editor/extensions/table-cell-format-extension";
// import { EMOJI } from "@/ui/editor/transformers/markdown-emoji-transformer"
import { HR } from "@/ui/editor/transformers/markdown-hr-transformer";
import { IMAGE } from "@/ui/editor/transformers/markdown-image-transformer";
import { STATUS } from "@/ui/editor/transformers/markdown-status-transformer";

// import { TWEET } from "@/ui/editor/transformers/markdown-tweet-transformer"

// Tables, with MultiMarkdown's syntax for merged cells.
const TABLE_ROW_REG_EXP = /^(?:\|)(.+)(?:\|)\s?$/;
const TABLE_ROW_DIVIDER_REG_EXP = /^(\| ?:?-+:? ?)+\|\s?$/;

/** One row of a markdown table, as MultiMarkdown writes merged cells: a
 * cell followed by an empty `||` spans the next column too, and a cell that
 * reads `^^` is the one above reaching down into this row. */
interface ParsedCell {
  text: string;
  colSpan: number;
  /** `^^`: this position belongs to the cell above. */
  up: boolean;
}

const parseRow = (textContent: string): ParsedCell[] | null => {
  const match = textContent.match(TABLE_ROW_REG_EXP);
  if (!match?.[1]) {
    return null;
  }
  const cells: ParsedCell[] = [];
  // A pipe inside a cell is written `\|` — a link's alias, or the character
  // itself — so only a bare one ends the cell.
  for (const raw of match[1].split(/(?<!\\)\|/)) {
    const segment = raw.replace(/\\\|/g, "|");
    // Nothing at all between two pipes is a span, not an empty cell — an
    // empty cell is written with a space in it.
    if (segment === "" && cells.length > 0) {
      cells[cells.length - 1].colSpan += 1;
      continue;
    }
    cells.push({ text: segment.trim(), colSpan: 1, up: segment.trim() === "^^" });
  }
  return cells;
};

const gridWidth = (cells: ParsedCell[]) => cells.reduce((sum, cell) => sum + cell.colSpan, 0);

/** A block's own alignment, as a column's would be; justified text has no
 *  column mark. */
const ALIGNED: Partial<Record<ElementFormatType, string>> = {
  left: "left",
  start: "left",
  center: "center",
  right: "right",
  end: "right",
  justify: "justify",
};
const MARKS: Record<string, string> = { center: ":---:", right: "---:" };

/** The line under a table's header: a column takes the alignment every
 *  paragraph with words in its cells below the header has, its own or else
 *  its cell's, as GFM aligns a column and never a cell. */
function $divider(map: TableMapType, width: number): string {
  const found = Array.from({ length: width }, () => new Set<string>());
  map.forEach((line, row) => {
    line.forEach(({ cell, startRow, startColumn }, column) => {
      if (startRow !== row || startColumn !== column) return;
      if (cell.hasHeaderState(TableCellHeaderStates.ROW)) return;
      const own = $getCellStyle(cell).align ?? "left";
      for (const block of cell.getChildren()) {
        if ($isElementNode(block) && block.getTextContent().trim()) {
          found[column].add(ALIGNED[block.getFormatType()] ?? own);
        }
      }
    });
  });
  const marks = found.map((aligns) => (aligns.size === 1 && MARKS[[...aligns][0]]) || "---");
  return `| ${marks.join(" | ")} |`;
}

/** Each column's alignment a divider line marks: `:---:` centered, `---:`
 *  right; left is every cell's own. */
const parseDivider = (line: string): (CellAlign | undefined)[] =>
  line
    .split("|")
    .slice(1, -1)
    .map((mark) => mark.trim())
    .map((mark) => (mark.endsWith(":") ? (mark.startsWith(":") ? "center" : "right") : undefined));

/** Append parsed rows to a table, reaching `^^` cells up into the row above
 * and padding a short row out to the table's width. A new cell takes the
 * alignment of the one above it, which a header row has from the divider. */
function $appendRows(
  table: TableNode,
  rows: ParsedCell[][],
  width: number,
  cellTransformers: Transformer[]
): void {
  for (const cells of rows) {
    const [map] = $computeTableMapSkipCellCheck(table, null, null);
    const above = map[map.length - 1];
    const row = $createTableRowNode();
    let column = 0;
    for (const cell of cells) {
      const owner = cell.up ? above?.[column]?.cell : undefined;
      if (owner) {
        owner.setRowSpan(owner.getRowSpan() + 1);
      } else {
        const created = $createTableCell(cell.up ? "" : cell.text, cellTransformers);
        if (cell.colSpan > 1) {
          created.setColSpan(cell.colSpan);
        }
        const align = above?.[column] && $getCellStyle(above[column].cell).align;
        if (align) {
          $setCellStyle(created, { align });
        }
        row.append(created);
      }
      column += cell.colSpan;
    }
    for (; column < width; column++) {
      row.append($createTableCell("", cellTransformers));
    }
    table.append(row);
  }
}

const tableWidth = (table: TableNode): number => {
  const [map] = $computeTableMapSkipCellCheck(table, null, null);
  return map[0]?.length ?? 0;
};

/** Tables, whose cells are read and written with the core's text transformers
 *  and the host's (`inline`). */
export const createTableTransformer = (inline: readonly Transformer[]): ElementTransformer => {
  const cellTransformers: Transformer[] = [
    HR,
    IMAGE,
    // EMOJI,
    // TWEET,
    CHECK_LIST,
    // What a cell points at, as anywhere else in the page.
    STATUS,
    ...inline,
    ...ELEMENT_TRANSFORMERS,
    ...MULTILINE_ELEMENT_TRANSFORMERS,
    ...TEXT_FORMAT_TRANSFORMERS,
    ...TEXT_MATCH_TRANSFORMERS,
  ];
  return {
    dependencies: [TableNode, TableRowNode, TableCellNode],
    export: (node: LexicalNode) => {
      if (!$isTableNode(node)) {
        return null;
      }

      const [map] = $computeTableMapSkipCellCheck(node, null, null);
      const width = map[0]?.length ?? 0;
      const output: string[] = [];

      map.forEach((line, rowIndex) => {
        const parts: string[] = [];
        let isHeaderRow = false;
        for (let column = 0; column < width; column++) {
          const entry = line[column];
          if (!entry || entry.startColumn !== column) {
            continue;
          }
          const span = entry.cell.getColSpan();
          const pipes = "|".repeat(Math.max(0, span - 1));
          if (entry.startRow !== rowIndex) {
            parts.push(`| ^^ ${pipes}`);
            continue;
          }
          if (entry.cell.__headerState === TableCellHeaderStates.ROW) {
            isHeaderRow = true;
          }
          const text = $convertToMarkdownString(cellTransformers, entry.cell)
            .replace(/\n/g, "\\n")
            .replace(/\|/g, "\\|");
          parts.push(`| ${text} ${pipes}`);
        }
        output.push(`${parts.join("")}|`);
        if (isHeaderRow) {
          output.push($divider(map, width));
        }
      });

      return output.join("\n");
    },
    regExp: TABLE_ROW_REG_EXP,
    replace: (parentNode, _1, match) => {
      // Header row
      if (TABLE_ROW_DIVIDER_REG_EXP.test(match[0])) {
        const table = parentNode.getPreviousSibling();
        if (!table || !$isTableNode(table)) {
          return;
        }

        const rows = table.getChildren();
        const lastRow = rows[rows.length - 1];
        if (!lastRow || !$isTableRowNode(lastRow)) {
          return;
        }

        // Add header state to row cells
        lastRow.getChildren().forEach((cell) => {
          if (!$isTableCellNode(cell)) {
            return;
          }
          cell.setHeaderStyles(TableCellHeaderStates.ROW, TableCellHeaderStates.ROW);
        });

        // And each column's alignment, which the rows below take from them.
        const aligns = parseDivider(match[0]);
        const [map] = $computeTableMapSkipCellCheck(table, null, null);
        map[map.length - 1]?.forEach(({ cell, startColumn }, column) => {
          const align = aligns[column];
          if (startColumn === column && align) {
            $setCellStyle(cell, { align });
          }
        });

        // Remove line
        parentNode.remove();
        return;
      }

      const matchCells = parseRow(match[0]);

      if (matchCells == null) {
        return;
      }

      const rows = [matchCells];
      let sibling = parentNode.getPreviousSibling();
      let width = gridWidth(matchCells);

      while (sibling) {
        if (!$isParagraphNode(sibling)) {
          break;
        }

        if (sibling.getChildrenSize() !== 1) {
          break;
        }

        const firstChild = sibling.getFirstChild();

        if (!$isTextNode(firstChild)) {
          break;
        }

        const cells = parseRow(firstChild.getTextContent());

        if (cells == null) {
          break;
        }

        width = Math.max(width, gridWidth(cells));
        rows.unshift(cells);
        const previousSibling = sibling.getPreviousSibling();
        sibling.remove();
        sibling = previousSibling;
      }

      const previousSibling = parentNode.getPreviousSibling();
      if ($isTableNode(previousSibling) && tableWidth(previousSibling) === width) {
        $appendRows(previousSibling, rows, width, cellTransformers);
        parentNode.remove();
        previousSibling.selectEnd();
        return;
      }

      const table = $createTableNode();
      $appendRows(table, rows, width, cellTransformers);
      parentNode.replace(table);
      table.selectEnd();
    },
    type: "element",
  };
};

const $createTableCell = (textContent: string, transformers: Transformer[]): TableCellNode => {
  textContent = textContent.replace(/\\n/g, "\n");
  const cell = $createTableCellNode(TableCellHeaderStates.NO_STATUS);
  $convertFromMarkdownString(textContent, transformers, cell);
  return cell;
};
