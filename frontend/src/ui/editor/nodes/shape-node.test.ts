import { buildEditorFromExtensions } from "@lexical/extension";
import { describe, expect, it } from "vitest";

import { ShapesExtension } from "@/ui/editor/extensions/shapes-extension";

const words = (text: string) => ({
  type: "paragraph",
  version: 1,
  direction: null,
  format: "",
  indent: 0,
  textFormat: 0,
  textStyle: "",
  children: [{ type: "text", version: 1, detail: 0, format: 0, mode: "normal", style: "", text }],
});

const documentOf = (shape: object) => ({
  root: {
    type: "root",
    version: 1,
    direction: null,
    format: "",
    indent: 0,
    children: [{ ...words(""), children: [shape] }],
  },
});

/** The shape a document holds, read in and written back out. */
const readBack = (shape: object) => {
  const editor = buildEditorFromExtensions(ShapesExtension);
  editor.setEditorState(editor.parseEditorState(JSON.stringify(documentOf(shape))));
  return (editor.getEditorState().toJSON().root.children[0] as unknown as { children: object[] })
    .children[0];
};

const STAR = {
  type: "shape",
  version: 1,
  shape: "star5",
  width: 120,
  height: 80,
  fill: "theme:primary",
  outline: "#123456",
  textBody: {
    editorState: { root: { ...documentOf({}).root, children: [words("In a star")] } },
  },
};

describe("a shape in a document", () => {
  it("is written back as it was read, its words with it", () => {
    expect(readBack(STAR)).toEqual(STAR);
  });

  it("reads what it cannot use as its defaults", () => {
    expect(
      readBack({ type: "shape", version: 1, shape: 7, width: -3, height: "tall", fill: null })
    ).toMatchObject({ shape: "", width: 96, height: 96, fill: "", outline: "" });
  });
});
