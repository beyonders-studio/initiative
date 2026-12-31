import { fireEvent, render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { NORMAL_MARGINS } from "@/ui/editor/extensions/page-setup-extension";
import type { HeaderFooterEditing } from "@/ui/editor/header-footer";
import { pullGuide } from "@/ui/editor/page-guides";
import { type PageView, Ruler, takesRuler } from "@/ui/editor/page-view";
import { PX_PER_TWIP } from "@/ui/lib/length";

vi.mock("@/ui/editor/page-guides", () => ({ pullGuide: vi.fn() }));

afterEach(() => vi.clearAllMocks());

const viewOf = (change: Partial<PageView>) =>
  ({
    layout: "web",
    source: false,
    narrow: false,
    margins: NORMAL_MARGINS,
    scale: 1,
    ...change,
  }) as PageView;

describe("the ruler over the text", () => {
  it("is for a page and for Web layout, where there is the width", () => {
    expect(takesRuler(viewOf({ layout: "page" }))).toBe(true);
    expect(takesRuler(viewOf({}))).toBe(true);
    expect(takesRuler(viewOf({ layout: "read" }))).toBe(false);
    expect(takesRuler(viewOf({ source: true }))).toBe(false);
    expect(takesRuler(viewOf({ narrow: true }))).toBe(false);
  });

  it.each([
    ["page", NORMAL_MARGINS.left * PX_PER_TWIP, 1],
    ["web", 0, 0],
  ] as const)("on %s counts from %i px and pulls %i guides", (layout, start, pulled) => {
    const headers = { enabled: true } as HeaderFooterEditing;
    const { container } = render(
      <Ruler view={viewOf({ layout })} sheet={document.createElement("div")} headers={headers} />
    );
    expect(container.querySelectorAll("rect")[1]).toHaveAttribute("x", String(start));
    fireEvent.pointerDown(container.firstElementChild as Element);
    expect(pullGuide).toHaveBeenCalledTimes(pulled);
  });
});
