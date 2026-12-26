import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { $getRoot, $nodesOfType, type LexicalEditor, type SerializedEditorState } from "lexical";
import { useEffect } from "react";
import { describe, expect, it } from "vitest";

import { layOutVirtualList } from "@/__tests__/helpers/layOutVirtualList";
import { renderPage } from "@/__tests__/helpers/render";
import { Editor } from "@/ui/editor/editor";
import { ShapeNode } from "@/ui/editor/nodes/shape-node";

const WORDS = {
  root: {
    type: "root",
    version: 1,
    direction: null,
    format: "",
    indent: 0,
    children: [
      {
        type: "paragraph",
        version: 1,
        direction: null,
        format: "",
        indent: 0,
        children: [
          { type: "text", version: 1, detail: 0, format: 0, mode: "normal", style: "", text: "Hi" },
        ],
      },
    ],
  },
} as unknown as SerializedEditorState;

let editor: LexicalEditor | null = null;

/** Keeps the editor, and puts the caret after the words. */
function CaretAtEnd() {
  const [composer] = useLexicalComposerContext();
  useEffect(() => {
    editor = composer;
    composer.update(() => $getRoot().selectEnd());
  }, [composer]);
  return null;
}

const shapes = () =>
  editor?.getEditorState().read(() => $nodesOfType(ShapeNode).map((node) => node.__shape));

const open = async () => {
  renderPage(() => <Editor editorSerializedState={WORDS} plugins={() => <CaretAtEnd />} />);
  await waitFor(() =>
    expect(document.querySelector("[contenteditable]")?.textContent).toContain("Hi")
  );
};

describe("putting a shape in", () => {
  layOutVirtualList((element) => element.getAttribute("role") === "listbox", {
    height: 256,
    rowHeight: 28,
  });

  it("finds a shape by name and puts it in at the caret", async () => {
    const user = userEvent.setup();
    await open();

    await user.click(screen.getByRole("tab", { name: "Insert" }));
    await user.click(screen.getByRole("button", { name: "Shapes" }));
    const search = await screen.findByRole("textbox", { name: "Find a shape" });
    search.focus();
    // Typed into the search, not taken by the menu to jump between entries.
    await user.keyboard("Heart{ArrowDown}{Enter}");

    await waitFor(() => expect(shapes()).toEqual(["heart"]));
  });

  it("puts the shape pressed in", async () => {
    const user = userEvent.setup();
    await open();

    await user.click(screen.getByRole("tab", { name: "Insert" }));
    await user.click(screen.getByRole("button", { name: "Shapes" }));
    await user.click(await screen.findByRole("option", { name: "Arrow: Right" }));

    await waitFor(() => expect(shapes()).toEqual(["rightArrow"]));
  });
});

describe("putting a symbol in", () => {
  it("types the symbol found into the text at the caret", async () => {
    const user = userEvent.setup();
    await open();

    await user.click(screen.getByRole("tab", { name: "Insert" }));
    await user.click(screen.getByRole("button", { name: "Symbol" }));
    (await screen.findByRole("textbox", { name: "Find a symbol by name or code" })).focus();
    await user.keyboard("greek small omega{Enter}");

    await waitFor(() =>
      expect(document.querySelector("[contenteditable]")?.textContent).toBe("Hiω")
    );
  });
});
