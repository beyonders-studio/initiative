import { buildEditorFromExtensions } from "@lexical/extension";
import { $getRoot, type LexicalNode } from "lexical";
import { describe, expect, it } from "vitest";

import { ShapesExtension } from "@/ui/editor/extensions/shapes-extension";
import { $getFormat, $setFormat, readFormat } from "@/ui/editor/nodes/format-state";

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

const read = (shape: object) => {
  const editor = buildEditorFromExtensions(ShapesExtension);
  editor.setEditorState(editor.parseEditorState(JSON.stringify(documentOf(shape))));
  return editor.getEditorState();
};

/** The shape a document holds, read in and written back out. */
const readBack = (shape: object) =>
  (read(shape).toJSON().root.children[0] as unknown as { children: object[] }).children[0];

/** The format of the shape a document holds. */
const formatOf = (shape: object) =>
  read(shape).read(() => $getFormat($getRoot().getFirstDescendant() as LexicalNode));

const STAR = {
  type: "shape",
  version: 1,
  shape: "star5",
  width: 120,
  height: 80,
  fill: "theme:primary",
  $: {
    outline: "#123456",
    outlineWidth: 3,
    dash: "dash-dot",
    tailEnd: { type: "stealth", width: "sm", length: "lg" },
    adjustments: { adj: 30000 },
    rotation: 45,
    flipHorizontal: true,
    flipVertical: true,
    fillOpacity: 0.25,
    shadow: true,
    altText: "A star",
    lockAspect: true,
    wrap: { mode: "behind", x: 120, y: -8 },
  },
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
    ).toMatchObject({ shape: "", width: 96, height: 96, fill: "" });
  });

  it("formats with what it keeps, and the default for any setting it cannot use", () => {
    expect(formatOf(STAR)).toEqual(readFormat(STAR.$));
    const unusable = {
      outline: 3,
      outlineWidth: -2,
      dash: "wavy",
      headEnd: { type: "spiral" },
      adjustments: [1],
      rotation: "a",
      flipHorizontal: "yes",
      fillOpacity: 3,
      shadow: 1,
      altText: { text: "hi" },
      lockAspect: "true",
      wrap: { mode: "behind", x: 10_001, y: 0 },
      order: 1.5,
      name: 4,
      hidden: "yes",
      locked: 1,
      group: { id: "", name: "Badge" },
    };
    expect(formatOf({ ...STAR, $: unusable })).toEqual(readFormat({}));
    expect(readFormat({})).toEqual({
      outline: "",
      outlineWidth: 1.5,
      dash: "solid",
      headEnd: null,
      tailEnd: null,
      adjustments: {},
      rotation: 0,
      flipHorizontal: false,
      flipVertical: false,
      fillOpacity: 1,
      shadow: false,
      altText: "",
      lockAspect: null,
      wrap: null,
      order: 0,
      name: "",
      hidden: false,
      locked: false,
      group: null,
    });
  });

  it("keeps how text wraps around it whole, or else stays in line", () => {
    const wrapOf = (wrap: unknown) => readFormat({ wrap }).wrap;
    expect(wrapOf({ mode: "left", x: 3 })).toEqual({ mode: "left" });
    expect(wrapOf({ mode: "front", x: 0, y: -10_000 })).toEqual({
      mode: "front",
      x: 0,
      y: -10_000,
    });
    const own = { mode: "topAndBottom", x: 40, distT: 8, distB: 0 };
    expect(wrapOf({ ...own, distL: 401, distR: 1.5, y: 3 })).toEqual(own);
    for (const unusable of [
      "left",
      { mode: "topAndBottom" },
      { mode: "around" },
      { mode: "behind", x: 5 },
      { mode: "behind", x: 1.5, y: 0 },
      { mode: "front", x: -1, y: 0 },
      { mode: "front", x: 0, y: 10_001 },
    ]) {
      expect(wrapOf(unusable)).toBeNull();
    }
  });

  it("marks its own element with how text wraps around it, for the page's CSS", () => {
    const editor = buildEditorFromExtensions(ShapesExtension);
    const page = document.createElement("div");
    editor.setRootElement(page);
    editor.setEditorState(editor.parseEditorState(JSON.stringify(documentOf(STAR))));
    const own = page.querySelector<HTMLElement>("[data-wrap]");
    expect(own?.dataset.wrap).toBe("behind");
    expect(own?.style.getPropertyValue("--wrap-x")).toBe("120px");
    expect(own?.style.getPropertyValue("--wrap-y")).toBe("-8px");
    expect(own?.style.getPropertyValue("--wrap-width")).toBe("120px");

    editor.update(
      () =>
        $setFormat($getRoot().getFirstDescendant() as LexicalNode, {
          wrap: { mode: "left", distR: 30 },
        }),
      { discrete: true }
    );
    expect(own?.dataset.wrap).toBe("left");
    expect(own?.style.getPropertyValue("--wrap-x")).toBe("");
    // Its distances from the text, or what each is until it is set.
    expect(
      ["T", "R", "B", "L"].map((side) => own?.style.getPropertyValue(`--wrap-dist${side}`))
    ).toEqual(["0px", "30px", "16px", "16px"]);

    editor.update(
      () => $setFormat($getRoot().getFirstDescendant() as LexicalNode, { wrap: null }),
      {
        discrete: true,
      }
    );
    expect(own?.hasAttribute("data-wrap")).toBe(false);
  });
});
