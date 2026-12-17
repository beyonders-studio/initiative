import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { TFunction } from "i18next";
import {
  $createNodeSelection,
  $getRoot,
  $isElementNode,
  $isTextNode,
  $setSelection,
  type LexicalEditor,
  type SerializedEditorState,
} from "lexical";
import { useEffect } from "react";
import { describe, expect, it } from "vitest";

import { renderPage } from "@/__tests__/helpers/render";
import { Editor } from "@/ui/editor/editor";
import { $wrapActions } from "@/ui/editor/plugins/toolbar/toolbar-actions";

const textOf = (text: string, format = 0) => ({
  type: "text",
  version: 1,
  detail: 0,
  format,
  mode: "normal",
  style: "",
  text,
});

/** A document of one block. */
const documentOf = (block: object) =>
  ({
    root: { type: "root", version: 1, direction: null, format: "", indent: 0, children: [block] },
  }) as unknown as SerializedEditorState;

/** One paragraph holding "Hi" in bold. */
const BOLD = documentOf({
  type: "paragraph",
  version: 1,
  direction: null,
  format: "",
  indent: 0,
  textFormat: 1,
  textStyle: "",
  children: [textOf("Hi", 1)],
});

const HEADING = documentOf({
  type: "heading",
  tag: "h1",
  version: 1,
  direction: null,
  format: "",
  indent: 0,
  children: [textOf("Minutes")],
});

/** A table whose header row reads Name and Size, over rows b and a. */
const TABLE = documentOf({
  type: "table",
  children: [
    ["Name", "Size"],
    ["b", "2"],
    ["a", "1"],
  ].map((words, row) => ({
    type: "tablerow",
    children: words.map((word) => ({
      type: "tablecell",
      headerState: row === 0 ? 1 : 0,
      children: [{ type: "paragraph", children: [textOf(word)] }],
    })),
  })),
});

/** Two shapes in a paragraph, in line, named One and Two. */
const SHAPES = documentOf({
  type: "paragraph",
  version: 1,
  direction: null,
  format: "",
  indent: 0,
  textFormat: 0,
  textStyle: "",
  children: ["One", "Two"].map((altText) => ({
    type: "shape",
    version: 1,
    shape: "star5",
    width: 96,
    height: 96,
    fill: "red",
    $: { altText },
  })),
});

/** Puts the caret inside the first word; jsdom has no selection of its own. */
function CaretInFirstWord() {
  const [editor] = useLexicalComposerContext();
  useEffect(() => {
    editor.update(() => {
      const first = $getRoot().getFirstDescendant();
      if ($isTextNode(first)) first.select(1, 1);
    });
  }, [editor]);
  return null;
}

describe("the document's menus", () => {
  it("ticks the text formats the selection has", async () => {
    const user = userEvent.setup();
    renderPage(() => <Editor editorSerializedState={BOLD} plugins={() => <CaretInFirstWord />} />);
    await waitFor(() =>
      expect(document.querySelector("[contenteditable]")?.textContent).toContain("Hi")
    );

    await user.click(screen.getByRole("menuitem", { name: "Format" }));
    await user.keyboard("{ArrowDown}{ArrowRight}");

    expect(await screen.findByRole("menuitemcheckbox", { name: /Bold/ })).toHaveAttribute(
      "aria-checked",
      "true"
    );
    expect(screen.getByRole("menuitemcheckbox", { name: /Italic/ })).toHaveAttribute(
      "aria-checked",
      "false"
    );
  });

  it("keeps a heading that is chosen again under Paragraph styles", async () => {
    const user = userEvent.setup();
    renderPage(() => (
      <Editor editorSerializedState={HEADING} plugins={() => <CaretInFirstWord />} />
    ));
    await waitFor(() => expect(document.querySelector("[contenteditable] h1")).not.toBeNull());

    await user.click(screen.getByRole("menuitem", { name: "Format" }));
    await user.keyboard("{ArrowDown}{ArrowDown}{ArrowRight}");
    const heading = await screen.findByRole("menuitemradio", { name: /Heading 1/ });
    expect(heading).toHaveAttribute("aria-checked", "true");
    heading.focus();
    await user.keyboard("{Enter}");

    await waitFor(() => expect(screen.queryByRole("menuitemradio")).toBeNull());
    expect(document.querySelector("[contenteditable] h1")?.textContent).toBe("Minutes");
  });

  it("offers the table's commands under Format while the caret is in one", async () => {
    const user = userEvent.setup();
    renderPage(() => <Editor editorSerializedState={TABLE} plugins={() => <CaretInFirstWord />} />);
    await waitFor(() => expect(document.querySelector("[contenteditable] table")).not.toBeNull());

    await user.click(screen.getByRole("menuitem", { name: "Format" }));
    await user.click(await screen.findByRole("menuitem", { name: "Table" }));

    // In the header row's first cell: nothing above it or to its left.
    expect(await screen.findByRole("menuitemcheckbox", { name: /Header row/ })).toHaveAttribute(
      "aria-checked",
      "true"
    );
    expect(screen.getByRole("menuitem", { name: /Move row down/ })).toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: /Move row up/ })).toBeNull();
    expect(screen.queryByRole("menuitem", { name: /Move column left/ })).toBeNull();

    screen.getByRole("menuitem", { name: /Sort table A → Z/ }).focus();
    await user.keyboard("{Enter}");
    await waitFor(() =>
      expect(
        [...document.querySelectorAll("[contenteditable] tr")].map((row) => row.textContent)
      ).toEqual(["NameSize", "a1", "b2"])
    );
  });
});

describe("Layout › Columns", () => {
  it("changes the columns the caret is in, keeping what those taken away held", async () => {
    const user = userEvent.setup();
    const columns = documentOf({
      type: "layout-container",
      version: 1,
      templateColumns: "1fr 1fr 1fr",
      children: ["Left", "Middle", "Right"].map((words) => ({
        type: "layout-item",
        version: 1,
        children: [{ type: "paragraph", version: 1, children: [textOf(words)] }],
      })),
    });
    renderPage(() => (
      <Editor editorSerializedState={columns} plugins={() => <CaretInFirstWord />} />
    ));
    const body = () => document.querySelector("[contenteditable]");
    await waitFor(() => expect(body()?.textContent).toBe("LeftMiddleRight"));

    await user.click(screen.getByRole("menuitem", { name: "Layout" }));
    await user.keyboard("{ArrowDown}{ArrowRight}");
    expect(
      await screen.findByRole("menuitemradio", { name: "3 columns (equal width)" })
    ).toHaveAttribute("aria-checked", "true");
    screen.getByRole("menuitemradio", { name: "2 columns (equal width)" }).focus();
    await user.keyboard("{Enter}");

    await waitFor(() =>
      expect(
        [...document.querySelectorAll("[contenteditable] p")].map((words) =>
          [words.textContent, words.parentElement?.parentElement?.children.length].join(" of ")
        )
      ).toEqual(["Left of 2", "Middle of 2", "Right of 2"])
    );
  });
});

describe("Layout › Text wrapping", () => {
  it("changes the picture or the shape selected as it is chosen", async () => {
    let editor: LexicalEditor | null = null;
    function Keep() {
      [editor] = useLexicalComposerContext();
      return null;
    }
    renderPage(() => <Editor editorSerializedState={SHAPES} plugins={() => <Keep />} />);
    await waitFor(() => expect(screen.getAllByRole("img")).toHaveLength(2));
    const lexical = editor as unknown as LexicalEditor;
    const shapes = () => {
      const first = $getRoot().getFirstChild();
      return $isElementNode(first) ? first.getChildren() : [];
    };
    const select = (index: number) =>
      lexical.update(() => {
        const selection = $createNodeSelection();
        selection.add(shapes()[index].getKey());
        $setSelection(selection);
      });
    const t = ((key: string) => key) as unknown as TFunction<"editor">;

    // The menu keeps what it read for the first, which shows the same as the
    // second.
    select(0);
    const kept = lexical.read(() => $wrapActions(lexical, t));
    select(1);
    kept?.find((action) => action.id === "left")?.run();

    await waitFor(() =>
      expect(
        lexical.read(() =>
          shapes().map((node) => (node.exportJSON() as { $?: { wrap?: unknown } }).$?.wrap)
        )
      ).toEqual([undefined, { mode: "left" }])
    );
  });
});

describe("find and replace", () => {
  it("finds across formatting and replaces every match at once", async () => {
    const user = userEvent.setup();
    const cats = documentOf({
      type: "paragraph",
      version: 1,
      direction: null,
      format: "",
      indent: 0,
      textFormat: 0,
      textStyle: "",
      // The last "cat" is half bold: one word in two text nodes.
      children: [textOf("cat Cat "), textOf("ca", 1), textOf("t")],
    });
    renderPage(() => <Editor editorSerializedState={cats} />);
    const text = () => document.querySelector("[contenteditable]")?.textContent;
    await waitFor(() => expect(text()).toBe("cat Cat cat"));

    await user.click(screen.getByRole("menuitem", { name: "Edit" }));
    await user.click(await screen.findByRole("menuitem", { name: /Find and replace/ }));
    await user.type(screen.getByRole("textbox", { name: "Find" }), "cat");
    expect(await screen.findByText("1 of 3")).toBeInTheDocument();

    await user.type(screen.getByRole("textbox", { name: "Replace with" }), "dog");
    await user.click(screen.getByRole("button", { name: "Replace all" }));
    await waitFor(() => expect(text()).toBe("dog dog dog"));
    expect(screen.getByText("No matches")).toBeInTheDocument();
  });
});
