/**
 * A body switched to its Markdown source and back, with the app's own nodes:
 * what nobody changed in the source comes back as it was.
 */

import { $isCodeNode } from "@lexical/code";
import { buildEditorFromExtensions } from "@lexical/extension";
import { INSERT_UNORDERED_LIST_COMMAND } from "@lexical/list";
import {
  $getRoot,
  FORMAT_TEXT_COMMAND,
  INSERT_PARAGRAPH_COMMAND,
  type LexicalEditor,
  type SerializedEditorState,
} from "lexical";
import { describe, expect, it } from "vitest";

import { InitiativeExtension } from "@/components/editor/initiative-extension";
import { documentExtension } from "@/ui/editor/document-extension";
import { markdownTransformers } from "@/ui/editor/extensions/markdown-shortcuts-extension";
import { toggleMarkdownSource } from "@/ui/editor/plugins/actions/markdown-toggle-plugin";
import { $selectSource } from "@/ui/markdown/source";

const transformers = markdownTransformers([]);

const text = (words: string, style = "") => ({
  type: "text",
  version: 1,
  detail: 0,
  format: 0,
  mode: "normal",
  style,
  text: words,
});
const element = (type: string, children: object[], extra: object = {}) => ({
  type,
  version: 1,
  direction: null,
  format: "",
  indent: 0,
  children,
  ...extra,
});
const paragraph = (...children: object[]) =>
  element("paragraph", children, { textFormat: 0, textStyle: "" });

const HEADING = element("heading", [text("Session notes")], { tag: "h1" });
const COLORED = paragraph(text("The vampire", "color: red;"), text(" is not amused."));
const SHAPE = paragraph({
  type: "shape",
  version: 1,
  shape: "star5",
  width: 96,
  height: 96,
  fill: "red",
});
const WIDGET = {
  type: "widget",
  version: 1,
  widget: {
    id: "tally",
    type: "stat",
    title: "Open tasks",
    binding: { source: "query", sql: "SELECT count(*) AS n FROM tasks" },
  },
  text: "Open tasks",
  rows: 6,
};
const TABLE = element(
  "table",
  [
    element("tablerow", [
      element("tablecell", [paragraph(text("Bats"))], {
        headerState: 0,
        colSpan: 1,
        rowSpan: 1,
        backgroundColor: "#ffeeaa",
      }),
    ]),
  ],
  { colWidths: [140] }
);
const LAST = paragraph(text("Bring snacks."));
const BODY = [HEADING, COLORED, SHAPE, WIDGET, paragraph(), TABLE, LAST];

function open(children: object[]): LexicalEditor {
  const editor = buildEditorFromExtensions(
    documentExtension({
      collaborative: false,
      editable: true,
      onError: (error) => {
        throw error;
      },
      extension: InitiativeExtension,
    })
  );
  editor.setEditorState(
    editor.parseEditorState({ root: element("root", children) } as unknown as SerializedEditorState)
  );
  return editor;
}

const toggle = (editor: LexicalEditor) => {
  toggleMarkdownSource(editor, transformers);
  editor.read(() => undefined);
};

/** The source as `change` leaves it. */
const rewrite = (editor: LexicalEditor, change: (source: string) => string) =>
  editor.update(
    () => {
      const source = $getRoot().getFirstChild();
      if (!$isCodeNode(source)) throw new Error("no source");
      const [words] = source.getAllTextNodes();
      const next = change(source.getTextContent());
      for (const child of source.getChildren()) if (!child.is(words)) child.remove();
      words.setTextContent(next);
    },
    { discrete: true }
  );

const bodyOf = (editor: LexicalEditor) => editor.getEditorState().toJSON().root.children;

describe("a body's Markdown source", () => {
  it("goes back as it was when nothing was changed, after a reload too", () => {
    const editor = open(BODY);
    const before = bodyOf(editor);
    toggle(editor);
    const source = bodyOf(editor);
    expect(source).toHaveLength(1);

    const reloaded = open(source);
    toggle(reloaded);
    expect(bodyOf(reloaded)).toEqual(before);
  });

  it("changes the blocks whose Markdown was changed alone", () => {
    const editor = open(BODY);
    const before = bodyOf(editor);
    toggle(editor);
    rewrite(editor, (source) =>
      source.replace("Session notes", "Session 12").concat("\n\nAnd dice.")
    );
    toggle(editor);

    const after = bodyOf(editor);
    expect(after.slice(1, before.length)).toEqual(before.slice(1));
    expect(after[0]).toMatchObject({ type: "heading", children: [{ text: "Session 12" }] });
    expect(after.at(-1)).toMatchObject({ children: [{ text: "And dice." }] });
    expect(after).toHaveLength(before.length + 1);
  });

  it("keeps a block the source shows nothing of beside one that was changed", () => {
    const editor = open([COLORED, SHAPE, LAST]);
    const [, shape] = bodyOf(editor);
    toggle(editor);
    rewrite(editor, () => "Something else entirely.");
    toggle(editor);

    const after = bodyOf(editor);
    expect(after).toHaveLength(2);
    expect(after[0]).toMatchObject({ children: [{ text: "Something else entirely." }] });
    expect(after[1]).toEqual(shape);
  });

  it("reads Markdown pasted into an empty body, with nothing left over", () => {
    const editor = open([paragraph()]);
    toggle(editor);
    editor.update(
      () => {
        const source = $getRoot().getFirstChild();
        if ($isCodeNode(source)) source.select().insertText("# Roll call");
      },
      { discrete: true }
    );
    toggle(editor);
    expect(bodyOf(editor)).toMatchObject([{ type: "heading", children: [{ text: "Roll call" }] }]);
  });

  it("is not a page that only starts with a Markdown code block", () => {
    const code = element("code", [text("# An example")], { language: "markdown" });
    const editor = open([code, LAST]);
    const before = bodyOf(editor);
    toggle(editor);
    expect(bodyOf(editor)).toHaveLength(1);
    toggle(editor);
    expect(bodyOf(editor)).toEqual(before);
  });
});

describe("writing in a body's Markdown source", () => {
  const sourceOf = (editor: LexicalEditor) => editor.read(() => $getRoot().getTextContent());
  const select = (editor: LexicalEditor, start: number, end = start) =>
    editor.update(
      () => {
        const source = $getRoot().getFirstChild();
        if ($isCodeNode(source)) $selectSource(source, start, end);
      },
      { discrete: true }
    );

  it("has the formatting keys write marks, and Enter go on with a list", () => {
    const editor = open([paragraph(text("one"))]);
    toggle(editor);
    select(editor, 0, 3);
    editor.update(() => void editor.dispatchCommand(FORMAT_TEXT_COMMAND, "bold"), {
      discrete: true,
    });
    expect(sourceOf(editor)).toBe("**one**");

    editor.update(() => void editor.dispatchCommand(INSERT_UNORDERED_LIST_COMMAND, undefined), {
      discrete: true,
    });
    select(editor, sourceOf(editor).length);
    editor.update(() => void editor.dispatchCommand(INSERT_PARAGRAPH_COMMAND, undefined), {
      discrete: true,
    });
    expect(sourceOf(editor)).toBe("- **one**\n- ");

    toggle(editor);
    expect(bodyOf(editor)).toMatchObject([{ type: "list" }]);
  });

  it("leaves a code block of a page alone", () => {
    const code = element("code", [text("one")], { language: "js" });
    const editor = open([code, LAST]);
    select(editor, 0, 3);
    editor.update(() => void editor.dispatchCommand(FORMAT_TEXT_COMMAND, "bold"), {
      discrete: true,
    });
    expect(editor.read(() => $getRoot().getFirstChild()?.getTextContent())).toBe("one");
  });
});
