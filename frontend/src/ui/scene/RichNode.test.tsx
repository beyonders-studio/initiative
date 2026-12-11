import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import RichNode from "./RichNode";
import { parseRichDoc } from "./richDoc";

const words = (text: string) => ({
  type: "paragraph",
  version: 1,
  format: "",
  indent: 0,
  direction: null,
  children: [{ type: "text", version: 1, text, format: 0, detail: 0, mode: "normal", style: "" }],
});

describe("RichNode", () => {
  it("keeps a shape's words as the paragraphs of text its editor holds", () => {
    // A heading and a link, which a shape's editor has none of, keep their words.
    const heading = {
      type: "heading",
      tag: "h2",
      children: [
        { type: "link", url: "https://example.com", children: words("Linked").children },
        { type: "linebreak", version: 1 },
        ...words("Below").children,
      ],
    };
    const doc = parseRichDoc({
      root: {
        children: [
          {
            ...words(""),
            children: [
              {
                type: "shape",
                shape: "star5",
                textBody: {
                  editorState: {
                    root: { children: [words("Inside"), { type: "youtube" }, heading] },
                  },
                },
              },
            ],
          },
        ],
      },
    });
    const shape = (doc.root.children as Array<{ children: Array<Record<string, unknown>> }>)[0]
      .children[0];

    expect(shape.textBody).toMatchObject({
      editorState: {
        root: {
          children: [
            { type: "paragraph", children: [{ type: "text", text: "Inside" }] },
            {
              type: "paragraph",
              children: [
                { type: "text", text: "Linked" },
                { type: "linebreak" },
                { type: "text", text: "Below" },
              ],
            },
          ],
        },
      },
    });
  });

  it("draws a doc up to a node the editor can't read, and not that node", async () => {
    // The scene check keeps any plain value, so a callout's variant may not
    // be a word; the editor reports the node and leaves it out.
    const report = vi.spyOn(console, "error").mockImplementation(() => {});
    const doc = parseRichDoc({
      root: { children: [words("Before"), { type: "callout", variant: 1, children: [] }] },
    });
    expect(doc.root.children).toHaveLength(2);

    const { container } = render(<RichNode node={{ kind: "rich", doc }} />);

    expect(await screen.findByText("Before")).toBeInTheDocument();
    expect(container.querySelector("[data-callout]")).toBeNull();
    report.mockRestore();
  });
});
