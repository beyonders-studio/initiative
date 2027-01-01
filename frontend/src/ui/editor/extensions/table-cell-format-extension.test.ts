import { $getHtmlContent } from "@lexical/clipboard";
import { buildEditorFromExtensions } from "@lexical/extension";
import { ListExtension } from "@lexical/list";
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
  $getSelection,
  $isElementNode,
  $isTextNode,
  defineExtension,
  KEY_TAB_COMMAND,
  type LexicalEditor,
  type ParagraphNode,
} from "lexical";
import { describe, expect, it } from "vitest";

import { type CellStyle, NO_LINE, pickCellStyle, styleFromCss } from "@/ui/cell-format";
import {
  $borderCells,
  $getCellStyle,
  $setCellStyle,
  TableCellFormatExtension,
} from "@/ui/editor/extensions/table-cell-format-extension";
import {
  $distributeColumns,
  $getAutoFit,
  $setAutoFit,
  $setColumnWidth,
  TableCommandsExtension,
} from "@/ui/editor/extensions/table-commands-extension";
import { $setTableFormat } from "@/ui/editor/extensions/table-style";
import { $sortTable } from "@/ui/table-editing";

function makeEditor(): LexicalEditor {
  return buildEditorFromExtensions(
    defineExtension({
      name: "@test/table-cell-format",
      nodes: [TableNode, TableRowNode, TableCellNode],
      // Lists for the suggestions Tab's command looks to, which watch list items.
      dependencies: [
        RichTextExtension,
        ListExtension,
        TableCellFormatExtension,
        TableCommandsExtension,
      ],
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

  it("draws its text to read on its fill, never over a color somebody picked", () => {
    const editor = makeEditor();
    const root = document.createElement("div");
    editor.setRootElement(root);
    update(editor, () => {
      const [[plain, picked, bare]] = $table(1, 3);
      $setCellStyle(plain, { fill: "#ffffff" });
      $setCellStyle(picked, { fill: "#ffffff", color: "#eeeeee" });
      $setCellStyle(bare, { bold: true });
    });
    const [plain, picked, bare] = root.querySelectorAll<HTMLElement>("th");
    expect(plain.style.color).toBe("rgb(15, 23, 42)");
    expect(plain).toHaveAttribute("data-ink");
    expect(picked.style.color).toBe("rgb(238, 238, 238)");
    expect(picked).not.toHaveAttribute("data-ink");
    expect(bare.style.color).toBe("");
    // It is drawn and no more: the cell still says no color of its own.
    update(editor, () => expect($getCellStyle($cells()[0][0])).toEqual({ fill: "#ffffff" }));

    update(editor, () => $setCellStyle($cells()[0][0], { fill: undefined }));
    const unfilled = root.querySelector<HTMLElement>("th");
    expect(unfilled?.style.color).toBe("");
    expect(unfilled?.style.getPropertyValue("--cell-ink")).toBe("");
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

  it("has no line on a side a cell pasted from Word leaves out", () => {
    const table = document.createElement("table");
    table.className = "MsoTableGrid";
    const td = table.insertRow().insertCell();
    td.style.borderTop = "1pt solid #000000";
    update(makeEditor(), () => {
      const cell = TableCellFormatExtension.html?.import?.td(td)?.conversion(td)?.node;
      if (Array.isArray(cell) || !$isTableCellNode(cell)) throw new Error("no cell pasted");
      expect($getCellStyle(cell).border).toEqual({
        top: { style: "thin", color: "#000000" },
        right: NO_LINE,
        bottom: NO_LINE,
        left: NO_LINE,
      });
    });
  });
});

describe("a table's style", () => {
  /** A 4 x 2 table in a style, with the header Lexical gives its first row. */
  function styled() {
    const editor = makeEditor();
    const root = document.createElement("div");
    editor.setRootElement(root);
    update(editor, () => {
      $table(4, 2);
      $setTableFormat($getRoot().getFirstChildOrThrow() as TableNode, { style: "header-gray" });
    });
    const fills = () =>
      [...root.querySelectorAll("tr")].map(
        (row) => (row.firstElementChild as HTMLElement).style.backgroundColor
      );
    return { editor, root, fills };
  }

  it("stripes the rows it has, over as they move, and under a cell's own fill", () => {
    const { editor, fills } = styled();
    const [header, stripe, plain] = fills();
    expect(new Set([header, stripe, plain]).size).toBe(3);
    expect(fills()).toEqual([header, stripe, plain, stripe]);

    update(editor, () => $cells()[1][0].getParentOrThrow().remove());
    expect(fills()).toEqual([header, stripe, plain]);

    update(editor, () => $setCellStyle($cells()[2][0], { fill: "#ff0000" }));
    expect(fills()).toEqual([header, stripe, "rgb(255, 0, 0)"]);
    update(editor, () => $setCellStyle($cells()[2][0], { fill: undefined }));
    expect(fills()).toEqual([header, stripe, plain]);
  });

  it("is never written to a cell, and is undrawn when taken off", () => {
    const { editor, fills } = styled();
    editor.getEditorState().read(() => expect($getCellStyle($cells()[1][0]).fill).toBeUndefined());
    update(editor, () =>
      $setTableFormat($getRoot().getFirstChildOrThrow() as TableNode, { style: undefined })
    );
    expect(fills()[1]).toBe("");
  });

  it("goes out with the cells copied, for an app without it", () => {
    const { editor } = styled();
    let html = "";
    update(editor, () => {
      html = $getHtmlContent(editor, $getRoot().select(0, 1));
    });
    const page = new DOMParser().parseFromString(html, "text/html");
    const rows = [...page.querySelectorAll("tr")];
    const fill = (row: number) =>
      (rows[row].firstElementChild as HTMLElement).style.backgroundColor;
    expect(fill(1)).toMatch(/^rgb/);
    expect(fill(2)).not.toBe(fill(1));
    expect(fill(3)).toBe(fill(1));
  });

  it("keeps its total row last in a sort", () => {
    const { editor } = styled();
    update(editor, () => {
      const table = $getRoot().getFirstChildOrThrow() as TableNode;
      $setTableFormat(table, { totalRow: true });
      $sortTable(table, 0, true);
    });
    editor
      .getEditorState()
      .read(() =>
        expect($cells().map((row) => row[0].getTextContent())).toEqual(["0:0", "2:0", "1:0", "3:0"])
      );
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

      // One side is the block's own, taken off where it has its line.
      $borderCells([grid[1][0], grid[1][1]], "left", edge);
      expect($getCellStyle(grid[1][0]).border).toEqual({ left: NO_LINE, bottom: edge });
      expect($getCellStyle(grid[1][1]).border).toEqual({ right: edge, bottom: edge });
    });
  });

  it("takes a line off both cells it is between, and draws one back on its own", () => {
    const editor = makeEditor();
    update(editor, () => {
      const grid = $table(2, 2);
      const none = { top: NO_LINE, right: NO_LINE, bottom: NO_LINE, left: NO_LINE };
      $borderCells([grid[0][0]], "none", edge);
      expect($getCellStyle(grid[0][0]).border).toEqual(none);
      expect($getCellStyle(grid[0][1]).border).toEqual({ left: NO_LINE });
      expect($getCellStyle(grid[1][0]).border).toEqual({ top: NO_LINE });
      expect($getCellStyle(grid[1][1]).border).toBeUndefined();

      $borderCells(grid.flat(), "none", edge);
      $borderCells(grid[0], "bottom", edge);
      expect($getCellStyle(grid[0][0]).border).toEqual({ ...none, bottom: edge });
      // A box round a table with no lines leaves it with none inside.
      $borderCells(grid.flat(), "outer", edge);
      expect($getCellStyle(grid[1][1]).border).toEqual({ ...none, right: edge, bottom: edge });
    });
  });
});

describe("the table's commands", () => {
  const $firstTable = () => $getRoot().getFirstChildOrThrow() as TableNode;

  it("keep a column's width once set, where the table filled the page", () => {
    const editor = makeEditor();
    update(editor, () => {
      $table(2, 2);
      $firstTable().setColWidths([100, 100]);
      $setAutoFit(editor, $firstTable(), "window");
      expect($getAutoFit($firstTable())).toBe("window");
      $setColumnWidth(editor, $firstTable(), 1, 1, 150);
      expect($getAutoFit($firstTable())).toBe("fixed");
      expect($firstTable().getColWidths()?.[1]).toBe(150);
    });
  });

  it("sort the rows under the header by a column, as the host orders them", () => {
    const editor = makeEditor();
    update(editor, () => {
      const grid = $table(5, 2);
      for (const [row, words] of [
        [1, "item 10"],
        [2, ""],
        [3, "item 9"],
        [4, "b"],
      ] as const) {
        (grid[row][1].getFirstChildOrThrow() as ParagraphNode)
          .clear()
          .append($createTextNode(words));
      }
    });
    const column = () => editor.read(() => $cells().map((row) => row[1].getTextContent()));

    update(editor, () => $sortTable($firstTable(), 1, false));
    expect(column()).toEqual(["0:1", "b", "item 9", "item 10", ""]);
    update(editor, () => $sortTable($firstTable(), 1, true));
    expect(column()).toEqual(["0:1", "item 10", "item 9", "b", ""]);
  });

  it("share columns' width evenly, the width they take together kept", () => {
    const editor = makeEditor();
    update(editor, () => {
      $table(1, 3);
      $firstTable().setColWidths([100, 200, 300]);
      $distributeColumns(editor, $firstTable(), 0, 1);
      expect($firstTable().getColWidths()).toEqual([150, 150, 300]);
      $distributeColumns(editor, $firstTable(), 0, Infinity);
      expect($firstTable().getColWidths()).toEqual([200, 200, 200]);
    });
  });

  it("add a row on Tab in the last cell and move into it", () => {
    const editor = makeEditor();
    const tab = () =>
      update(editor, () =>
        editor.dispatchCommand(KEY_TAB_COMMAND, new KeyboardEvent("keydown", { key: "Tab" }))
      );
    update(editor, () => $table(2, 2)[1][0].selectEnd());
    tab();
    expect(editor.read(() => $cells().length)).toBe(2);

    update(editor, () => $cells()[1][1].selectEnd());
    tab();
    editor.read(() => {
      expect($cells().length).toBe(3);
      expect($getSelection()?.getNodes()[0]?.is($cells()[2][0].getFirstChild())).toBe(true);
    });
  });
});
