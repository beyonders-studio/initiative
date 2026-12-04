import { screen, waitFor } from "@testing-library/react";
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

/** The editor on "Hi", with the word selected, and what it saves. */
const renderSelected = async () => {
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
    if ($isTextNode(text)) text.select(0, 2);
  });
  return saved;
};

describe("the text color pickers", () => {
  it("color text in a preset by its variable, so it follows the theme", async () => {
    const saved = await renderSelected();
    const user = userEvent.setup();

    await user.click(screen.getByRole("button", { name: "Text Color" }));
    await user.click(await screen.findByRole("radio", { name: "Red" }));

    await waitFor(() => expect(JSON.stringify(saved.at(-1))).toContain("color: var(--preset-red)"));
  });

  it("highlight in a preset's pale version", async () => {
    const saved = await renderSelected();
    const user = userEvent.setup();

    await user.click(screen.getByRole("button", { name: "Highlight color" }));
    await user.click(await screen.findByRole("radio", { name: "Blue" }));

    await waitFor(() =>
      expect(JSON.stringify(saved.at(-1))).toContain("background-color: var(--preset-blue-soft)")
    );
  });
});
