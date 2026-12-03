import { buildEditorFromExtensions } from "@lexical/extension";
import { $convertToMarkdownString } from "@lexical/markdown";
import { RichTextExtension } from "@lexical/rich-text";
import {
  $createTextNode,
  $getRoot,
  $getSelection,
  $isRangeSelection,
  defineExtension,
  type LexicalEditor,
  type RangeSelection,
  type TextNode,
} from "lexical";
import { describe, expect, it } from "vitest";

import { markdownTransformers } from "@/ui/editor/extensions/markdown-shortcuts-extension";
import { TitleExtension } from "@/ui/editor/extensions/title-extension";
import { $createSubtitleNode, $createTitleNode } from "@/ui/editor/nodes/title-node";

/** A Title, "Report", over a Subtitle, "Spring", with the caret `at` in the
 *  Title's words. */
function makeEditor(at: number): LexicalEditor {
  const editor = buildEditorFromExtensions(
    defineExtension({
      name: "@test/title",
      dependencies: [RichTextExtension, TitleExtension],
      onError: (error) => {
        throw error;
      },
    })
  );
  // Deleting measures the page, so the editor needs one.
  editor.setRootElement(document.createElement("div"));
  editor.update(
    () => {
      const title = $createTitleNode().append($createTextNode("Report"));
      $getRoot()
        .clear()
        .append(title, $createSubtitleNode().append($createTextNode("Spring")));
      (title.getFirstChild() as TextNode).select(at, at);
    },
    { discrete: true }
  );
  return editor;
}

const act = (editor: LexicalEditor, gesture: (selection: RangeSelection) => void) =>
  editor.update(
    () => {
      const selection = $getSelection();
      if ($isRangeSelection(selection)) gesture(selection);
    },
    { discrete: true }
  );

const blocks = (editor: LexicalEditor) =>
  editor
    .getEditorState()
    .toJSON()
    .root.children.map((block) => block.type);

describe("a Title and a Subtitle", () => {
  it("are kept as their type alone, as a paragraph is", () => {
    const [title, subtitle] = makeEditor(0).getEditorState().toJSON().root.children;
    for (const [block, type] of [
      [title, "title"],
      [subtitle, "subtitle"],
    ] as const) {
      expect(block).toMatchObject({ type, version: 1 });
      expect(Object.keys(block).sort()).toEqual([
        "children",
        "direction",
        "format",
        "indent",
        "textFormat",
        "textStyle",
        "type",
        "version",
      ]);
    }
  });

  it("go on in Normal text after Enter at the end, and split in the middle", () => {
    const atEnd = makeEditor(6);
    act(atEnd, (selection) => selection.insertParagraph());
    expect(blocks(atEnd)).toEqual(["title", "paragraph", "subtitle"]);

    const inMiddle = makeEditor(3);
    act(inMiddle, (selection) => selection.insertParagraph());
    expect(blocks(inMiddle)).toEqual(["title", "title", "subtitle"]);
  });

  it("turn into Normal text on Backspace at the start of the document", () => {
    const editor = makeEditor(0);
    act(editor, (selection) => selection.deleteCharacter(true));
    expect(blocks(editor)).toEqual(["paragraph", "subtitle"]);
    expect(editor.getEditorState().read(() => $getRoot().getTextContent())).toContain("Report");
  });

  it("are written to Markdown as a heading and a line of its own", () => {
    const markdown = makeEditor(0)
      .getEditorState()
      .read(() => $convertToMarkdownString(markdownTransformers([])));
    expect(markdown).toBe("# Report\n\nSpring");
  });
});
