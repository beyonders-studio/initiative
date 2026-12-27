import { drawingShapeCatalog } from "@quirekit/drawing-geometry";
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import i18n from "i18next";
import { describe, expect, it, vi } from "vitest";

import { layOutVirtualList } from "@/__tests__/helpers/layOutVirtualList";
import { ShapeGallery } from "@/ui/shape-gallery";

import deUi from "../../public/locales/de/ui.json";
import ui from "../../public/locales/en/ui.json";

describe("the shape gallery", () => {
  layOutVirtualList((element) => element.getAttribute("role") === "listbox", {
    height: 256,
    rowHeight: 28,
  });

  it("names every group and shape it shows", () => {
    const { groups, names } = ui.presetShapes;
    for (const { id, items } of drawingShapeCatalog) {
      expect(groups).toHaveProperty(id);
      for (const [shape] of items) expect(names).toHaveProperty(shape);
    }
  });

  it("finds a shape by its name in the reader's language", async () => {
    const user = userEvent.setup();
    i18n.addResourceBundle("de", "ui", deUi);
    await act(() => i18n.changeLanguage("de"));
    try {
      render(<ShapeGallery value={null} onPick={vi.fn()} withOpen />);
      await user.type(screen.getByRole("textbox", { name: "Form suchen" }), "Herz");

      expect(screen.getByRole("option", { name: "Herz" })).toBeInTheDocument();
      expect(screen.queryByRole("option", { name: "Stern: 5 Zacken" })).toBeNull();
      await user.type(screen.getByRole("textbox"), "qqq");
      expect(screen.getByText("Keine Form passt zu Ihrer Suche.")).toBeInTheDocument();
    } finally {
      await act(() => i18n.changeLanguage("en"));
    }
  });

  it("puts the shape picked last at the head of Recent", async () => {
    const user = userEvent.setup();
    const onPick = vi.fn();
    const first = render(<ShapeGallery value={null} onPick={onPick} />);
    await user.click(screen.getByRole("option", { name: "Cloud" }));
    first.unmount();
    const second = render(<ShapeGallery value={null} onPick={onPick} />);
    await user.click(screen.getByRole("option", { name: "Heart" }));
    second.unmount();

    render(<ShapeGallery value={null} onPick={onPick} />);
    const recent = within(screen.getByRole("group", { name: "Recent" })).getAllByRole("button");
    expect(recent.map((button) => button.getAttribute("aria-label"))).toEqual(["Heart", "Cloud"]);
    expect(onPick).toHaveBeenLastCalledWith("heart");
    // Searched, it shows matches alone, so ArrowDown reaches one.
    await user.type(screen.getByRole("textbox"), "Cloud");
    expect(screen.queryByRole("group", { name: "Recent" })).toBeNull();
  });
});
