import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { SerializedEditorState } from "lexical";
import { describe, expect, it } from "vitest";

import { renderPage } from "@/__tests__/helpers/render";
import { Editor } from "@/ui/editor/editor";

const STATE = {
  root: {
    type: "root",
    version: 1,
    direction: null,
    format: "",
    indent: 0,
    children: [
      {
        type: "paragraph",
        version: 1,
        direction: null,
        format: "",
        indent: 0,
        textFormat: 0,
        textStyle: "",
        children: [
          { type: "text", version: 1, detail: 0, format: 0, mode: "normal", style: "", text: "Hi" },
        ],
      },
    ],
  },
};

describe("the suggestion modes", () => {
  it("reads the document in Viewing with nothing on hand to change it", async () => {
    const user = userEvent.setup();
    renderPage(() => (
      <Editor
        editorSerializedState={STATE as unknown as SerializedEditorState}
        suggestions={{ by: 1, canSuggest: false }}
      />
    ));
    const content = await waitFor(() => {
      const element = document.querySelector<HTMLElement>("[contenteditable]");
      if (!element?.textContent?.includes("Hi")) throw new Error("the editor has not rendered");
      return element;
    });
    expect(screen.getByRole("button", { name: "Lock read-only mode" })).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Mode: Editing" }));
    await user.click(await screen.findByRole("menuitemradio", { name: /^Viewing/ }));

    await waitFor(() => expect(content).toHaveAttribute("contenteditable", "false"));
    expect(screen.queryByRole("button", { name: /read-only mode/ })).toBeNull();
  });
});
