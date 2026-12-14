import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import type { SerializedEditorState } from "lexical";
import { describe, expect, it } from "vitest";

import { renderPage } from "@/__tests__/helpers/render";
import { Editor } from "@/components/editor/editor";

const widget = {
  type: "widget",
  version: 1,
  text: "Open tasks",
  widget: { id: "tally", type: "stat", title: "Open tasks", binding: { source: "query", sql: "" } },
};

const page = {
  root: { type: "root", version: 1, direction: null, format: "", indent: 0, children: [widget] },
};

describe("a widget in a document", () => {
  it("is selected by a click on it, but not by a click on its own buttons", async () => {
    renderPage(() => <Editor editorSerializedState={page as unknown as SerializedEditorState} />);

    const card = await screen.findByLabelText("Open tasks", {}, { timeout: 4000 });
    const block = card.closest("[data-widget-id]");
    const menu = screen.getByRole("button", { name: /Open tasks/ });

    // Once what the click did is committed and drawn.
    await act(async () => {
      fireEvent.click(menu);
    });
    expect(block).not.toHaveClass("ring-2");

    fireEvent.click(card);
    await waitFor(() => expect(block).toHaveClass("ring-2"));
  });
});
