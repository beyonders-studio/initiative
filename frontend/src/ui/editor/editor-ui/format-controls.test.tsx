import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import {
  type FormatChange,
  FormatPanel,
  type Formatted,
  OutlinePopover,
} from "@/ui/editor/editor-ui/format-controls";
import { readFormat } from "@/ui/editor/nodes/format-state";
import type { EditorAction } from "@/ui/editor/plugins/toolbar/toolbar-actions";

const FORMAT = readFormat({ outline: "#123456" });

describe("the outline popover", () => {
  it("changes the outline's weight and dashes, each drawn as its line", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(<OutlinePopover label="Shape outline" format={FORMAT} onChange={onChange} />);

    await user.click(screen.getByRole("button", { name: "Shape outline" }));
    const weight = await screen.findByRole("radiogroup", { name: "Weight" });
    await user.click(within(weight).getByRole("radio", { name: "3 pt" }));
    const dashes = screen.getByRole("radiogroup", { name: "Dashes" });
    await user.click(within(dashes).getByRole("radio", { name: "Dash dot" }));

    expect(onChange.mock.calls).toEqual([[{ outlineWidth: 4 }], [{ dash: "dash-dot" }]]);
  });
});

const OBJECT = { ...FORMAT, lockAspect: true, width: 96, height: 48, fill: "", shape: "rect" };

const renderPanel = (
  about: Partial<Formatted>,
  {
    onChange = () => undefined,
    onLineUp = () => undefined,
    wraps = [],
  }: {
    onChange?: FormatChange;
    onLineUp?: (edge: string) => void;
    wraps?: EditorAction[];
  }
) =>
  render(
    <FormatPanel
      about={{
        format: OBJECT,
        varies: [],
        count: 1,
        outlined: false,
        filled: true,
        lines: false,
        pictures: false,
        place: null,
        together: false,
        sample: () => null,
        ...about,
      }}
      wraps={wraps}
      arrange={[]}
      onLineUp={onLineUp}
      onChange={onChange}
    />
  );

describe("the Format panel", () => {
  it("keeps proportions, turns, flips, shadows and names what it formats", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    renderPanel({}, { onChange });

    // In inches: the page's 16 px text is 11 pt.
    const width = screen.getByRole("spinbutton", { name: "Width" });
    await user.clear(width);
    await user.type(width, "2{Enter}");
    const rotation = screen.getByRole("spinbutton", { name: "Rotation" });
    await user.clear(rotation);
    await user.type(rotation, "-90{Enter}");
    await user.click(screen.getByRole("button", { name: "Turn a quarter right" }));
    await user.click(screen.getByRole("button", { name: "Flip horizontal" }));
    await user.click(screen.getByRole("radio", { name: "Shadow" }));
    await user.type(screen.getByRole("textbox", { name: "Alt text" }), "A star");
    await user.tab();

    expect(onChange.mock.calls).toEqual([
      [{ width: expect.closeTo(209.45, 1), height: expect.closeTo(104.73, 1) }],
      [{ rotation: 270 }],
      [{ rotation: 90 }],
      [{ flipHorizontal: true }],
      [{ shadow: true }],
      [{ altText: "A star" }],
    ]);
    expect(screen.getByRole("slider", { name: "Transparency" })).toHaveAttribute(
      "aria-valuenow",
      "0"
    );
  });

  it("places one behind the text, and lines several up instead", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    const onLineUp = vi.fn();
    const wrap = { mode: "behind" as const, x: 96, y: -4 };
    const place = { ...OBJECT, wrap };
    const { unmount } = renderPanel({ format: place, place: wrap }, { onChange, onLineUp });

    const fromLine = screen.getByRole("spinbutton", { name: "From the line" });
    await user.clear(fromLine);
    await user.type(fromLine, "-20000{Enter}");
    expect(onChange.mock.calls).toEqual([[{ wrap: { ...wrap, y: -10_000 } }]]);
    await user.click(screen.getByRole("button", { name: "Center of the page" }));
    unmount();

    renderPanel({ count: 2, together: true }, { onLineUp });
    expect(screen.queryByRole("spinbutton", { name: "Width" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Line up top edges" }));
    expect(onLineUp.mock.calls).toEqual([["center"], ["top"]]);
  });

  it("sets how far the text is, on the sides it is on", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    const set = async (name: string, value: string) => {
      const box = screen.getByRole("spinbutton", { name });
      await user.clear(box);
      await user.type(box, `${value}{Enter}`);
    };
    const left = { mode: "left" as const, distB: 4 };
    const { unmount } = renderPanel({ format: { ...OBJECT, wrap: left } }, { onChange });
    expect(screen.queryByRole("spinbutton", { name: "To its left" })).toBeNull();
    await set("To its right", "0.5");
    await set("Above it", "90");
    unmount();

    const own = { mode: "topAndBottom" as const, x: 10 };
    renderPanel({ format: { ...OBJECT, wrap: own }, place: own }, { onChange });
    expect(screen.queryByRole("spinbutton", { name: "To its right" })).toBeNull();
    expect(screen.queryByRole("spinbutton", { name: "From the line" })).toBeNull();
    await set("From the left", "0");

    expect(onChange.mock.calls).toEqual([
      [{ wrap: { ...left, distL: 52, distR: 52 } }],
      [{ wrap: { ...left, distT: 400 } }],
      [{ wrap: { ...own, x: 0 } }],
    ]);
  });

  it("sets what several have different, to the first's too", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    renderPanel({ count: 2, outlined: true, varies: ["shadow", "dash"] }, { onChange });

    await user.click(screen.getByRole("radio", { name: "No shadow" }));
    await user.click(screen.getByRole("radio", { name: "Solid" }));

    expect(onChange.mock.calls).toEqual([[{ shadow: false }], [{ dash: "solid" }]]);
  });
});
