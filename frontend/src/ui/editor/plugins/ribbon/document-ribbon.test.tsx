import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { TFunction } from "i18next";
import {
  $createNodeSelection,
  $getRoot,
  $getSelection,
  $isElementNode,
  $isNodeSelection,
  $isTextNode,
  $setSelection,
  configExtension,
  defineExtension,
  type LexicalEditor,
  type SerializedEditorState,
} from "lexical";
import { useEffect } from "react";
import { describe, expect, it, vi } from "vitest";

import { layOutVirtualList } from "@/__tests__/helpers/layOutVirtualList";
import { renderPage } from "@/__tests__/helpers/render";
import { Editor } from "@/ui/editor/editor";
import { ImagesExtension } from "@/ui/editor/extensions/images-extension";
import { $wrapActions } from "@/ui/editor/plugins/toolbar/toolbar-actions";
import { host } from "@/ui/host";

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

/** Puts the caret inside the first word, or in the document itself where it
 *  has none; jsdom has no selection of its own. */
function CaretInFirstWord() {
  const [editor] = useLexicalComposerContext();
  useEffect(() => {
    editor.update(() => {
      const first = $getRoot().getFirstDescendant();
      if ($isTextNode(first)) first.select(1, 1);
      else $getRoot().select();
    });
  }, [editor]);
  return null;
}

type User = ReturnType<typeof userEvent.setup>;

const body = () => document.querySelector("[contenteditable]");
const openTab = async (user: User, name: string) =>
  user.click(await screen.findByRole("tab", { name }));
/** Choose an entry of an open menu: a pointer in jsdom has no path to it. */
const choose = async (user: User, entry: HTMLElement) => {
  entry.focus();
  await user.keyboard("{Enter}");
};

describe("the document's tabs", () => {
  it("presses the text formats the selection has", async () => {
    renderPage(() => <Editor editorSerializedState={BOLD} plugins={() => <CaretInFirstWord />} />);
    await waitFor(() => expect(body()?.textContent).toContain("Hi"));

    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Bold" })).toHaveAttribute("aria-pressed", "true")
    );
    expect(screen.getByRole("button", { name: "Italic" })).toHaveAttribute("aria-pressed", "false");
  });

  it("offers a table's own tabs while the caret is in one", async () => {
    const user = userEvent.setup();
    renderPage(() => <Editor editorSerializedState={TABLE} plugins={() => <CaretInFirstWord />} />);
    await openTab(user, "Table design");

    // The table's own, whichever of its cells the caret is in.
    const header = screen.getByRole("button", { name: "Header row" });
    expect(header).toHaveAttribute("aria-pressed", "true");
    await user.click(header);
    await waitFor(() => expect(body()?.querySelector("th")).toBeNull());
    await user.click(header);
    await waitFor(() => expect(body()?.querySelectorAll("th")).toHaveLength(2));

    // A style stripes the rows, and leaves the cells when it goes.
    const striped = () => body()?.querySelector("td")?.style.backgroundColor;
    await user.click(screen.getByRole("button", { name: "Table styles" }));
    await user.click(await screen.findByRole("button", { name: "Lines, Gray" }));
    await waitFor(() => expect(striped()).toMatch(/^(rgb|var|color)/));
    expect(screen.getByRole("button", { name: "Striped rows" })).toHaveAttribute(
      "aria-pressed",
      "true"
    );
    await user.click(screen.getByRole("button", { name: "Table styles" }));
    await user.click(await screen.findByRole("button", { name: "None" }));
    await waitFor(() => expect(striped()).toBe(""));

    await openTab(user, "Table layout");
    await user.click(screen.getByRole("button", { name: "Sort" }));
    await choose(user, await screen.findByRole("menuitem", { name: /A → Z/ }));
    await waitFor(() =>
      expect([...(body()?.querySelectorAll("tr") ?? [])].map((row) => row.textContent)).toEqual([
        "NameSize",
        "a1",
        "b2",
      ])
    );

    const fitted = () => body()?.querySelector("table")?.dataset.autofit;
    expect(fitted()).toBeUndefined();
    await user.click(screen.getByRole("button", { name: "AutoFit" }));
    await choose(user, await screen.findByRole("menuitemradio", { name: /Fit to contents/ }));
    await waitFor(() => expect(fitted()).toBe("contents"));
  });

  it("offers no table's tabs outside one", async () => {
    renderPage(() => <Editor editorSerializedState={BOLD} plugins={() => <CaretInFirstWord />} />);
    await waitFor(() => expect(body()?.textContent).toContain("Hi"));
    expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual([
      "Home",
      "Insert",
      "Layout",
      "Tools",
    ]);
  });
});

describe("Blocks' Status", () => {
  it("puts in the word typed in the pill, in the color pressed", async () => {
    const user = userEvent.setup();
    renderPage(() => <Editor editorSerializedState={BOLD} plugins={() => <CaretInFirstWord />} />);
    await openTab(user, "Insert");
    await user.click(screen.getByRole("button", { name: "Blocks" }));
    await choose(user, await screen.findByRole("menuitem", { name: "Status" }));

    await user.type(await screen.findByRole("textbox", { name: "Status text" }), "Done");
    await user.click(screen.getByRole("button", { name: "Green" }));
    await user.click(screen.getByRole("button", { name: "Insert" }));

    expect(await screen.findByRole("button", { name: "Change status" })).toHaveTextContent("Done");
    // Nothing left to fill in.
    await waitFor(() => expect(screen.queryByRole("textbox", { name: "Status text" })).toBeNull());
  });
});

describe("Bulleted list's bullets", () => {
  layOutVirtualList((element) => element.getAttribute("role") === "listbox", {
    height: 256,
    rowHeight: 28,
  });
  const uploads = (upload: (file: File) => Promise<string>) =>
    defineExtension({
      name: "test/uploads",
      dependencies: [configExtension(ImagesExtension, { useUpload: () => upload })],
    });

  it("make a list with the one picked, a symbol or a picture among them", async () => {
    const user = userEvent.setup();
    const upload = vi.fn(async (_: File) => "/uploads/1/skull.png");
    const extension = uploads(upload);
    const fromFiles = {
      id: "initiative",
      label: "This initiative",
      run: (_: unknown, onPick: (picture: { src: string; altText: string }) => void) =>
        onPick({ src: "/uploads/1/raven.png", altText: "" }),
    };
    renderPage(() => (
      <Editor
        editorSerializedState={BOLD}
        extension={extension}
        pictureActions={[fromFiles]}
        plugins={() => <CaretInFirstWord />}
      />
    ));
    await waitFor(() => expect(body()?.textContent).toContain("Hi"));
    const list = () => body()?.querySelector("ul")?.style;
    const open = async () => user.click(screen.getByRole("button", { name: "Bullet style" }));

    const picture = async (from: RegExp) => {
      await open();
      await choose(user, await screen.findByRole("menuitem", { name: "Picture" }));
      await choose(user, await screen.findByRole("menuitem", { name: from }));
    };
    const click = vi.spyOn(HTMLInputElement.prototype, "click").mockImplementation(function (
      this: HTMLInputElement
    ) {
      Object.defineProperty(this, "files", { value: [new File(["png"], "skull.png")] });
      this.onchange?.(new Event("change"));
    });

    // One that can't be stored leaves the words as they are.
    const refused = vi.spyOn(host.toast, "error").mockImplementation(() => "");
    upload.mockRejectedValueOnce(new Error("full"));
    await picture(/My computer/);
    await waitFor(() => expect(refused).toHaveBeenCalled());
    expect(list()).toBeUndefined();

    await open();
    await choose(user, await screen.findByRole("menuitemradio", { name: "Arrow" }));
    await waitFor(() => expect(list()?.listStyleType).toContain("➢"));

    await open();
    expect(await screen.findByRole("menuitemradio", { name: "Arrow" })).toBeChecked();
    await choose(user, screen.getByRole("menuitem", { name: "Symbol…" }));
    await user.type(await screen.findByRole("textbox", { name: /Find a symbol/ }), "2192{Enter}");
    await waitFor(() => expect(list()?.listStyleType).toContain("→"));

    await picture(/This initiative/);
    await waitFor(() =>
      expect(list()?.getPropertyValue("--picture-bullet")).toContain("/uploads/1/raven.png")
    );
    expect(list()?.listStyleType).toBe("");

    // One from this device, once it is stored.
    await picture(/My computer/);
    click.mockRestore();
    await waitFor(() =>
      expect(list()?.getPropertyValue("--picture-bullet")).toContain("/uploads/1/skull.png")
    );
  });
});

describe("the Layout tab", () => {
  const saved: SerializedEditorState[] = [];
  const root = () =>
    saved.at(-1)?.root as unknown as
      | { $?: Record<string, unknown>; children: { type: string }[] }
      | undefined;
  const open = async (user: User, state: SerializedEditorState) => {
    saved.length = 0;
    renderPage(() => (
      <Editor
        editorSerializedState={state}
        onSerializedChange={(next) => saved.push(next)}
        plugins={() => <CaretInFirstWord />}
      />
    ));
    await openTab(user, "Layout");
  };

  it("opens before the caret is in any block", async () => {
    await open(userEvent.setup(), documentOf({ type: "paragraph", version: 1, children: [] }));
    expect(screen.getByRole("button", { name: "Breaks" })).toBeVisible();
  });

  it("sets a page with no size up in US Letter, or the paper chosen", async () => {
    const user = userEvent.setup();
    await open(user, BOLD);

    await user.click(screen.getByRole("button", { name: "Orientation" }));
    await choose(user, await screen.findByRole("menuitemradio", { name: "Landscape" }));
    const inch = { top: 1440, right: 1440, bottom: 1440, left: 1440 };
    await waitFor(() =>
      expect(root()?.$).toEqual({
        pgSz: { w: 15840, h: 12240, orient: "landscape" },
        pgMar: inch,
      })
    );

    await user.click(screen.getByRole("button", { name: "Paper size" }));
    await choose(user, await screen.findByRole("menuitemradio", { name: /A4/ }));
    await waitFor(() =>
      expect(root()?.$).toEqual({ pgSz: { w: 16838, h: 11906, orient: "landscape" }, pgMar: inch })
    );
  });

  it("starts a new page after the table the caret is in", async () => {
    const user = userEvent.setup();
    await open(user, TABLE);

    await user.click(screen.getByRole("button", { name: "Breaks" }));
    await choose(user, await screen.findByRole("menuitem", { name: /Page break/ }));
    await waitFor(() =>
      expect(root()?.children.map((block) => block.type)).toEqual([
        "table",
        "pagebreak",
        "paragraph",
      ])
    );
  });

  it("indents the paragraph by a measure typed", async () => {
    const user = userEvent.setup();
    await open(user, BOLD);

    const left = screen.getByRole("textbox", { name: "Indent from the left" });
    await user.clear(left);
    await user.type(left, "0.5{Enter}");
    await waitFor(() => expect(root()?.children[0]).toMatchObject({ $: { indentLeft: 52 } }));
    expect(left).toHaveValue("0.5″");
  });

  it("changes the columns the caret is in, keeping what those taken away held", async () => {
    const user = userEvent.setup();
    await open(
      user,
      documentOf({
        type: "layout-container",
        version: 1,
        templateColumns: "1fr 1fr 1fr",
        children: ["Left", "Middle", "Right"].map((words) => ({
          type: "layout-item",
          version: 1,
          children: [{ type: "paragraph", version: 1, children: [textOf(words)] }],
        })),
      })
    );
    const pick = async (name: string) => {
      await user.click(screen.getByRole("button", { name: "Columns" }));
      await choose(user, await screen.findByRole("menuitemradio", { name }));
    };
    // Each paragraph, and how many columns it is one of.
    const columns = () =>
      [...(body()?.querySelectorAll("p") ?? [])].map(({ textContent, parentElement }) =>
        parentElement === body()
          ? textContent
          : `${textContent} of ${parentElement?.parentElement?.children.length}`
      );

    await pick("2 columns (equal width)");
    await waitFor(() => expect(columns()).toEqual(["Left of 2", "Middle of 2", "Right of 2"]));
    await pick("One column");
    await waitFor(() => expect(columns()).toEqual(["Left", "Middle", "Right"]));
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

  it("gives the page the keyboard back as its menu closes", async () => {
    const user = userEvent.setup();
    let editor: LexicalEditor | null = null;
    function Keep() {
      [editor] = useLexicalComposerContext();
      return null;
    }
    renderPage(() => <Editor editorSerializedState={SHAPES} plugins={() => <Keep />} />);
    await waitFor(() => expect(screen.getAllByRole("img")).toHaveLength(2));
    const lexical = editor as unknown as LexicalEditor;
    lexical.update(() => {
      const first = $getRoot().getFirstChild();
      const selection = $createNodeSelection();
      if ($isElementNode(first)) selection.add(first.getChildAtIndex(0)?.getKey() ?? "");
      $setSelection(selection);
    });
    await user.click(await screen.findByRole("tab", { name: "Shape" }));
    await user.click(screen.getByRole("button", { name: "Wrap text" }));
    await user.click(await screen.findByRole("menuitemradio", { name: "Behind text" }));

    await waitFor(() => expect(lexical.getRootElement()).toHaveFocus());
    // Still selected, for the next command.
    expect(lexical.read(() => $isNodeSelection($getSelection()))).toBe(true);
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

    await openTab(user, "Tools");
    await user.click(screen.getByRole("button", { name: "Find and replace" }));
    await user.type(screen.getByRole("textbox", { name: "Find" }), "cat");
    expect(await screen.findByText("1 of 3")).toBeInTheDocument();

    await user.type(screen.getByRole("textbox", { name: "Replace with" }), "dog");
    await user.click(screen.getByRole("button", { name: "Replace all" }));
    await waitFor(() => expect(text()).toBe("dog dog dog"));
    expect(screen.getByText("No matches")).toBeInTheDocument();
  });

  it("opens from the keyboard", async () => {
    const user = userEvent.setup();
    renderPage(() => <Editor editorSerializedState={BOLD} plugins={() => <CaretInFirstWord />} />);
    await waitFor(() => expect(body()?.textContent).toContain("Hi"));

    await user.click(body() as HTMLElement);
    await user.keyboard("{Control>}f{/Control}");
    expect(await screen.findByRole("textbox", { name: "Find" })).toHaveFocus();
  });
});
