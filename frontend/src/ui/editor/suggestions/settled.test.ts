import { buildEditorFromExtensions } from "@lexical/extension";
import { RichTextExtension } from "@lexical/rich-text";
import { $patchStyleText } from "@lexical/selection";
import {
  $createParagraphNode,
  $createTextNode,
  $getRoot,
  defineExtension,
  type ElementNode,
  type LexicalEditor,
  type TextNode,
} from "lexical";
import { describe, expect, it } from "vitest";

import { type SerializedNode, settled } from "./settled";
import {
  $settle,
  $suggestBreak,
  $suggestDeletion,
  $suggestFormat,
  $suggestFormatting,
  $suggestText,
} from "./suggestion";
import { $commentOnSelection, $listCommentedWords, $removeComment } from "./word-comments";

function makeEditor(...paragraphs: string[]): LexicalEditor {
  const editor = buildEditorFromExtensions(
    defineExtension({
      name: "@test/settled",
      dependencies: [RichTextExtension],
      onError: (error) => {
        throw error;
      },
    })
  );
  update(editor, () => {
    $getRoot()
      .clear()
      .append(...paragraphs.map((text) => $createParagraphNode().append($createTextNode(text))));
  });
  return editor;
}

function update(editor: LexicalEditor, fn: () => void) {
  editor.update(fn, { discrete: true });
}

const $text = (index: number) =>
  ($getRoot().getChildAtIndex(index) as ElementNode).getFirstDescendant() as TextNode;

const root = (editor: LexicalEditor) =>
  editor.getEditorState().toJSON().root as unknown as SerializedNode;

/** A document's JSON without what a paragraph remembers of the caret's
 *  format, which the editor sets as the caret moves. */
const written = (node: SerializedNode) =>
  JSON.parse(
    JSON.stringify(node, (key, value) =>
      key === "textFormat" || key === "textStyle" ? undefined : value
    )
  );

describe("settled", () => {
  it("reads a document as rejecting every suggestion would", () => {
    const editor = makeEditor("The cat sat", "On the mat", "Then left");
    update(editor, () => {
      $text(0).select(4, 7);
      $suggestText("dog", 1);
    });
    update(editor, () => {
      $text(1).select(2, 2);
      $suggestBreak(1);
    });
    update(editor, () => {
      $text(3).select(0, 0);
      $suggestDeletion(2, true, "character");
    });
    update(editor, () => {
      $text(0).select(0, 3);
      $suggestFormat(2, "bold");
    });
    update(editor, () => {
      const selection = $text(2).select(0, 3);
      $suggestFormatting(2, () => $patchStyleText(selection, { color: "blue" }));
    });
    const suggested = root(editor);
    update(editor, () => $settle(false));
    expect(written(settled(suggested))).toEqual(written(root(editor)));
  });

  it("leaves out the comments on words, which come off as they went on", () => {
    const editor = makeEditor("The cat sat", "On the mat");
    const plain = written(root(editor));
    update(editor, () => {
      $text(0).select(4, 4).focus.set($text(1).getKey(), 2, "text");
      expect($commentOnSelection("c1")).toBe(true);
    });
    expect(editor.getEditorState().read($listCommentedWords)).toMatchObject([
      { id: "c1", words: "cat sat On" },
    ]);
    expect(written(settled(root(editor)))).toEqual(plain);
    update(editor, () => $removeComment("c1"));
    expect(editor.getEditorState().read($listCommentedWords)).toEqual([]);
    expect(written(root(editor))).toEqual(plain);
  });

  it("hands back a document without suggestions as it is", () => {
    const plain = root(makeEditor("Nothing suggested"));
    expect(settled(plain)).toBe(plain);
  });
});
