import { buildEditorFromExtensions } from "@lexical/extension";
import { $getRoot, $getSelection, type SerializedEditorState } from "lexical";
import { describe, expect, it } from "vitest";

import { documentExtension } from "@/ui/editor/document-extension";
import {
  $isFootnoteNode,
  $noteOf,
  $takesFootnote,
  INSERT_FOOTNOTE_COMMAND,
} from "@/ui/editor/extensions/footnote-extension";
import { markdownTransformers } from "@/ui/editor/extensions/markdown-shortcuts-extension";
import { toggleMarkdownSource } from "@/ui/editor/plugins/actions/markdown-toggle-plugin";
import { $importMarkdown } from "@/ui/editor/transformers/markdown-list-transformer";

const transformers = markdownTransformers([]);

const editorOf = (markdown: string) => {
  const editor = buildEditorFromExtensions(
    documentExtension({
      collaborative: false,
      editable: true,
      onError: (error) => {
        throw error;
      },
    })
  );
  editor.update(() => $importMarkdown(markdown, transformers), { discrete: true });
  return editor;
};

const SOURCE = `# Plan[^1]

One[^2] and two[^3].

| Name |
| --- |
| Tea[^4] |

[^1]: A **bold** one.

[^2]: First.

    Second.

[^3]: Third.

[^4]: Last.`;

describe("footnotes", () => {
  it("go to Markdown and back, words and all", () => {
    const editor = editorOf(SOURCE);
    const state = () => editor.read(() => JSON.stringify(editor.getEditorState()));
    const was = state();
    toggleMarkdownSource(editor, transformers);
    const text = editor.read(() => $getRoot().getTextContent());
    expect(text).toBe(SOURCE);
    toggleMarkdownSource(editor, transformers);
    expect(state()).toBe(was);
  });

  it("are read where they are referred to, and left as words elsewhere", () => {
    const source = "a[^x] `[^x]`\n\n```\n[^x]: code\n```\n\n[^x]: Words\ngo on\n\n[^y]: Alone";
    const editor = editorOf(source);
    editor.read(() => {
      const [first] = $getRoot().getAllTextNodes();
      const footnote = first.getNextSibling();
      expect($isFootnoteNode(footnote) && $noteOf(footnote)?.getTextContent()).toBe("Words\ngo on");
      const text = $getRoot().getTextContent();
      expect(text).toContain("[^x]: code");
      expect(text).toContain("[^y]: Alone");
    });
  });

  it("lose no words to code, an unknown reference or the block after them", () => {
    const source =
      "Draft[^missing] and source[^ok], `[^code]`\n\n[^code]: Kept\n\n[^ok]: Words\n# Next\n\n[^ok]: Twice, see[^ok]";
    const editor = editorOf(source);
    editor.read(() => {
      const footnote = $getRoot().getAllTextNodes()[0].getNextSibling();
      expect($isFootnoteNode(footnote) && $noteOf(footnote)?.getTextContent()).toBe("Words");
      const text = $getRoot().getTextContent();
      for (const kept of ["Draft[^missing] and source", "[^code]: Kept", "Next", "[^ok]: Twice"]) {
        expect(text).toContain(kept);
      }
      expect(
        $getRoot()
          .getChildren()
          .some((block) => block.getType() === "heading")
      ).toBe(true);
    });
  });

  it("go in at the caret, and not in one another", () => {
    const editor = editorOf("Some words");
    const insert = () => {
      let took = false;
      editor.update(
        () => {
          took = $takesFootnote();
          editor.dispatchCommand(INSERT_FOOTNOTE_COMMAND, undefined);
        },
        { discrete: true }
      );
      return took;
    };
    editor.update(() => $getRoot().selectEnd(), { discrete: true });
    expect(insert()).toBe(true);
    editor.update(() => $getSelection()?.insertText("Its words"), { discrete: true });
    expect(insert()).toBe(false);
    const state = editor.getEditorState().toJSON() as SerializedEditorState;
    expect(JSON.stringify(state).match(/"type":"footnote"/g)).toHaveLength(1);
    expect(JSON.stringify(state)).toContain('"text":"Its words"');
  });
});
