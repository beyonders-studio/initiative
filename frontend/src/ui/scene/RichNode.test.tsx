import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import RichNode from "./RichNode";
import { parseRichDoc } from "./richDoc";

describe("RichNode", () => {
  it("draws nothing for a doc the scene check passes but the editor can't read", () => {
    // A callout's variant is a word; the scene check keeps any plain value.
    const doc = parseRichDoc({
      root: { children: [{ type: "callout", variant: 1, children: [] }] },
    });
    expect(doc.root.children).toHaveLength(1);
    const { container } = render(<RichNode node={{ kind: "rich", doc }} />);
    expect(container).toBeEmptyDOMElement();
  });
});
