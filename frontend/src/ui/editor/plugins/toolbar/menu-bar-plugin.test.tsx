import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { $getRoot, $isTextNode, type SerializedEditorState } from "lexical";
import { useEffect } from "react";
import { describe, expect, it } from "vitest";

import { renderPage } from "@/__tests__/helpers/render";
import { Editor } from "@/ui/editor/editor";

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
