import { buildEditorFromExtensions } from "@lexical/extension";
import { $createHeadingNode } from "@lexical/rich-text";
import {
  $createParagraphNode,
  $createTextNode,
  $getRoot,
  defineExtension,
  INSERT_PARAGRAPH_COMMAND,
  type LexicalEditor,
  ParagraphNode,
} from "lexical";
import { describe, expect, it } from "vitest";

import {
  $getSpacing,
  $setSpacing,
  ParagraphSpacingExtension,
} from "@/ui/editor/extensions/paragraph-spacing-extension";
import { $suggestBreak } from "@/ui/editor/suggestions/suggestion";

function makeEditor(): LexicalEditor {
  return buildEditorFromExtensions(
    defineExtension({
      name: "@test/paragraph-spacing",
      dependencies: [ParagraphSpacingExtension],
      onError: (error) => {
        throw error;
      },
    })
  );
}

const update = (editor: LexicalEditor, fn: () => void) => editor.update(fn, { discrete: true });

const spacingOfEach = (editor: LexicalEditor) =>
  editor.getEditorState().read(() => $getRoot().getChildren().map($getSpacing));

describe("paragraph spacing", () => {
  it("saves in the document and reads back, dropping what is out of bounds", () => {
    const editor = makeEditor();
    update(editor, () => {
      const paragraph = $createParagraphNode().append($createTextNode("Spaced"));
      $getRoot().clear().append(paragraph);
      $setSpacing(paragraph, { lineSpacing: 1.5, spaceBefore: 16, spaceAfter: 0 });
    });
    const json = editor.getEditorState().toJSON();
    const [saved] = json.root.children as unknown as Array<{ $?: Record<string, unknown> }>;
    expect(saved.$).toEqual({ lineSpacing: 1.5, spaceBefore: 16, spaceAfter: 0 });

    saved.$ = { lineSpacing: 99, spaceBefore: "12", spaceAfter: 8 };
    editor.setEditorState(editor.parseEditorState(json));
    expect(spacingOfEach(editor)).toEqual([{ spaceAfter: 8 }]);

    update(editor, () => $setSpacing($getRoot().getFirstChildOrThrow(), { spaceAfter: undefined }));
    expect(spacingOfEach(editor)).toEqual([{}]);
  });

  it("carries a paragraph's spacing to the one Enter starts, not a heading's to Normal text", () => {
    const editor = makeEditor();
    const spacing = { lineSpacing: 2, spaceAfter: 24 };
    update(editor, () => {
      const heading = $createHeadingNode("h2").append($createTextNode("Heading"));
      const paragraph = $createParagraphNode().append($createTextNode("Body"));
      $getRoot().clear().append(heading, paragraph);
      $setSpacing(heading, spacing);
      $setSpacing(paragraph, spacing);
      paragraph.selectEnd();
    });
    update(editor, () => editor.dispatchCommand(INSERT_PARAGRAPH_COMMAND, undefined));
    update(editor, () => $getRoot().getFirstChildOrThrow().selectEnd());
    update(editor, () => editor.dispatchCommand(INSERT_PARAGRAPH_COMMAND, undefined));
    // A suggested break, which suggesting takes Enter as, carries it too.
    update(editor, () => {
      $getRoot().getLastChildOrThrow().selectEnd();
      $suggestBreak(1);
    });

    expect(spacingOfEach(editor)).toEqual([spacing, {}, spacing, spacing, spacing]);
  });

  it("pastes the spacing Word and Docs set, and copies its own out as they read it", () => {
    const editor = makeEditor();
    const { import: conversions, export: exports } = ParagraphSpacingExtension.html ?? {};
    const element = (tag: string, css: string) => {
      const dom = document.createElement(tag);
      dom.style.cssText = css;
      return dom;
    };
    const pasted = (dom: HTMLElement) => {
      let spacing = {};
      update(editor, () => {
        const node = conversions?.[dom.localName]?.(dom)?.conversion(dom)?.node;
        if (!node || Array.isArray(node)) throw new Error("nothing pasted");
        spacing = $getSpacing(node);
      });
      return spacing;
    };

    // Word: a percent of its single line, and points.
    expect(pasted(element("p", "line-height:115%;margin-top:0pt;margin-bottom:8pt"))).toEqual({
      lineSpacing: 1.15,
      spaceBefore: 0,
      spaceAfter: 12,
    });
    // Docs: a multiple of the text's size.
    expect(pasted(element("p", "line-height:1.38"))).toEqual({ lineSpacing: 1.15 });
    expect(pasted(element("h2", "margin-bottom:12pt"))).toEqual({ spaceAfter: 17 });
    // More than a paragraph may hold, or nothing at all, sets nothing.
    expect(pasted(element("p", "line-height:9"))).toEqual({});
    expect(pasted(element("li", ""))).toEqual({});

    const spacing = { lineSpacing: 1.5, spaceBefore: 16, spaceAfter: 0 };
    let copied: HTMLElement | undefined;
    update(editor, () => {
      const paragraph = $createParagraphNode().append($createTextNode("Spaced"));
      $getRoot().clear().append(paragraph);
      $setSpacing(paragraph, spacing);
      copied = exports?.get(ParagraphNode)?.(editor, paragraph).element as HTMLElement;
    });
    if (!copied) throw new Error("nothing copied");
    expect(copied.style.cssText).toContain("line-height: 1.8");
    expect(copied.style.marginTop).toBe("11pt");
    expect(pasted(copied)).toEqual(spacing);
  });
});
