import { act, fireEvent, waitFor } from "@testing-library/react";
import {
  $createNodeSelection,
  $getRoot,
  $isElementNode,
  $setSelection,
  type LexicalEditor,
  type SerializedEditorState,
} from "lexical";
import { afterEach, describe, expect, it, vi } from "vitest";

import { renderPage } from "@/__tests__/helpers/render";
import { Editor } from "@/ui/editor/editor";

const text = (words: string) => ({
  type: "text",
  version: 1,
  detail: 0,
  format: 0,
  mode: "normal",
  style: "",
  text: words,
});

const paragraph = (...children: object[]) => ({
  type: "paragraph",
  version: 1,
  direction: null,
  format: "",
  indent: 0,
  textFormat: 0,
  textStyle: "",
  children,
});

const star = (format: object) => ({
  type: "shape",
  version: 1,
  shape: "star5",
  width: 96,
  height: 96,
  fill: "red",
  $: { altText: "A star", ...format },
});

const documentOf = (...children: object[]) =>
  ({
    root: { type: "root", version: 1, direction: null, format: "", indent: 0, children },
  }) as unknown as SerializedEditorState;

type Editable = HTMLElement & { __lexicalEditor: LexicalEditor };

/** The page with the star selected, and its editor. */
async function selectedStar(document: SerializedEditorState) {
  const saved: SerializedEditorState[] = [];
  const { container } = renderPage(() => (
    <Editor editorSerializedState={document} onSerializedChange={(state) => saved.push(state)} />
  ));
  const root = await waitFor(() => {
    const editable = container.querySelector<Editable>('[data-lexical-editor="true"]');
    expect(editable).not.toBeNull();
    return editable as Editable;
  });
  const editor = root.__lexicalEditor;
  const key = editor.read(() => {
    const shape = $getRoot()
      .getChildren()
      .flatMap((block) => ($isElementNode(block) ? block.getChildren() : []))
      .find((node) => node.getType() === "shape");
    return shape?.getKey() ?? "";
  });
  const drawn = editor.getElementByKey(key) as HTMLElement;
  vi.spyOn(drawn, "getBoundingClientRect").mockReturnValue(rect(0, 0, 96, 96));
  act(() =>
    editor.update(() => {
      const selection = $createNodeSelection();
      selection.add(key);
      $setSelection(selection);
    })
  );
  // Its frame is up over the page, and takes the pointer.
  const frame = await waitFor(() => {
    const surface = container.querySelector<HTMLElement>("[data-over-page] .cursor-grab");
    expect(surface).not.toBeNull();
    return surface as HTMLElement;
  });
  /** The blocks of the document as it was last saved, each as its children's types. */
  const blocks = () => {
    const last = saved.at(-1) as unknown as {
      root: { children: { children: { type: string; text?: string }[] }[] };
    };
    return last.root.children.map((block) =>
      block.children.map((child) => child.text ?? child.type)
    );
  };
  const formatOf = () =>
    editor.read(() => {
      const node = editor.getEditorState()._nodeMap.get(key);
      return node ? (node.exportJSON() as { $?: Record<string, unknown> }).$ : undefined;
    });
  return { root, editor, frame, drawn, blocks, formatOf };
}

const drag = (frame: HTMLElement, to: { clientX: number; clientY: number }) => {
  fireEvent.pointerDown(frame, { button: 0, clientX: 0, clientY: 0 });
  fireEvent.pointerMove(document, to);
  fireEvent.pointerUp(document, to);
};

const rect = (left: number, top: number, width: number, height: number) =>
  ({ left, top, width, height, right: left + width, bottom: top + height }) as DOMRect;

/** Put the page `root` holds on a sheet with lines 20 px apart. */
const gridUnder = (root: HTMLElement) => {
  const page = document.createElement("div");
  page.dataset.pageSheet = "";
  page.innerHTML = '<svg data-snap-step="20"></svg>';
  root.parentElement?.setAttribute("data-pages", "");
  root.before(page);
};

afterEach(() => {
  vi.restoreAllMocks();
  Reflect.deleteProperty(document, "caretRangeFromPoint");
});

describe("moving a picture or a shape", () => {
  it("in line, puts it where the caret is under the pointer, keeping it whole", async () => {
    const { root, editor, frame, drawn, blocks, formatOf } = await selectedStar(
      documentOf(paragraph(text("Hello world"), star({})))
    );
    const words = root.querySelector("[data-lexical-text]")?.firstChild as Text;
    Object.defineProperty(document, "caretRangeFromPoint", {
      configurable: true,
      value: () => {
        const range = document.createRange();
        range.setStart(words, 5);
        return range;
      },
    });

    // A gesture the browser takes over ends where it was, moving nothing.
    fireEvent.pointerDown(frame, { button: 0, clientX: 0, clientY: 0 });
    fireEvent.pointerMove(document, { clientX: 40, clientY: 2 });
    fireEvent.pointerCancel(document);
    fireEvent.pointerUp(document, { clientX: 40, clientY: 2 });
    expect(drawn.style.translate).toBe("");
    expect(
      editor.read(() => {
        const first = $getRoot().getFirstChild();
        return $isElementNode(first) ? first.getChildren().map((node) => node.getType()) : [];
      })
    ).toEqual(["text", "shape"]);

    drag(frame, { clientX: 40, clientY: 2 });

    await waitFor(() => expect(blocks()).toEqual([["Hello", "shape", " world"]]));
    expect(formatOf()).toEqual({ altText: "A star" });
  });

  it("at an edge, goes to the start of the paragraph under the pointer, on its side", async () => {
    const { root, frame, blocks, formatOf } = await selectedStar(
      documentOf(paragraph(star({ wrap: { mode: "left" } }), text("One")), paragraph(text("Two")))
    );
    const [first, second] = root.querySelectorAll("p");
    vi.spyOn(root, "getBoundingClientRect").mockReturnValue(rect(0, 0, 600, 400));
    vi.spyOn(first, "getBoundingClientRect").mockReturnValue(rect(0, 0, 600, 96));
    vi.spyOn(second, "getBoundingClientRect").mockReturnValue(rect(0, 120, 600, 24));

    drag(frame, { clientX: 500, clientY: 130 });

    await waitFor(() => expect(blocks()).toEqual([["One"], ["shape", "Two"]]));
    expect(formatOf()).toEqual({ altText: "A star", wrap: { mode: "right" } });
  });

  it("behind the text, snaps to the page's grid, but not with Alt held", async () => {
    const { root, frame, formatOf } = await selectedStar(
      documentOf(paragraph(star({ wrap: { mode: "behind", x: 0, y: 0 } }), text("Over it")))
    );
    gridUnder(root);
    const to = { clientX: 33, clientY: 48 };

    fireEvent.pointerDown(frame, { button: 0, clientX: 0, clientY: 0 });
    fireEvent.pointerMove(document, to);
    fireEvent.pointerUp(document, to);
    await waitFor(() => expect(formatOf()).toMatchObject({ wrap: { x: 40, y: 40 } }));

    fireEvent.pointerDown(frame, { button: 0, clientX: 0, clientY: 0 });
    fireEvent.pointerMove(document, { ...to, altKey: true });
    fireEvent.pointerUp(document, { ...to, altKey: true });
    await waitFor(() => expect(formatOf()).toMatchObject({ wrap: { x: 33, y: 48 } }));
  });

  it("turned, snaps by the edges it is drawn with", async () => {
    const { root, frame, drawn, formatOf } = await selectedStar(
      documentOf(paragraph(star({ rotation: 90, wrap: { mode: "behind", x: 0, y: 0 } }), text("A")))
    );
    // Drawn 50 px further right and 50 higher than its own corner.
    vi.spyOn(drawn, "getBoundingClientRect").mockReturnValue(rect(0, 0, 200, 100));
    gridUnder(root);

    drag(frame, { clientX: 33, clientY: 92 });

    // Its drawn corner is on 80, 40.
    await waitFor(() => expect(formatOf()).toMatchObject({ wrap: { x: 30, y: 90 } }));
  });

  it("behind the text, moves by the keyboard, further with Shift", async () => {
    const { root, formatOf } = await selectedStar(
      documentOf(paragraph(star({ wrap: { mode: "behind", x: 10, y: 0 } }), text("Over it")))
    );

    fireEvent.keyDown(root, { key: "ArrowRight", ctrlKey: true, shiftKey: true });
    fireEvent.keyDown(root, { key: "ArrowUp", ctrlKey: true });

    await waitFor(() =>
      expect(formatOf()).toEqual({ altText: "A star", wrap: { mode: "behind", x: 20, y: -1 } })
    );
  });
});

describe("resizing a turned shape", () => {
  it("snaps the edge the side dragged faces, but not with Alt held", async () => {
    const sized = (star: number, page: number) =>
      function (this: HTMLElement) {
        return this.getAttribute("role") === "img" ? star : page;
      };
    vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockImplementation(sized(200, 1000));
    vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockImplementation(sized(100, 1000));
    const turned = {
      ...star({ rotation: 90, wrap: { mode: "behind", x: 0, y: 0 } }),
      width: 200,
      height: 100,
    };
    const { root } = await selectedStar(documentOf(paragraph(turned, text("Over it"))));
    vi.spyOn(root, "getBoundingClientRect").mockReturnValue(rect(0, 0, 1000, 1000));
    gridUnder(root);
    const shape = document.querySelector<HTMLElement>('[role="img"]') as HTMLElement;
    vi.spyOn(shape, "getBoundingClientRect").mockReturnValue(rect(50, -50, 100, 200));
    const east = document.querySelector<HTMLElement>("[data-over-page] .cursor-ew-resize");

    // Turned a quarter, its right side is drawn at the bottom, at 150.
    fireEvent.pointerDown(east as HTMLElement, { button: 0, clientX: 0, clientY: 0 });
    fireEvent.pointerMove(document, { clientX: 0, clientY: 33, altKey: true });
    expect(shape.style.width).toBe("233px");
    // 50 + 220 / 2 is on the line at 160.
    fireEvent.pointerMove(document, { clientX: 0, clientY: 33 });
    expect(shape.style.width).toBe("220px");
    fireEvent.pointerUp(document, { clientX: 0, clientY: 33 });
  });
});

describe("resizing a shape drawn smaller than it is", () => {
  /** An 800 × 200 star drawn at half that, as in a column narrower than it. */
  async function halfDrawnStar() {
    const drawnAt = (size: number, page: number) =>
      function (this: HTMLElement) {
        return this.getAttribute("role") === "img" ? size : page;
      };
    vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockImplementation(drawnAt(400, 1000));
    vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockImplementation(drawnAt(100, 1000));
    const { editor } = await selectedStar(
      documentOf(paragraph({ ...star({}), width: 800, height: 200 }))
    );
    /** Each shape's size as the document keeps it. */
    const sizes = () =>
      editor.read(() =>
        $getRoot()
          .getChildren()
          .flatMap((block) => ($isElementNode(block) ? block.getChildren() : []))
          .map((node) => node.exportJSON() as { width?: number; height?: number })
      );
    const east = document.querySelector<HTMLElement>("[data-over-page] .cursor-ew-resize");
    const shape = document.querySelector<HTMLElement>('[role="img"]');
    return { east: east as HTMLElement, shape: shape as HTMLElement, sizes };
  }

  it("keeps its size when a handle is let go of where it was taken", async () => {
    const { east, shape, sizes } = await halfDrawnStar();

    fireEvent.pointerDown(east, { button: 0, clientX: 0, clientY: 0 });
    fireEvent.pointerUp(document, { clientX: 0, clientY: 0 });

    expect(sizes()).toMatchObject([{ width: 800, height: 200 }]);
    // Drawn from its own size again, not the one the drag set inline.
    expect(shape.style.width).toBe("800px");
    expect(shape.style.height).toBe("");
  });

  it("is as small as it goes when a handle is dragged past its other side", async () => {
    const { east, shape } = await halfDrawnStar();

    fireEvent.pointerDown(east, { button: 0, clientX: 0, clientY: 0 });
    fireEvent.pointerMove(document, { clientX: -410, clientY: 0 });

    expect(shape.style.width).toBe("16px");
    fireEvent.pointerUp(document, { clientX: -410, clientY: 0 });
  });

  it("changes its own size in the proportion it is dragged", async () => {
    const { east, sizes } = await halfDrawnStar();

    drag(east, { clientX: 40, clientY: 0 });

    await waitFor(() => expect(sizes()).toMatchObject([{ width: 880, height: 200 }]));
  });
});
