import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { host, setBrand } from "@/ui/host";
import { BUILT_IN_THEMES, FileThemeProvider } from "@/ui/theme";

import { ColorPickerPopover } from "./color-picker-popover";

/**
 * A caller that previews as you pick — it moves its own state from `onChange`,
 * so the picker's `value` catches up with the draft while the popover is still
 * open, and only writes the colour down when the popover closes. The community
 * banner's fill is one of these.
 */
const LivePreview = ({ initial = "#000000" }: { initial?: string }) => {
  const [color, setColor] = useState(initial);
  const [saved, setSaved] = useState<string[]>([]);
  return (
    <>
      <ColorPickerPopover
        value={color}
        onChange={setColor}
        onChangeComplete={(next) => setSaved((all) => [...all, next])}
        triggerLabel="Banner fill"
      />
      <output data-testid="saved">{saved.join(",")}</output>
    </>
  );
};

const openCustom = async (label = "Banner fill") => {
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: label }));
  await user.click(screen.getByRole("tab", { name: "Custom" }));
  return user;
};

const pickHex = async (hex: string) => {
  const user = await openCustom();
  const value = await screen.findByRole("textbox", { name: "Color value" });
  await user.clear(value);
  await user.type(value, hex);
  // The value box takes what was typed on blur, as it does for a real typist.
  await user.tab();
  return user;
};

const names = (group: string) =>
  within(screen.getByRole("radiogroup", { name: group }))
    .getAllByRole("radio")
    .map((radio) => radio.getAttribute("aria-label"));

afterEach(() => {
  setBrand(null);
  host.storage.setItem("initiative.recentColors", "[]");
});

describe("ColorPickerPopover", () => {
  it("commits a live-previewed colour when the popover closes", async () => {
    render(<LivePreview />);

    const user = await pickHex("#2A9D8F");
    await user.keyboard("{Escape}");

    expect(await screen.findByTestId("saved")).toHaveTextContent("#2A9D8F");
  });

  it("opens on black as black, not as red", async () => {
    // Black is 0,0,0 — a saturation and a lightness the picker used to read as
    // "unset" and replace with its defaults, which is red.
    render(<LivePreview />);

    await openCustom();

    expect(await screen.findByDisplayValue("#000000")).toBeInTheDocument();
    expect(screen.getByTestId("saved")).toHaveTextContent("");
  });

  it("reports nothing until the colour is changed", async () => {
    // A caller that previews live feeds each report back as the value, so a
    // report of its own value would go round again.
    const onChange = vi.fn();
    render(<ColorPickerPopover value="#000000" onChange={onChange} triggerLabel="Fill" />);

    await openCustom("Fill");
    await screen.findByDisplayValue("#000000");

    expect(onChange).not.toHaveBeenCalled();
  });

  it("takes transparency only where the caller asks", async () => {
    const { unmount } = render(
      <ColorPickerPopover value="#112233" triggerLabel="Fill colour">
        <button type="button">A</button>
      </ColorPickerPopover>
    );
    await openCustom("Fill colour");
    await screen.findByRole("slider", { name: "Hue" });
    expect(screen.queryByRole("slider", { name: "Opacity" })).not.toBeInTheDocument();
    unmount();

    render(<ColorPickerPopover value="#112233" triggerLabel="Highlight" alpha />);
    await openCustom("Highlight");
    expect(await screen.findByRole("slider", { name: "Opacity" })).toBeInTheDocument();
  });

  it("puts the cursor where the field paints the colour", async () => {
    // #FF8080 is half saturated at full brightness: halfway across the top.
    render(<ColorPickerPopover value="#FF8080" triggerLabel="Fill" />);

    await openCustom("Fill");
    await screen.findByDisplayValue("#FF8080");

    const cursor = document.querySelector(".cursor-crosshair > div") as HTMLElement;
    expect(Number.parseFloat(cursor.style.left)).toBeCloseTo(49.8, 0);
    expect(Number.parseFloat(cursor.style.top)).toBeCloseTo(0, 0);
  });

  it("commits nothing when the colour was left alone", async () => {
    render(<LivePreview />);

    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Banner fill" }));
    await user.keyboard("{Escape}");

    expect(screen.getByTestId("saved")).toHaveTextContent("");
  });

  it("fills two rows of eight: No color, the brand, then the most wanted presets", async () => {
    setBrand({
      colors: [
        { role: "primary", value: "#1f5f3f" },
        { role: "accent", value: "#c9a227" },
      ],
      fonts: [],
    });
    render(<LivePreview />);

    await userEvent.setup().click(screen.getByRole("button", { name: "Banner fill" }));

    const colors = names("Colors");
    expect(colors).toHaveLength(16);
    expect(colors.slice(0, 3)).toEqual(["No color", "Primary, #1F5F3F", "Accent, #C9A227"]);
    // The three the brand pushes out are the least wanted, lime, cyan and
    // rose; the rest show in rainbow order.
    expect(colors.slice(3)).toEqual([
      "Black and white",
      "Gray",
      "Brown",
      "Red",
      "Orange",
      "Amber",
      "Yellow",
      "Green",
      "Teal",
      "Blue",
      "Indigo",
      "Purple",
      "Pink",
    ]);
  });

  it("keeps a preset as its name and a brand color as its hex", async () => {
    setBrand({ colors: [{ role: "primary", value: "#1f5f3f" }], fonts: [] });
    render(<LivePreview />);
    const user = userEvent.setup();

    await user.click(screen.getByRole("button", { name: "Banner fill" }));
    await user.click(screen.getByRole("radio", { name: "Red" }));
    await user.click(screen.getByRole("button", { name: "Banner fill" }));
    await user.click(screen.getByRole("radio", { name: "Primary, #1F5F3F" }));
    await user.click(screen.getByRole("button", { name: "Banner fill" }));
    await user.click(screen.getByRole("radio", { name: "No color" }));

    expect(screen.getByTestId("saved")).toHaveTextContent("red,#1f5f3f,");
  });

  it("remembers one row of recent colors, the newest first", async () => {
    const kept = ["#111111", "#222222", "#333333", "#444444", "#555555", "#666666", "#777777"];
    host.storage.setItem("initiative.recentColors", JSON.stringify([...kept, "#888888"]));
    render(<LivePreview />);
    const user = userEvent.setup();

    await user.click(screen.getByRole("button", { name: "Banner fill" }));
    await user.click(screen.getByRole("radio", { name: "Teal" }));
    await user.click(screen.getByRole("button", { name: "Banner fill" }));

    const recent = names("Recent");
    expect(recent).toHaveLength(8);
    expect(recent[0]).toBe("Teal");
    expect(recent.at(-1)).toBe("#777777");
  });

  it("moves through the swatches with the arrow keys, choosing as it goes", async () => {
    const onChange = vi.fn();
    render(<ColorPickerPopover value="" onChange={onChange} triggerLabel="Fill" />);
    const user = userEvent.setup();

    await user.click(screen.getByRole("button", { name: "Fill" }));
    const none = screen.getByRole("radio", { name: "No color" });
    expect(none).toHaveAttribute("aria-checked", "true");
    none.focus();
    await user.keyboard("{ArrowRight}");

    expect(onChange).toHaveBeenLastCalledWith("contrast");
    expect(screen.getByRole("radio", { name: "Black and white" })).toHaveFocus();
  });

  it("lays a file theme out as Office does: ten colors, each over its five steps", async () => {
    const onChange = vi.fn();
    render(
      <FileThemeProvider theme={BUILT_IN_THEMES[0]} brandName="Brand">
        <ColorPickerPopover value="theme:primary" onChange={onChange} triggerLabel="Fill" />
      </FileThemeProvider>
    );
    const user = userEvent.setup();

    await user.click(screen.getByRole("button", { name: "Fill" }));
    const offered = names("Theme");
    expect(offered).toHaveLength(60);
    expect(offered.slice(0, 5)).toEqual(["Light 1", "Dark 1", "Light 2", "Dark 2", "Accent 1"]);
    screen.getByRole("radio", { name: "Accent 1" }).focus();
    await user.keyboard("{ArrowDown}");

    expect(onChange).toHaveBeenLastCalledWith("theme:primary-lighter-80");
    expect(screen.getByRole("radio", { name: "Accent 1, lighter 80%" })).toHaveFocus();
  });
});
