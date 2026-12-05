import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { $getRoot, $isTextNode, type SerializedEditorState } from "lexical";
import { useEffect } from "react";
import { describe, expect, it } from "vitest";

import { renderPage } from "@/__tests__/helpers/render";
import { Editor } from "@/ui/editor/editor";

/** One paragraph holding "Hi" in bold. */
const BOLD = {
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
        textFormat: 1,
        textStyle: "",
        children: [
          { type: "text", version: 1, detail: 0, format: 1, mode: "normal", style: "", text: "Hi" },
        ],
      },
    ],
  },
} as unknown as SerializedEditorState;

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
});
