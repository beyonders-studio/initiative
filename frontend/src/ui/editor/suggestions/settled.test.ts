import { buildEditorFromExtensions } from "@lexical/extension";
import { $insertList, $removeList, ListExtension, type ListNode } from "@lexical/list";
import { $createHeadingNode, RichTextExtension } from "@lexical/rich-text";
import { $patchStyleText, $setBlocksType } from "@lexical/selection";
import {
  $createParagraphNode,
  $createTextNode,
  $getRoot,
  $getSelection,
  defineExtension,
  type ElementNode,
  type LexicalEditor,
  type TextNode,
} from "lexical";
import { describe, expect, it } from "vitest";

import {
  $selectedTextBlocks,
  $setSpacing,
} from "@/ui/editor/extensions/paragraph-spacing-extension";
import { $setBullet } from "@/ui/editor/nodes/list-markers";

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
      dependencies: [RichTextExtension, ListExtension],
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

/** Suggests `edit` over the words from one of `One` to `Four` to another. */
const restyle = (from: string, to: string, edit: () => void) => (editor: LexicalEditor) =>
  update(editor, () => {
    const words = $getRoot().getAllTextNodes();
    const at = (text: string) => words.find((node) => node.getTextContent() === text) as TextNode;
    at(from).select(0, 0).focus.set(at(to).getKey(), at(to).getTextContentSize(), "text");
    $suggestFormatting(1, edit);
  });

const toHeading = () => $setBlocksType($getSelection(), () => $createHeadingNode("h2"));

/** Changes to `One`, a list of `Two` and `Three`, and `Four`. */
const RESTYLED: Record<string, (editor: LexicalEditor) => void> = {
  "a heading": restyle("One", "One", toHeading),
  "an alignment, a paragraph and an item": restyle("One", "Two", () => {
    for (const block of $selectedTextBlocks()) block.setFormat("center");
  }),
  "a spacing": restyle("One", "Four", () => {
    for (const block of $selectedTextBlocks()) $setSpacing(block, { lineSpacing: 2 });
  }),
  "a paragraph into the list after it": restyle("One", "One", () => $insertList("bullet")),
  "a paragraph into the list before it": restyle("Four", "Four", () => $insertList("bullet")),
  "all of it one list": restyle("One", "Four", () => $insertList("bullet")),
  "another kind of list": restyle("Two", "Two", () => $insertList("number")),
  "no list": restyle("Two", "Three", $removeList),
  "an item a heading, splitting it off": restyle("Two", "Two", toHeading),
  "an item nested": restyle("Three", "Three", () => {
    ($selectedTextBlocks()[0] as ElementNode).setIndent(1);
  }),
  "a list's bullet": restyle("Two", "Two", () => {
    $setBullet($selectedTextBlocks()[0].getParentOrThrow() as ListNode, "➢");
  }),
  "one change after another": (editor) => {
    restyle("One", "Two", () => $insertList("number"))(editor);
    restyle("Two", "Three", toHeading)(editor);
    restyle("One", "One", () => $selectedTextBlocks()[0].setFormat("right"))(editor);
  },
};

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

  it.each(Object.entries(RESTYLED))("puts paragraphs back as they were: %s", (_, change) => {
    const editor = makeEditor("One", "Two", "Three", "Four");
    update(editor, () => {
      $text(1).select(0, 0).focus.set($text(2).getKey(), 1, "text");
      $insertList("bullet");
    });
    const before = written(root(editor));
    change(editor);
    const suggested = root(editor);
    expect(written(suggested)).not.toEqual(before);
    update(editor, () => $settle(false));
    expect(written(root(editor))).toEqual(before);
    expect(written(settled(suggested))).toEqual(before);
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
