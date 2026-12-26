import { buildEditorFromExtensions } from "@lexical/extension";
import { $isListNode, ListExtension } from "@lexical/list";
import { RichTextExtension } from "@lexical/rich-text";
import { $getRoot, defineExtension } from "lexical";
import { describe, expect, it } from "vitest";

import { markdownTransformers } from "@/ui/editor/extensions/markdown-shortcuts-extension";
import { $importMarkdown } from "@/ui/editor/transformers/markdown-list-transformer";

/** Each block `markdown` reads as: a list's start and size, or its text. */
function read(markdown: string) {
  const editor = buildEditorFromExtensions(
    defineExtension({
      name: "@test/lists",
      dependencies: [RichTextExtension, ListExtension],
      onError: (error) => {
        throw error;
      },
    })
  );
  editor.update(() => $importMarkdown(markdown, markdownTransformers([])), { discrete: true });
  return editor.read(() =>
    $getRoot()
      .getChildren()
      .map((node) =>
        $isListNode(node) ? [node.getStart(), node.getChildrenSize()] : node.getTextContent()
      )
  );
}

describe("numbered lists in Markdown", () => {
  it("keeps lists numbered differently apart, each from its own number", () => {
    expect(read("3. x\n\n7) y\n8) z\n\n2. w")).toEqual([[3, 1], "", [7, 2], "", [2, 1]]);
    expect(read("3. x\n7) y")).toEqual([[3, 1], "", [7, 1]]);
  });

  it("reads one list written one way, with blank lines or a sublist in it", () => {
    expect(read("3) x\n\n9) y")).toEqual([[3, 2]]);
    expect(read("3. x\n   - inner\n4. y")).toEqual([[3, 3]]);
  });
});
