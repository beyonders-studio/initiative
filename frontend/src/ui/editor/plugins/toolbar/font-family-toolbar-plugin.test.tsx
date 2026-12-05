import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { $getRoot, $isTextNode, type LexicalEditor, type SerializedEditorState } from "lexical";
import { afterEach, describe, expect, it } from "vitest";

import { renderPage } from "@/__tests__/helpers/render";
import { Editor } from "@/ui/editor/editor";
import { setBrand } from "@/ui/host";
import { BUILT_IN_THEMES, FileThemeProvider } from "@/ui/theme";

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

describe("the font menu", () => {
  afterEach(() => setBrand(null));

  it("sets text in the community's font by its role", async () => {
    setBrand({ colors: [], fonts: [{ role: "heading", name: "Playfair Display" }] });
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

    const user = userEvent.setup();
    const font = screen.getByRole("combobox", { name: "Font" });
    await user.click(font);
    // A role the community set no font for is offered in the app's own.
    expect(screen.getByRole("option", { name: "Body (Outfit)" })).toBeInTheDocument();
    await user.click(screen.getByRole("option", { name: /Playfair Display/ }));

    await waitFor(() =>
      expect(JSON.stringify(saved.at(-1))).toContain("font-family: var(--brand-heading)")
    );
    expect(font).toHaveTextContent("Playfair Display");
  });

  it("offers a document's theme fonts and names the one text falls back to", async () => {
    const [classic] = BUILT_IN_THEMES;
    renderPage(() => (
      <FileThemeProvider theme={classic} brandName="Brand">
        <Editor editorSerializedState={STATE} />
      </FileThemeProvider>
    ));

    const font = await screen.findByRole("combobox", { name: "Font" });
    expect(font).toHaveTextContent("Default (Times New Roman)");
    await userEvent.setup().click(font);
    expect(screen.getByRole("option", { name: "Heading (Georgia)" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "Body (Times New Roman)" })).toBeInTheDocument();
  });
});
