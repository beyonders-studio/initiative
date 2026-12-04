import { buildEditorFromExtensions } from "@lexical/extension";
import { RichTextExtension } from "@lexical/rich-text";
import {
  $createTableCellNode,
  $createTableNode,
  $createTableRowNode,
  $isTableCellNode,
  TableCellHeaderStates,
  TableCellNode,
  TableNode,
  TableRowNode,
} from "@lexical/table";
import {
  $createParagraphNode,
  $createTextNode,
  $getRoot,
  $isElementNode,
  $isTextNode,
  defineExtension,
  type LexicalEditor,
} from "lexical";
import { describe, expect, it } from "vitest";

import { type CellStyle, pickCellStyle, styleFromCss } from "@/ui/cell-format";
import {
  $borderCells,
  $getCellStyle,
  $setCellStyle,
  TableCellFormatExtension,
} from "@/ui/editor/extensions/table-cell-format-extension";

function makeEditor(): LexicalEditor {
  return buildEditorFromExtensions(
    defineExtension({
      name: "@test/table-cell-format",
      nodes: [TableNode, TableRowNode, TableCellNode],
      dependencies: [RichTextExtension, TableCellFormatExtension],
      onError: (error) => {
        throw error;
      },
    })
  );
}

function update(editor: LexicalEditor, fn: () => void) {
  editor.update(fn, { discrete: true });
}

/** A table of `rows` × `columns` cells, each holding its position. */
function $table(rows: number, columns: number): TableCellNode[][] {
  const grid = Array.from({ length: rows }, (_, r) =>
    Array.from({ length: columns }, (_, c) =>
      $createTableCellNode(
        r === 0 ? TableCellHeaderStates.ROW : TableCellHeaderStates.NO_STATUS
      ).append($createParagraphNode().append($createTextNode(`${r}:${c}`)))
    )
  );
  $getRoot()
    .clear()
    .append(
      $createTableNode().append(...grid.map((cells) => $createTableRowNode().append(...cells)))
    );
  return grid;
}

/** The cells of the document's first table, row by row. */
const $cells = (): TableCellNode[][] =>
  ($getRoot().getFirstChildOrThrow() as TableNode)
    .getChildren()
    .map((row) => (row as TableRowNode).getChildren().filter($isTableCellNode));

const edge = { style: "thin", color: "#475569" } as const;

const FORMAT: CellStyle = {
  bold: true,
  underline: true,
  color: "#123456",
  fill: "#fff7cc",
  align: "center",
  valign: "middle",
  fontSize: 18,
  border: { top: edge, left: { style: "dashed", color: "#ff0000" } },
};

describe("a table cell's format", () => {
  it("keeps fill and vertical alignment in Lexical's fields and the rest as state", () => {
    const editor = makeEditor();
    update(editor, () => $setCellStyle($table(1, 1)[0][0], FORMAT));
    const json = editor.getEditorState().toJSON();
    const [table] = json.root.children as unknown as Array<{
      children: Array<{ children: Array<Record<string, unknown>> }>;
    }>;
    expect(table.children[0].children[0]).toMatchObject({
      backgroundColor: "#fff7cc",
      verticalAlign: "middle",
      $: {
        bold: true,
        underline: true,
        color: "#123456",
        align: "center",
        fontSize: 18,
        border: FORMAT.border,
      },
    });

    const restored = makeEditor();
    restored.setEditorState(restored.parseEditorState(json));
    update(restored, () => {
      const [[cell]] = $cells();
      expect($getCellStyle(cell)).toEqual(FORMAT);
      $setCellStyle(cell, { bold: undefined, fill: undefined, valign: "top", border: undefined });
      expect($getCellStyle(cell)).toEqual({
        underline: true,
        color: "#123456",
        align: "center",
        fontSize: 18,
      });
    });
  });

  it("is drawn on the cell, and undrawn when taken off", () => {
    const editor = makeEditor();
    const root = document.createElement("div");
    editor.setRootElement(root);
    update(editor, () => $setCellStyle($table(1, 1)[0][0], FORMAT));
    const td = () => root.querySelector("th, td") as HTMLElement;
    expect(styleFromCss(td().style)).toEqual(FORMAT);

    update(editor, () => $setCellStyle($cells()[0][0], { bold: undefined, border: undefined }));
    expect(styleFromCss(td().style)).toEqual({
      underline: true,
      color: "#123456",
      fill: "#fff7cc",
      align: "center",
      valign: "middle",
      fontSize: 18,
    });
  });

  it("takes a cell style's look in place of its own formatting", () => {
    const editor = makeEditor();
    const root = document.createElement("div");
    editor.setRootElement(root);
    update(editor, () => {
      const [[cell]] = $table(1, 1);
      $setCellStyle(cell, FORMAT);
      $setCellStyle(cell, pickCellStyle("good"));
      expect($getCellStyle(cell)).toEqual({ style: "good", color: "#006100", fill: "#c6efce" });
    });
    const td = root.querySelector("th, td") as HTMLElement;
    expect(styleFromCss(td.style)).toEqual({ color: "#006100", fill: "#c6efce" });
  });

  it("is copied out with the cell and pasted back as it was, its words left alone", () => {
    const editor = makeEditor();
    const exportCell = TableCellFormatExtension.html?.export?.get(TableCellNode);
    const importCell = TableCellFormatExtension.html?.import?.td;
    let td: HTMLElement | undefined;
    update(editor, () => {
      const [[cell]] = $table(1, 1);
      $setCellStyle(cell, FORMAT);
      td = exportCell?.(editor, cell).element as HTMLElement;
    });
    if (!td || !importCell) throw new Error("no cell");
    // Lexical's own grid and default width are not the cell's format.
    expect(td.style.borderRight).toBe("");
    expect(td.style.width).toBe("");
    expect(styleFromCss(td.style)).toEqual(FORMAT);

    const pasted = td;
    update(editor, () => {
      const output = importCell(pasted)?.conversion(pasted);
      const cell = output?.node;
      if (Array.isArray(cell) || !$isTableCellNode(cell)) throw new Error("no cell pasted");
      expect($getCellStyle(cell)).toEqual(FORMAT);
      const [paragraph] = output?.after?.([$createTextNode("words")]) ?? [];
      const words = $isElementNode(paragraph) ? paragraph.getFirstChild() : null;
      expect($isTextNode(words) && words.getFormat()).toBe(0);
      expect($isTextNode(words) && words.getStyle()).toBe("");
    });
    expect(pasted.style.fontWeight).toBe("600");
  });
});

describe("drawing a border over cells", () => {
  it("boxes the block the cells make, a merged cell by the edges it reaches", () => {
    const editor = makeEditor();
    update(editor, () => {
      const grid = $table(3, 3);
      // The top-left cell takes the first two columns of its row.
      grid[0][0].setColSpan(2);
      grid[0][1].remove();
      $borderCells([grid[0][0], grid[1][0], grid[1][1]], "outer", edge);
      expect($getCellStyle(grid[0][0]).border).toEqual({ top: edge, left: edge, right: edge });
      expect($getCellStyle(grid[1][0]).border).toEqual({ left: edge, bottom: edge });
      expect($getCellStyle(grid[1][1]).border).toEqual({ right: edge, bottom: edge });
      expect($getCellStyle(grid[2][2]).border).toBeUndefined();

      // One side goes the way the first cell says, for every cell.
      $borderCells([grid[1][0], grid[1][1]], "left", edge);
      expect($getCellStyle(grid[1][0]).border).toEqual({ bottom: edge });
      expect($getCellStyle(grid[1][1]).border).toEqual({ right: edge, bottom: edge });
    });
  });
});
