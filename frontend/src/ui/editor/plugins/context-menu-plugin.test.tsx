import fs from "node:fs";
import path from "node:path";

import { fireEvent, screen, waitFor } from "@testing-library/react";
import type { SerializedEditorState } from "lexical";
import { afterEach, describe, expect, it, vi } from "vitest";

import { renderPage } from "@/__tests__/helpers/render";
// Smart chips are Initiative's, so a document holding one opens in its editor.
import { Editor as InitiativeEditor } from "@/components/editor/editor";
import { Editor } from "@/ui/editor/editor";

const platform = vi.hoisted(() => ({ android: false }));
vi.mock("@lexical/utils", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@lexical/utils")>()),
  get IS_ANDROID() {
    return platform.android;
  },
}));

// Read from the frontend folder rather than imported: the tests' CSS setting
// (`css: false`) empties every stylesheet import, `?raw` ones too.
const THEME_CSS = fs.readFileSync(
  path.join(process.cwd(), "src/ui/editor/themes/editor-theme.css"),
  "utf-8"
);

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

/** "Hi " followed by a smart chip, in one paragraph. */
const CHIP_STATE = {
  root: {
    ...STATE.root,
    children: [
      {
        ...STATE.root.children[0],
        children: [
          { ...STATE.root.children[0].children[0], text: "Hi " },
          { type: "smart-chip", version: 1, chipKind: "task:due", entityId: 1, text: "Friday" },
        ],
      },
    ],
  },
};

/** A shape alone in one paragraph. */
const SHAPE_STATE = {
  root: {
    ...STATE.root,
    children: [
      {
        ...STATE.root.children[0],
        children: [
          { type: "shape", version: 1, shape: "star5", width: 96, height: 96, fill: "red" },
        ],
      },
    ],
  },
};

/** The rule in the editor theme that lifts the menu's overlay, and its z-index. */
const overlayRule = (): { selector: string; zIndex: number } => {
  const match = THEME_CSS.match(/([^{}]*\.EditorContextMenu[^{}]*)\{([^}]*)\}/);
  if (!match) throw new Error("editor-theme.css has no rule for .EditorContextMenu");
  const zIndex = match[2].match(/z-index:\s*(\d+)/);
  if (!zIndex) throw new Error("the .EditorContextMenu rule sets no z-index");
  return { selector: match[1].trim(), zIndex: Number(zIndex[1]) };
};

describe("the editor's right-click menu", () => {
  afterEach(() => {
    platform.android = false;
  });

  // The menu opens inside a fixed, full-window overlay, which is its own
  // stacking context: the menu's z-index only orders it within the overlay, so
  // the overlay is what has to sit above the editor's sticky bars (z-10).
  it("lifts the overlay it opens in above the sticky bars", async () => {
    renderPage(() => <Editor editorSerializedState={STATE as unknown as SerializedEditorState} />);

    const content = await waitFor(() => {
      const element = document.querySelector<HTMLElement>("[contenteditable]");
      if (!element?.textContent?.includes("Hi")) throw new Error("the editor has not rendered");
      return element;
    });
    fireEvent.contextMenu(content.querySelector("span") ?? content);

    const menu = await waitFor(() => {
      const element = document.querySelector<HTMLElement>(".EditorContextMenu");
      if (!element) throw new Error("the menu did not open");
      return element;
    });
    const overlay = menu.parentElement;
    if (!overlay) throw new Error("the menu has no parent");

    expect(overlay.style.position).toBe("fixed");
    const rule = overlayRule();
    expect(overlay.matches(rule.selector)).toBe(true);
    expect(rule.zIndex).toBeGreaterThan(10);
  });

  it("keeps what a suggestion can carry while suggesting", async () => {
    renderPage(() => (
      <Editor
        editorSerializedState={STATE as unknown as SerializedEditorState}
        suggestions={{ by: 7, canSuggest: true, mode: "suggesting", onModeChange: vi.fn() }}
      />
    ));
    const content = await waitFor(() => {
      const element = document.querySelector<HTMLElement>("[contenteditable]");
      if (!element?.textContent?.includes("Hi")) throw new Error("the editor has not rendered");
      return element;
    });
    fireEvent.contextMenu(content.querySelector("span") ?? content);

    expect(await screen.findByRole("menuitem", { name: "Paste" })).toBeVisible();
    expect(screen.queryByRole("menuitem", { name: "Delete Node" })).toBeNull();
  });

  it("deletes the chip it was opened on", async () => {
    renderPage(() => (
      <InitiativeEditor editorSerializedState={CHIP_STATE as unknown as SerializedEditorState} />
    ));

    const chip = await waitFor(() => {
      const element = document.querySelector<HTMLElement>("[data-lexical-decorator]");
      if (!element) throw new Error("the chip has not rendered");
      return element;
    });
    fireEvent.contextMenu(chip);

    const deleteItem = await waitFor(() => {
      const item = Array.from(
        document.querySelectorAll<HTMLElement>(".EditorContextMenu [role=menuitem]")
      ).find((element) => element.textContent?.includes("Delete Node"));
      if (!item) throw new Error("the menu has no Delete Node item");
      return item;
    });
    fireEvent.click(deleteItem);

    await waitFor(() => {
      expect(document.querySelector("[data-lexical-decorator]")).toBeNull();
    });
    expect(document.querySelector("[contenteditable]")?.textContent).toContain("Hi");
  });

  it("opens the Format panel of the shape it was opened on at its alt text", async () => {
    renderPage(() => (
      <Editor editorSerializedState={SHAPE_STATE as unknown as SerializedEditorState} />
    ));

    const drawn = await waitFor(() => {
      const element = document.querySelector<HTMLElement>("[data-lexical-decorator] svg");
      if (!element) throw new Error("the shape has not rendered");
      return element;
    });
    fireEvent.contextMenu(drawn);
    fireEvent.click(await screen.findByRole("menuitem", { name: "Edit Alt Text" }));

    const altText = await screen.findByRole("textbox", { name: "Alt text" });
    await waitFor(() => expect(altText).toHaveFocus());
  });

  it("leaves text to Android's own menu, and still opens on a chip", async () => {
    platform.android = true;
    renderPage(() => (
      <InitiativeEditor editorSerializedState={CHIP_STATE as unknown as SerializedEditorState} />
    ));

    const chip = await waitFor(() => {
      const element = document.querySelector<HTMLElement>("[data-lexical-decorator]");
      if (!element) throw new Error("the chip has not rendered");
      return element;
    });
    // The editor marks it so, through a property jsdom keeps off the element.
    chip.setAttribute("contenteditable", "false");
    const text = document.querySelector<HTMLElement>("[data-lexical-text]");
    if (!text) throw new Error("the text has not rendered");

    // False when something prevented the event, which keeps the phone's menu shut.
    expect(fireEvent.contextMenu(text)).toBe(true);
    expect(document.querySelector(".EditorContextMenu")).toBeNull();

    expect(fireEvent.contextMenu(chip)).toBe(false);
    expect(await screen.findByRole("menuitem", { name: "Delete Node" })).toBeVisible();
  });
});
