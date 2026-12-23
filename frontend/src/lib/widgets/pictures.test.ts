import { describe, expect, it } from "vitest";

import { pictureWidgets, scrolledPast, WIDGET_ID_ATTR } from "@/lib/widgets/pictures";

/** A part of a widget's copy, scrolling as `overflow` says, with its sizes. */
const part = (overflow: [string, string], sizes: Record<string, number>) => {
  const element = document.createElement("div");
  [element.style.overflowX, element.style.overflowY] = overflow;
  for (const [name, value] of Object.entries(sizes)) {
    Object.defineProperty(element, name, { value });
  }
  return element;
};

describe("scrolledPast", () => {
  it("measures what scrolls, by the most any part scrolls", () => {
    const copy = document.createElement("div");
    copy.append(
      // A board's row of columns, and two of its columns.
      part(["auto", "hidden"], { scrollWidth: 700, clientWidth: 600 }),
      part(["hidden", "auto"], { scrollHeight: 900, clientHeight: 400 }),
      part(["hidden", "auto"], { scrollHeight: 600, clientHeight: 400 }),
      // A clipped title runs past its box too, with nothing to scroll.
      part(["hidden", "hidden"], { scrollWidth: 900, clientWidth: 100 })
    );
    document.body.append(copy);
    expect(scrolledPast(copy)).toEqual({ across: 100, down: 500 });
    copy.remove();
  });
});

describe("pictureWidgets", () => {
  it("takes no picture of a table widget, which the server writes as a table", async () => {
    const block = document.createElement("div");
    block.setAttribute(WIDGET_ID_ATTR, "w1");
    document.body.append(block);
    const content = {
      root: { children: [{ type: "widget", widget: { id: "w1", type: "table" } }] },
    };
    await expect(pictureWidgets(1, content, "pdf")).resolves.toEqual({});
    block.remove();
  });
});
