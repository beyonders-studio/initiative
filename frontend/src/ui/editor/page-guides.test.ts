import { fireEvent } from "@testing-library/react";
import { createEditor } from "lexical";
import type { PointerEvent } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { $getPageSetup, PAPERS, type PageGuide } from "@/ui/editor/extensions/page-setup-extension";
import type { HeaderFooterEditing } from "@/ui/editor/header-footer";
import { pullGuide } from "@/ui/editor/page-guides";
import type { PageView } from "@/ui/editor/page-view";

afterEach(() => document.body.replaceChildren());

describe("a guide", () => {
  it("is pulled out of a ruler onto a page, moved, and taken away off the pages", () => {
    // Two Letter pages at half size, one under the other.
    const sheet = document.createElement("div");
    for (const top of [0, 540]) {
      const page = document.createElement("div");
      page.dataset.pageSheet = "";
      page.getBoundingClientRect = () => new DOMRect(100, top, 408, 528);
      sheet.append(page);
    }
    const editor = createEditor();
    const view = { size: PAPERS.letter, show: vi.fn() } as unknown as PageView;
    const headers = {
      onPages: ($write) => editor.update($write, { discrete: true }),
    } as HeaderFooterEditing;
    const guides = () => editor.read(() => $getPageSetup().guides);
    const pull = (x: number, y: number, moved?: PageGuide) => {
      const down = { button: 0, clientX: 0, clientY: 0, currentTarget: sheet, preventDefault() {} };
      pullGuide(down as unknown as PointerEvent<HTMLElement>, "horz", sheet, view, headers, moved);
      fireEvent.pointerMove(document, { clientX: x, clientY: y });
      fireEvent.pointerUp(document, { clientX: x, clientY: y });
      expect(document.querySelector("[data-snap-mark]")).toBeNull();
    };

    // An inch, 48 px here, down the second page.
    pull(200, 588);
    expect(guides()).toEqual([{ orient: "horz", pos: 1440, page: 1 }]);
    // Let go off the pages, a new one goes nowhere.
    pull(20, 100);
    expect(guides()).toHaveLength(1);

    pull(200, 96, guides()[0]);
    expect(guides()).toEqual([{ orient: "horz", pos: 2880, page: 0 }]);
    pull(20, 96, guides()[0]);
    expect(guides()).toEqual([]);
  });
});
