import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import i18n from "i18next";
import { describe, expect, it, vi } from "vitest";

import { layOutVirtualList } from "@/__tests__/helpers/layOutVirtualList";
import { SymbolGallery } from "@/ui/symbol-gallery";

import deUi from "../../public/locales/de/ui.json";

describe("the symbol gallery", () => {
  layOutVirtualList((element) => element.getAttribute("role") === "listbox", {
    height: 256,
    rowHeight: 28,
  });

  it.each([
    ["its Unicode name", "greek small omega", "Greek Small Letter Omega"],
    ["the symbol itself", "≠", "Not Equal To"],
    ["its code", "U+25A1", "White Square"],
    ["another word for it", "tick", "Heavy Check Mark"],
  ])("finds a symbol by %s", async (_, query, name) => {
    const user = userEvent.setup();
    render(<SymbolGallery onPick={vi.fn()} />);
    await user.type(screen.getByRole("textbox"), query);

    expect(await screen.findByRole("option", { name })).toBeInTheDocument();
    expect(screen.queryByRole("option", { name: "Cent Sign" })).toBeNull();
  });

  it("finds a pasted symbol alone, though it is a word for others", async () => {
    const user = userEvent.setup();
    const onPick = vi.fn();
    render(<SymbolGallery onPick={onPick} />);
    await user.type(screen.getByRole("textbox"), "✓{Enter}");
    expect(onPick).toHaveBeenCalledWith("✓");
    expect(screen.getAllByRole("option")).toHaveLength(1);
  });

  it("names and finds a symbol in the reader's language", async () => {
    const user = userEvent.setup();
    i18n.addResourceBundle("de", "ui", deUi);
    await act(() => i18n.changeLanguage("de"));
    try {
      render(<SymbolGallery onPick={vi.fn()} />);
      await user.type(screen.getByRole("textbox"), "pfeil rechts");
      expect(
        await screen.findByRole("option", { name: "Nach rechts weisender Pfeil" })
      ).toBeInTheDocument();
    } finally {
      await act(() => i18n.changeLanguage("en"));
    }
  });

  it("moves by the arrow keys, showing the name and code, and keeps what was picked", async () => {
    const user = userEvent.setup();
    const onPick = vi.fn();
    const first = render(<SymbolGallery onPick={onPick} />);
    screen.getByRole("textbox").focus();
    await user.keyboard("{ArrowDown}{ArrowRight}{ArrowDown}");
    // One along from the first, and a row of ten down.
    expect(screen.getByText("Right Single Quotation Mark")).toBeInTheDocument();
    expect(screen.getByText("2019")).toBeInTheDocument();
    await user.keyboard("{Enter}");
    expect(onPick).toHaveBeenCalledWith("’");
    first.unmount();

    render(<SymbolGallery onPick={onPick} />);
    await waitFor(() =>
      expect(screen.getByRole("group", { name: "Recent" })).toHaveTextContent("’")
    );
  });

  it("jumps to a group, and marks the one shown", async () => {
    const user = userEvent.setup();
    render(<SymbolGallery onPick={vi.fn()} />);
    const jumpTo = (name: string) => screen.getByRole("button", { name });
    expect(jumpTo("Punctuation and bullets")).toHaveAttribute("aria-current", "true");

    await user.click(jumpTo("Arrows"));
    expect(await screen.findByRole("option", { name: "Rightwards Arrow" })).toBeInTheDocument();
    expect(jumpTo("Arrows")).toHaveAttribute("aria-current", "true");
    expect(jumpTo("Punctuation and bullets")).toHaveAttribute("aria-current", "false");
  });
});
