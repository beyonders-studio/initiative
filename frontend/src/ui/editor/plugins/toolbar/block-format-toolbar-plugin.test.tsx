import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { $getRoot, $isTextNode, type LexicalEditor, type SerializedEditorState } from "lexical";
import { describe, expect, it } from "vitest";

import { renderPage } from "@/__tests__/helpers/render";
import { Editor } from "@/ui/editor/editor";

const STATE = {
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
        textFormat: 0,
        textStyle: "",
        children: [
          { type: "text", version: 1, detail: 0, format: 0, mode: "normal", style: "", text: "Hi" },
        ],
      },
    ],
  },
} as unknown as SerializedEditorState;

type Editable = HTMLElement & { __lexicalEditor: LexicalEditor };

/** An editor on `STATE`, the caret at its start, and what it saves. */
const open = async () => {
  const saved: SerializedEditorState[] = [];
  const { container } = renderPage(() => (
    <Editor editorSerializedState={STATE} onSerializedChange={(state) => saved.push(state)} />
  ));
  const editable = await waitFor(() => {
    const element = container.querySelector<Editable>('[data-lexical-editor="true"]');
    if (!element?.textContent?.includes("Hi")) throw new Error("the editor has not rendered");
    return element;
  });
  editable.__lexicalEditor.update(() => {
    const text = $getRoot().getFirstDescendant();
    if ($isTextNode(text)) text.select(0, 0);
  });
  return { saved, editable, user: userEvent.setup() };
};

describe("the text styles", () => {
  it("offers Google Docs' styles and sets the block in the one picked", async () => {
    const { saved, user } = await open();
    const style = screen.getByRole("button", { name: "Text style" });
    await waitFor(() => expect(style).toHaveTextContent("Normal text"));
    await user.click(style);
    const styles = within(await screen.findByRole("group", { name: "Text style" }));
    expect(styles.getAllByRole("button").map((option) => option.textContent)).toEqual([
      "Normal text",
      "Title",
      "Subtitle",
      "Heading 1",
      "Heading 2",
      "Heading 3",
      "Heading 4",
      "Heading 5",
      "Heading 6",
      "Quote",
      "Code block",
    ]);
    await user.click(styles.getByRole("button", { name: "Title" }));

    await waitFor(() => expect(saved.at(-1)?.root.children[0]).toMatchObject({ type: "title" }));
    expect(style).toHaveTextContent("Title");
  });
});

describe("a numbered list", () => {
  it("starts at the number typed in Start at…", async () => {
    const { saved, editable, user } = await open();
    await user.click(screen.getByRole("button", { name: "Numbered list" }));
    const numbering = screen.getByRole("button", { name: "Number style" });
    await waitFor(() => expect(numbering).toBeEnabled());
    await user.click(numbering);
    await user.click(await screen.findByRole("menuitem", { name: "Start at…" }));

    const dialog = within(await screen.findByRole("dialog", { name: "Start numbering at" }));
    const number = dialog.getByRole("spinbutton", { name: "Number" });
    await user.clear(number);
    await user.type(number, "-1");
    expect(dialog.getByRole("button", { name: "Apply" })).toBeDisabled();
    await user.clear(number);
    await user.type(number, "5{Enter}");

    await waitFor(() => expect(saved.at(-1)?.root.children[0]).toMatchObject({ start: 5 }));
    expect(editable.querySelector("ol")?.start).toBe(5);
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});
