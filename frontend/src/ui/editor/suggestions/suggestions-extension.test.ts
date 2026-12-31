import { buildEditorFromExtensions, getExtensionDependencyFromEditor } from "@lexical/extension";
import { INSERT_ORDERED_LIST_COMMAND, ListExtension } from "@lexical/list";
import { RichTextExtension } from "@lexical/rich-text";
import {
  $createLineBreakNode,
  $createParagraphNode,
  $createTextNode,
  $getRoot,
  $getSelection,
  $setState,
  type BaseSelection,
  COLLABORATION_TAG,
  CONTROLLED_TEXT_INSERTION_COMMAND,
  defineExtension,
  type ElementNode,
  FORMAT_ELEMENT_COMMAND,
  FORMAT_TEXT_COMMAND,
  INDENT_CONTENT_COMMAND,
  KEY_BACKSPACE_COMMAND,
  type LexicalCommand,
  type LexicalEditor,
  SELECTION_INSERT_CLIPBOARD_NODES_COMMAND,
  type TextNode,
} from "lexical";
import { describe, expect, it } from "vitest";

import { $listSuggestions, $settle, $suggestionOf, suggestionState } from "./suggestion";
import { SuggestionsExtension } from "./suggestions-extension";

function makeEditor(text: string): LexicalEditor {
  const editor = buildEditorFromExtensions(
    defineExtension({
      name: "@test/suggesting",
      dependencies: [RichTextExtension, ListExtension, SuggestionsExtension],
      onError: (error) => {
        throw error;
      },
    })
  );
  editor.update(
    () =>
      $getRoot()
        .clear()
        .append($createParagraphNode().append($createTextNode(text))),
    {
      discrete: true,
    }
  );
  return editor;
}

/** Runs a command and lands its update before the next line reads. */
const dispatch = <P>(editor: LexicalEditor, command: LexicalCommand<P>, payload: P) =>
  editor.update(() => editor.dispatchCommand(command, payload), { discrete: true });

const signals = (editor: LexicalEditor) =>
  getExtensionDependencyFromEditor(editor, SuggestionsExtension).output;

/** Places the caret, or a selection, in the first paragraph's words. */
const select = (editor: LexicalEditor, from: number, to = from) =>
  editor.update(() => ($getRoot().getFirstDescendant() as TextNode).select(from, to), {
    discrete: true,
  });

/** Each run of the first paragraph: its words and what is suggested of them. */
const runs = (editor: LexicalEditor) =>
  editor
    .getEditorState()
    .read(() =>
      ($getRoot().getFirstChildOrThrow() as ElementNode)
        .getChildren()
        .map((node) => [node.getTextContent(), $suggestionOf(node)?.kind ?? null])
    );

describe("the suggestions extension", () => {
  it("leaves typing alone while editing", () => {
    const editor = makeEditor("The cat");
    select(editor, 7);
    dispatch(editor, CONTROLLED_TEXT_INSERTION_COMMAND, "s");
    expect(runs(editor)).toEqual([["The cats", null]]);
  });

  it("makes typing and Backspace suggestions while suggesting", () => {
    const editor = makeEditor("The cat");
    signals(editor).by.value = 7;
    signals(editor).mode.value = "suggesting";
    select(editor, 3);
    dispatch(editor, CONTROLLED_TEXT_INSERTION_COMMAND, " big");
    expect(runs(editor)).toEqual([
      ["The", null],
      [" big", "insert"],
      [" cat", null],
    ]);

    select(editor, 3);
    dispatch(editor, KEY_BACKSPACE_COMMAND, new KeyboardEvent("keydown"));
    expect(runs(editor)).toEqual([
      ["Th", null],
      ["e", "delete"],
      [" big", "insert"],
      [" cat", null],
    ]);
  });

  it("turns away what a suggestion cannot carry", () => {
    const editor = makeEditor("The cat");
    signals(editor).by.value = 7;
    signals(editor).mode.value = "suggesting";
    select(editor, 4, 7);
    dispatch(editor, FORMAT_TEXT_COMMAND, "uppercase");
    expect(runs(editor)).toEqual([["The cat", null]]);
    dispatch(editor, FORMAT_TEXT_COMMAND, "italic");
    expect(runs(editor)).toEqual([
      ["The ", null],
      ["cat", "format"],
    ]);
  });

  it.each<[string, (editor: LexicalEditor) => void, string]>([
    ["an alignment", (editor) => dispatch(editor, FORMAT_ELEMENT_COMMAND, "center"), "align"],
    ["an indent", (editor) => dispatch(editor, INDENT_CONTENT_COMMAND, undefined), "indent"],
    ["a list", (editor) => dispatch(editor, INSERT_ORDERED_LIST_COMMAND, undefined), "type"],
  ])("suggests %s where the caret is", (_, suggest, key) => {
    const editor = makeEditor("The cat");
    signals(editor).by.value = 7;
    signals(editor).mode.value = "suggesting";
    select(editor, 4);
    const before = JSON.stringify(editor.getEditorState());
    suggest(editor);
    expect(editor.getEditorState().read($listSuggestions)).toMatchObject([
      { by: 7, looks: [{ key }] },
    ]);
    editor.update(() => $settle(false), { discrete: true });
    expect(JSON.stringify(editor.getEditorState())).toBe(before);
  });

  it("draws a paragraph as it was in Viewing", () => {
    const editor = makeEditor("The cat");
    const root = document.createElement("div");
    editor.setRootElement(root);
    signals(editor).by.value = 7;
    signals(editor).mode.value = "suggesting";
    select(editor, 4);
    dispatch(editor, FORMAT_ELEMENT_COMMAND, "center");
    const paragraph = root.querySelector("p");
    expect(paragraph).toHaveClass("restyled");
    expect(paragraph?.style.textAlign).toBe("center");
    signals(editor).mode.value = "viewing";
    expect(paragraph?.style.textAlign).toBe("");
    signals(editor).shown.value = true;
    expect(paragraph?.style.textAlign).toBe("center");
  });

  it("stops suggesting when the mode changes back", () => {
    const editor = makeEditor("The cat");
    signals(editor).by.value = 7;
    signals(editor).mode.value = "suggesting";
    signals(editor).mode.value = "editing";
    select(editor, 7);
    dispatch(editor, CONTROLLED_TEXT_INSERTION_COMMAND, "s");
    expect(runs(editor)).toEqual([["The cats", null]]);
  });

  it("pastes suggested words as plain words", () => {
    const editor = makeEditor("The cat");
    select(editor, 7);
    editor.update(
      () => {
        const copied = $createTextNode(" sat");
        $setState(copied, suggestionState, {
          id: "copied",
          kind: "insert",
          by: 9,
          at: "2026-12-01T00:00:00Z",
        });
        // As the clipboard pastes: the command first, then the nodes, unless a
        // handler took them.
        const selection = $getSelection() as BaseSelection;
        const nodes = [copied];
        if (
          !editor.dispatchCommand(SELECTION_INSERT_CLIPBOARD_NODES_COMMAND, { nodes, selection })
        ) {
          selection.insertNodes(nodes);
        }
      },
      { discrete: true }
    );
    expect(runs(editor)).toEqual([["The cat sat", null]]);
  });

  it("draws a line break somebody else suggested", () => {
    const editor = makeEditor("The cat");
    editor.setRootElement(document.createElement("div"));
    editor.update(
      () => {
        const lineBreak = $createLineBreakNode();
        $setState(lineBreak, suggestionState, {
          id: "theirs",
          kind: "insert",
          by: 9,
          at: "2026-12-01T00:00:00Z",
        });
        $getRoot().getFirstDescendant()?.insertAfter(lineBreak);
      },
      { discrete: true, tag: COLLABORATION_TAG }
    );
    expect(editor.getRootElement()?.querySelector("br")?.classList).toContain("suggestion-insert");
  });
});
