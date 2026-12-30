import { screen } from "@testing-library/react";
import type { SerializedEditorState } from "lexical";
import { describe, expect, it } from "vitest";

import { renderPage } from "@/__tests__/helpers/render";
import { Editor } from "@/ui/editor/editor";

const paragraph = (children: object[]) => ({
  type: "paragraph",
  version: 1,
  direction: null,
  format: "",
  indent: 0,
  textFormat: 0,
  textStyle: "",
  children,
});

const shape = (fields: object) => ({
  type: "shape",
  version: 1,
  shape: "star5",
  width: 96,
  height: 96,
  fill: "red",
  ...fields,
});

const root = (children: object[]) => ({
  type: "root",
  version: 1,
  direction: null,
  format: "",
  indent: 0,
  children,
});

const words = (text: string) => ({
  editorState: {
    root: root([
      paragraph([
        { type: "text", version: 1, detail: 0, format: 0, mode: "normal", style: "", text },
      ]),
    ]),
  },
});

describe("a shape's name", () => {
  it("is its alt text with no words in it, and its words with some", async () => {
    const document = {
      root: root([
        paragraph([
          shape({ $: { altText: "A red star" } }),
          shape({ $: { altText: "Not read" }, textBody: words("In a star") }),
        ]),
      ]),
    } as unknown as SerializedEditorState;
    renderPage(() => <Editor editorSerializedState={document} />);

    expect(await screen.findByRole("img", { name: "A red star" })).toBeInTheDocument();
    expect(await screen.findByRole("group", { name: "In a star" })).toBeInTheDocument();
  });
});

describe("a shape's words", () => {
  it("keep the spacing and alignment a Word file's text box gave them", async () => {
    const textBody = words("Bring garlic");
    Object.assign(textBody.editorState.root.children[0], {
      format: "left",
      $: { lineSpacing: 1, spaceBefore: 0, spaceAfter: 8 },
    });
    const document = {
      root: root([paragraph([shape({ textBody })])]),
    } as unknown as SerializedEditorState;
    renderPage(() => <Editor editorSerializedState={document} />);

    const line = (await screen.findByText("Bring garlic")).closest("p");
    expect(line?.style).toMatchObject({
      lineHeight: "1.2",
      paddingBottom: "8px",
      textAlign: "left",
    });
  });
});

describe("a shape's size", () => {
  it("is drawn smaller in a column narrower than it, in its own proportions", async () => {
    const document = {
      root: root([paragraph([shape({ width: 800, height: 200, $: { altText: "Banner" } })])]),
    } as unknown as SerializedEditorState;
    renderPage(() => <Editor editorSerializedState={document} />);

    const drawn = await screen.findByRole("img", { name: "Banner" });
    expect(drawn).toHaveClass("max-w-full");
    expect(drawn.parentElement?.parentElement).toHaveClass("max-w-full");
    // The span Lexical keeps it in, or that is as wide as the shape.
    expect(drawn.closest("p > span")).toHaveClass("max-w-full");
    expect(drawn.style).toMatchObject({ width: "800px", height: "", aspectRatio: "800 / 200" });
  });
});
