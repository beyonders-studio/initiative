import { useExtensionDependency } from "@lexical/react/useExtensionComponent";
import { act, screen } from "@testing-library/react";
import type { SerializedEditorState } from "lexical";
import { useEffect } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { renderPage } from "@/__tests__/helpers/render";
import { Editor } from "@/ui/editor/editor";
import { LayersExtension } from "@/ui/editor/extensions/layers-extension";

const DOCUMENT = {
  root: {
    type: "root",
    version: 1,
    direction: null,
    format: "",
    indent: 0,
    children: [{ type: "paragraph", version: 1, children: [] }],
  },
} as unknown as SerializedEditorState;

/** Opens the panel on its Layers tab. */
function OpenLayers() {
  const { panel } = useExtensionDependency(LayersExtension).output;
  useEffect(() => {
    panel.value = "layers";
  }, [panel]);
  return null;
}

/** The text column: what the page view measures. */
const columnOf = (element: Element) =>
  element instanceof HTMLElement && element.style.getPropertyValue("--handle-left") !== "";

/**
 * A screen where the row the text and the panel share is 860px: wide enough
 * for the panel beside the text, which then leaves the text column under the
 * narrowest width. Every observer is told the sizes as they stand.
 */
const layOut = () => {
  const observers: { callback: ResizeObserverCallback; observed: Element[] }[] = [];
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observed: Element[] = [];
      constructor(public callback: ResizeObserverCallback) {
        observers.push(this);
      }
      observe(element: Element) {
        this.observed.push(element);
      }
      unobserve() {}
      disconnect() {
        this.observed = [];
      }
    }
  );
  const widthOf = (element: Element) => {
    const column = [...element.children].find(columnOf);
    if (column) return 860;
    if (columnOf(element)) {
      const docked = element.parentElement?.querySelector(":scope > aside");
      return docked ? 860 - 288 - 48 : 860 - 48;
    }
    return 0;
  };
  return () =>
    act(() => {
      for (const observer of observers) {
        for (const element of observer.observed) {
          observer.callback(
            [{ target: element, contentRect: { width: widthOf(element) } } as ResizeObserverEntry],
            observer as unknown as ResizeObserver
          );
        }
      }
    });
};

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("the layers and format panel", () => {
  it("stays beside the page when docking it narrows the text", async () => {
    const measure = layOut();
    renderPage(() => <Editor editorSerializedState={DOCUMENT} plugins={() => <OpenLayers />} />);
    await screen.findByRole("tab", { name: "Layers" });

    // Each round reads the sizes the last one left: a panel placed by the
    // width it takes away from the text went back and forth on every one.
    for (let round = 0; round < 4; round++) {
      measure();
      expect(screen.getByRole("complementary", { name: "Layers and format" })).toBeInTheDocument();
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    }
  });
});
