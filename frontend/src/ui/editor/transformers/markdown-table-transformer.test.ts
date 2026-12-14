import { buildEditorFromExtensions } from "@lexical/extension";
import { $convertFromMarkdownString, $convertToMarkdownString } from "@lexical/markdown";
import { RichTextExtension } from "@lexical/rich-text";
import {
  $isTableCellNode,
  $isTableNode,
  TableCellNode,
  TableNode,
  TableRowNode,
} from "@lexical/table";
import { $getRoot, $isElementNode, defineExtension, type LexicalEditor } from "lexical";
import { describe, expect, it } from "vitest";

import { $getCellStyle, $setCellStyle } from "@/ui/editor/extensions/table-cell-format-extension";
import { createTableTransformer } from "@/ui/editor/transformers/markdown-table-transformer";

const TABLE = createTableTransformer([]);

function makeEditor(): LexicalEditor {
  return buildEditorFromExtensions(
    defineExtension({
      name: "@test/table-markdown",
      dependencies: [RichTextExtension],
      nodes: [TableNode, TableRowNode, TableCellNode],
      onError: (error) => {
        throw error;
      },
    })
  );
}

/** Each cell of the table as `describe(cell)` has it, row by row. */
function cellsOf(
  editor: LexicalEditor,
  describe = (cell: TableCellNode) =>
    `${cell.getTextContent()}:${cell.getColSpan()}:${cell.getRowSpan()}`
): string[][] {
  let rows: string[][] = [];
  editor.getEditorState().read(() => {
    const table = $getRoot().getFirstChild();
    if (!$isTableNode(table)) throw new Error("no table");
    rows = table
      .getChildren()
      .map((row) => (row as TableRowNode).getChildren().filter($isTableCellNode).map(describe));
  });
  return rows;
}

function roundTrip(editor: LexicalEditor, markdown: string[]): string[] {
  let exported = "";
  editor.update(() => $convertFromMarkdownString(markdown.join("\n"), [TABLE]), {
    discrete: true,
  });
  editor.getEditorState().read(() => {
    exported = $convertToMarkdownString([TABLE]);
  });
  return exported.split("\n");
}

const MERGED = ["| Name | Detail ||", "| --- | --- | --- |", "| Tall | a | b |", "| ^^ | c | d |"];

describe("tables in markdown", () => {
  it("read MultiMarkdown's merged cells", () => {
    const editor = makeEditor();
    editor.update(() => $convertFromMarkdownString(MERGED.join("\n"), [TABLE]), {
      discrete: true,
    });
    expect(cellsOf(editor)).toEqual([
      ["Name:1:1", "Detail:2:1"],
      ["Tall:1:2", "a:1:1", "b:1:1"],
      ["c:1:1", "d:1:1"],
    ]);
  });

  it("write them back the same way", () => {
    const editor = makeEditor();
    let exported = "";
    editor.update(() => $convertFromMarkdownString(MERGED.join("\n"), [TABLE]), {
      discrete: true,
    });
    editor.getEditorState().read(() => {
      exported = $convertToMarkdownString([TABLE]);
    });
    expect(exported.split("\n")).toEqual(MERGED);
  });

  it("leave a table without merges as it always was", () => {
    const editor = makeEditor();
    const plain = ["| a | b |", "| --- | --- |", "| c |  |"];
    let exported = "";
    editor.update(() => $convertFromMarkdownString(plain.join("\n"), [TABLE]), {
      discrete: true,
    });
    editor.getEditorState().read(() => {
      exported = $convertToMarkdownString([TABLE]);
    });
    expect(cellsOf(editor)).toEqual([
      ["a:1:1", "b:1:1"],
      ["c:1:1", ":1:1"],
    ]);
    expect(exported.split("\n")).toEqual(plain);
  });

  it("give a column the alignment its divider marks, and write it back", () => {
    const editor = makeEditor();
    const exported = roundTrip(editor, [
      "| Item | Qty | Note |",
      "| :--- | ---: | :---: |",
      "| Tea | 5 | hot |",
      "| Cake | 2 |  |",
    ]);
    expect(cellsOf(editor, (cell) => $getCellStyle(cell).align ?? "-")).toEqual([
      ["-", "right", "center"],
      ["-", "right", "center"],
      ["-", "right", "center"],
    ]);
    // Left is every cell's own, so it needs no mark.
    expect(exported).toEqual([
      "| Item | Qty | Note |",
      "| --- | ---: | :---: |",
      "| Tea | 5 | hot |",
      "| Cake | 2 |  |",
    ]);
  });

  it("mark a column only when every paragraph below its header agrees", () => {
    const editor = makeEditor();
    roundTrip(editor, ["| a | b |", "| --- | --- |", "| c | d |", "| e | f |"]);
    let exported = "";
    editor.update(
      () => {
        const table = $getRoot().getFirstChild();
        if (!$isTableNode(table)) throw new Error("no table");
        const [, [c, d], [e, f]] = table
          .getChildren()
          .map((row) => (row as TableRowNode).getChildren().filter($isTableCellNode));
        // A paragraph's own alignment wins over its cell's.
        $setCellStyle(c, { align: "center" });
        const paragraph = c.getFirstChild();
        if ($isElementNode(paragraph)) paragraph.setFormat("right");
        $setCellStyle(e, { align: "right" });
        $setCellStyle(d, { align: "center" });
        $setCellStyle(f, { align: "right" });
        exported = $convertToMarkdownString([TABLE]);
      },
      { discrete: true }
    );
    expect(exported.split("\n")[1]).toBe("| ---: | --- |");
  });

  it("keep a pipe inside a cell, written the way GFM escapes it", () => {
    const editor = makeEditor();
    const piped = ["| either \\| or | b |", "| --- | --- |"];
    let exported = "";
    editor.update(() => $convertFromMarkdownString(piped.join("\n"), [TABLE]), {
      discrete: true,
    });
    editor.getEditorState().read(() => {
      exported = $convertToMarkdownString([TABLE]);
    });
    expect(cellsOf(editor)).toEqual([["either | or:1:1", "b:1:1"]]);
    expect(exported.split("\n")).toEqual(piped);
  });
});
