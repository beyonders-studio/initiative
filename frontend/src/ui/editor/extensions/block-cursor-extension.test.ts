import {
  $createHorizontalRuleNode,
  buildEditorFromExtensions,
  HorizontalRuleExtension,
} from "@lexical/extension";
import { RichTextExtension } from "@lexical/rich-text";
import {
  $createParagraphNode,
  $createTextNode,
  $getRoot,
  $getSelection,
  $isRangeSelection,
  defineExtension,
} from "lexical";
import { afterEach, describe, expect, it } from "vitest";

import { BlockCursorExtension } from "@/ui/editor/extensions/block-cursor-extension";

/** A page of a paragraph, two blocks that hold no caret, and a paragraph,
 *  each drawn 20px tall with 16px between them. */
function makePage() {
  const editor = buildEditorFromExtensions(
    defineExtension({
      name: "@test/block-cursor",
      dependencies: [RichTextExtension, HorizontalRuleExtension, BlockCursorExtension],
      $initialEditorState: () => {
        $getRoot().append(
          $createParagraphNode().append($createTextNode("Above")),
          $createHorizontalRuleNode(),
          $createHorizontalRuleNode(),
          $createParagraphNode().append($createTextNode("Below"))
        );
      },
      onError: (error) => {
        throw error;
      },
    })
  );
  const root = document.createElement("div");
  document.body.append(root);
  editor.setRootElement(root);
  editor.getEditorState().read(() => {
    $getRoot()
      .getChildren()
      .forEach((block, index) => {
        const top = index * 36;
        const dom = editor.getElementByKey(block.getKey());
        if (dom) dom.getBoundingClientRect = () => ({ top, bottom: top + 20 }) as DOMRect;
      });
  });
  const click = (clientY: number) =>
    root.dispatchEvent(new MouseEvent("click", { bubbles: true, clientY }));
  const blocks = () =>
    editor.getEditorState().read(() =>
      $getRoot()
        .getChildren()
        .map((block) => `${block.getType()}:${block.getTextContent()}`)
    );
  return { editor, root, click, blocks };
}

afterEach(() => {
  document.body.innerHTML = "";
});

describe("BlockCursorExtension", () => {
  it("puts the caret in the space between two blocks, where typing opens a paragraph", () => {
    const { editor, click, blocks } = makePage();
    click(64);
    // read() first commits what the click did.
    editor.read(() => {
      const selection = $getSelection();
      expect($isRangeSelection(selection) && selection.anchor.getNode().getKey()).toBe("root");
      expect($isRangeSelection(selection) && selection.anchor.offset).toBe(2);
    });
    editor.update(() => $getSelection()?.insertText("x"), { discrete: true });
    expect(blocks()).toEqual([
      "paragraph:Above",
      "horizontalrule:\n",
      "paragraph:x",
      "horizontalrule:\n",
      "paragraph:Below",
    ]);
  });

  it("leaves a click beside text, or between text and a block, to the browser", () => {
    const { editor, click } = makePage();
    click(10);
    click(28);
    editor.read(() => {
      const selection = $getSelection();
      expect($isRangeSelection(selection) && selection.anchor.getNode().getKey()).not.toBe("root");
    });
  });
});
