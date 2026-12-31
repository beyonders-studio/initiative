import { buildEditorFromExtensions } from "@lexical/extension";
import { $getRoot, $isElementNode } from "lexical";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ShapesExtension } from "@/ui/editor/extensions/shapes-extension";
import {
  $arrange,
  $canAlign,
  $distribute,
  $group,
  $isObjectNode,
  $layers,
  $lineUp,
  $moveLayers,
  $nudge,
  $putAt,
  $selectObjects,
  $ungroup,
  $wrapAs,
  type LayerPlace,
} from "@/ui/editor/layers";
import { $getFormat, $setFormat } from "@/ui/editor/nodes/format-state";

const element = (type: string, children: object[]) => ({
  type,
  version: 1,
  direction: null,
  format: "",
  indent: 0,
  children,
});

/** Shapes named a, b, c… in one paragraph, each over most of the last. */
const open = (...formats: object[]) => {
  const shapes = formats.map((format, index) => ({
    type: "shape",
    version: 1,
    shape: "rect",
    width: 50,
    height: 50,
    fill: "",
    $: {
      name: "abcdef"[index],
      wrap: { mode: "front", x: index * 10, y: 0 },
      ...format,
    },
  }));
  const root = element("root", [
    { ...element("paragraph", shapes), textFormat: 0, textStyle: "" },
    { ...element("paragraph", []), textFormat: 0, textStyle: "" },
  ]);
  const editor = buildEditorFromExtensions(ShapesExtension);
  editor.setRootElement(document.createElement("div"));
  editor.setEditorState(editor.parseEditorState(JSON.stringify({ root })));
  const $named = (names: string) => {
    const paragraph = $getRoot().getFirstChildOrThrow();
    const nodes = $isElementNode(paragraph) ? paragraph.getChildren().filter($isObjectNode) : [];
    return [...names].flatMap((name) => nodes.filter((node) => $getFormat(node).name === name));
  };
  const run = ($change: () => void) => editor.update($change, { discrete: true });
  /** Each stack's names, the one on top first. */
  const stacks = () =>
    editor.read(() => {
      const { front, text, behind } = $layers();
      return [front, text, behind]
        .map((nodes) => nodes.map((node) => $getFormat(node).name).join(""))
        .join("|");
    });
  const groups = () =>
    editor.read(() => $named("abcdef").map((node) => $getFormat(node).group?.id ?? null));
  return {
    editor,
    $named,
    run,
    stacks,
    groups,
    move: (names: string, to: Omit<LayerPlace, "before"> & { before?: string }) =>
      run(() =>
        $moveLayers(editor, $named(names), {
          ...to,
          before: to.before ? $named(to.before)[0].getKey() : null,
        })
      ),
  };
};

describe("layers", () => {
  beforeEach(() => {
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (
      this: HTMLElement
    ) {
      const x = Number.parseFloat(this.style.getPropertyValue("--wrap-x"));
      return Number.isNaN(x) ? new DOMRect(0, 0, 0, 0) : new DOMRect(x, 0, 50, 50);
    });
  });
  afterEach(() => vi.restoreAllMocks());

  it("puts the later over the earlier until one is given a place of its own", () => {
    const { stacks, move, editor, $named } = open({}, {}, {}, { wrap: null });
    expect(stacks()).toBe("cba|d|");

    move("a", { side: "front", before: "c", group: null });
    expect(stacks()).toBe("acb|d|");
    // Only the one moved was changed.
    expect(editor.read(() => $named("bc").map((node) => $getFormat(node).order))).toEqual([0, 0]);

    move("c", { side: "behind", group: null });
    expect(stacks()).toBe("ab|d|c");
    move("b", { side: "text", group: null });
    expect(stacks()).toBe("a|bd|c");
  });

  it("puts several past the one they are dropped on, one of them under it", () => {
    const { stacks, move } = open({}, {}, {}, {});
    move("db", { side: "front", before: "b", group: null });
    expect(stacks()).toBe("cdba||");
  });

  it("goes to a line of its own with its distances, and back to an edge", () => {
    const { $named, run, editor } = open({ wrap: { mode: "right", distT: 5 } });
    const root = editor.getRootElement() as HTMLElement;
    root.style.padding = "0px";
    document.body.append(root);
    const wrap = () => editor.read(() => $getFormat($named("a")[0]).wrap);
    run(() => $wrapAs(editor, $named("a"), "topAndBottom"));
    expect(wrap()).toEqual({ mode: "topAndBottom", x: 0, distT: 5 });
    run(() => $wrapAs(editor, $named("a"), "left"));
    expect(wrap()).toEqual({ mode: "left", distT: 5 });
    root.remove();
  });

  it("nudges several as far as the first at the edge can go", () => {
    const { editor, run, $named } = open({}, {}, {});
    run(() => $nudge($named("bc"), -15, 0));
    expect(editor.read(() => $named("abc").map((node) => $getFormat(node).wrap))).toMatchObject([
      { x: 0 },
      { x: 0 },
      { x: 10 },
    ]);
  });

  it("takes what is hidden of a group along with the rest", () => {
    const group = { id: "g", name: "" };
    const { editor, run, $named } = open({ group }, { group, hidden: true });
    const root = editor.getRootElement() as HTMLElement;
    root.className = "ContentEditable__root";
    root.style.padding = "0px";
    for (const block of root.children) (block as HTMLElement).style.padding = "0px";
    document.body.append(root);
    run(() => $putAt(editor, [{ node: $named("a")[0], left: 50, top: 0 }]));
    expect(editor.read(() => $layers().front.map((node) => $getFormat(node).wrap))).toMatchObject([
      { x: 60 },
      { x: 50 },
    ]);
    root.remove();
  });

  it("lines up and spaces evenly, a group as one, with each other or the page", () => {
    const at = (x: number) => ({ wrap: { mode: "front", x, y: 0 } });
    const group = { id: "g", name: "" };
    const { editor, run } = open(at(0), { ...at(60), group }, { ...at(100), group }, at(400), {
      ...at(450),
      locked: true,
    });
    const root = editor.getRootElement() as HTMLElement;
    root.className = "ContentEditable__root";
    root.style.padding = "0px";
    for (const block of root.children) (block as HTMLElement).style.padding = "0px";
    document.body.append(root);
    root.getBoundingClientRect = () => new DOMRect(0, 0, 600, 800);
    // Moving one can give it to another paragraph.
    const $all = (names: string) =>
      [...names].flatMap((name) =>
        $layers().front.filter((node) => $getFormat(node).name === name)
      );
    const xs = () =>
      editor.read(() =>
        $all("abcde").map((node) => {
          const { wrap } = $getFormat(node);
          return wrap && "x" in wrap ? wrap.x : null;
        })
      );
    const select = (names: string) =>
      run(() => $selectObjects($all(names).map((node) => node.getKey())));

    select("abcde");
    expect(editor.read(() => $canAlign())).toEqual({
      together: true,
      across: true,
      down: true,
      distribute: true,
    });
    // 450 wide, 190 of it filled: 130 between each.
    run(() => $distribute(editor, "across"));
    expect(xs()).toEqual([0, 180, 220, 400, 450]);
    run(() => $lineUp(editor, "right"));
    expect(xs()).toEqual([400, 360, 400, 400, 450]);
    run(() => $lineUp(editor, "center", true));
    expect(xs()).toEqual([275, 255, 295, 275, 450]);
    // One alone goes to the page.
    select("a");
    run(() => $lineUp(editor, "right"));
    expect(xs()).toEqual([550, 255, 295, 275, 450]);
    // Turned, by what is drawn of it: a square on its corner is wider.
    run(() => $setFormat($all("a")[0], { rotation: 45 }));
    run(() => $lineUp(editor, "right"));
    expect(xs()[0]).toBe(540);
    root.remove();
  });

  it("gives the whole stack places again once none is left between two", () => {
    const { stacks, move } = open({ order: 1 }, { order: 2 }, { order: 3 });
    move("a", { side: "front", before: "b", group: null });
    expect(stacks()).toBe("cab||");
  });

  it("brings what is selected forward by one, or to the front", () => {
    const { stacks, run, editor, $named } = open({}, {}, {}, { locked: true });
    const select = (names: string) => $selectObjects($named(names).map((node) => node.getKey()));
    run(() => {
      select("a");
      $arrange(editor, "forward");
    });
    expect(stacks()).toBe("dcab||");
    run(() => $arrange(editor, "front"));
    expect(stacks()).toBe("adcb||");
    run(() => {
      select("dc");
      $arrange(editor, "back");
    });
    expect(stacks()).toBe("adbc||");
  });

  it("groups what is selected, keeps it together and takes it apart", () => {
    const { stacks, groups, run, move, editor, $named } = open({}, {}, {}, {});
    run(() => $group(editor, $named("ac")));
    const [id] = groups();
    expect(id).toBeTruthy();
    expect(groups()).toEqual([id, null, id, null]);
    expect(stacks()).toBe("dcab||");

    // One dragged in joins it; a new layer over it does not.
    move("b", { side: "front", before: "a", group: id });
    expect(groups()).toEqual([id, id, id, null]);
    expect(stacks()).toBe("dcba||");

    // Moved whole, its parts stay in their order.
    move("abc", { side: "front", before: "d", group: null });
    expect(stacks()).toBe("cbad||");

    run(() => $wrapAs(editor, $named("a"), "behind"));
    expect(stacks()).toBe("d||cba");
    run(() => $ungroup($named("b")));
    expect(groups()).toEqual([null, null, null, null]);
  });
});
