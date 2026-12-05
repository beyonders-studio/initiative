import { $getRoot, createEditor } from "lexical";
import { describe, expect, it } from "vitest";

import {
  $createWidgetNode,
  $isWidgetNode,
  $keepWidgetIdOwn,
  WidgetNode,
} from "@/components/editor/nodes/widget-node";
import type { PlacedWidget } from "@/lib/widgets/definition";

const tally: PlacedWidget = {
  id: "tally",
  type: "stat",
  title: "Open tasks",
  binding: { source: "query", sql: "SELECT count(*) AS n FROM tasks" },
};

describe("a widget in a document", () => {
  it("is read as its title and keeps the widget and height it was saved with", () => {
    const editor = createEditor({
      nodes: [WidgetNode],
      onError: (error) => {
        throw error;
      },
    });
    editor.update(() => $getRoot().append($createWidgetNode(tally), $createWidgetNode(tally, 6)), {
      discrete: true,
    });

    const saved = editor.getEditorState().toJSON();
    const [fits, sized] = saved.root.children as unknown[];
    expect(fits).toMatchObject({ type: "widget", widget: tally, text: "Open tasks" });
    expect(fits).not.toHaveProperty("rows");
    expect(sized).toMatchObject({ widget: tally, rows: 6 });
    const rows = editor.parseEditorState(saved).read(() =>
      $getRoot()
        .getChildren()
        .filter($isWidgetNode)
        .map((node) => node.__rows)
    );
    expect(rows).toEqual([undefined, 6]);
  });

  it("takes an id of its own when a copy is pasted beside it", () => {
    // Its id names what it reads from the body's saved widgets.
    const editor = createEditor({
      nodes: [WidgetNode],
      onError: (error) => {
        throw error;
      },
    });
    editor.registerNodeTransform(WidgetNode, $keepWidgetIdOwn);
    editor.update(() => $getRoot().append($createWidgetNode(tally)), { discrete: true });
    editor.update(() => $getRoot().append($createWidgetNode(tally)), { discrete: true });

    const ids = editor.getEditorState().read(() =>
      $getRoot()
        .getChildren()
        .filter($isWidgetNode)
        .map((node) => node.getWidget().id)
    );
    expect(ids).toHaveLength(2);
    expect(ids[0]).toBe("tally");
    expect(ids[1]).not.toBe("tally");
  });
});
