import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { FormatPanel, OutlinePopover } from "@/ui/editor/editor-ui/format-controls";
import { readFormat } from "@/ui/editor/nodes/format-state";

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

describe("the Format panel", () => {
  it("keeps proportions, turns, flips, shadows and names what it formats", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(
      <FormatPanel
        open
        onOpenChange={() => undefined}
        format={{ ...FORMAT, lockAspect: true }}
        width={100}
        height={50}
        transparencyLabel="Fill transparency"
        canWrap
        onWrap={() => undefined}
        onChange={onChange}
      />
    );

    const width = screen.getByRole("spinbutton", { name: "Width" });
    await user.clear(width);
    await user.type(width, "200{Enter}");
    const rotation = screen.getByRole("spinbutton", { name: "Rotation" });
    expect(rotation).toHaveAccessibleDescription("°");
    await user.clear(rotation);
    await user.type(rotation, "-90{Enter}");
    await user.click(screen.getByRole("button", { name: "Flip horizontal" }));
    await user.click(screen.getByRole("switch", { name: "Shadow" }));
    await user.type(screen.getByRole("textbox", { name: "Alt text" }), "A star");
    await user.tab();

    expect(onChange.mock.calls).toEqual([
      [{ width: 200, height: 100 }],
      [{ rotation: 270 }],
      [{ flipHorizontal: true }],
      [{ shadow: true }],
      [{ altText: "A star" }],
    ]);
    expect(screen.getByRole("slider", { name: "Fill transparency" })).toHaveAttribute(
      "aria-valuenow",
      "0"
    );
  });

  it("lays text around it, and places one behind the text from its line", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    const onWrap = vi.fn();
    render(
      <FormatPanel
        open
        onOpenChange={() => undefined}
        format={{ ...FORMAT, wrap: { mode: "behind", x: 10, y: -4 } }}
        width={100}
        height={50}
        transparencyLabel="Fill transparency"
        canWrap
        onWrap={onWrap}
        onChange={onChange}
      />
    );

    const wrapping = screen.getByRole("radiogroup", { name: "Text wrapping" });
    expect(within(wrapping).getByRole("radio", { name: "Behind text" })).toBeChecked();
    await user.click(within(wrapping).getByRole("radio", { name: "Wrap text, on the left" }));
    const fromLine = screen.getByRole("spinbutton", { name: "From the line" });
    await user.clear(fromLine);
    await user.type(fromLine, "-20000{Enter}");

    expect(onWrap.mock.calls).toEqual([["left"]]);
    expect(onChange.mock.calls).toEqual([[{ wrap: { mode: "behind", x: 10, y: -10_000 } }]]);
  });

  it("keeps one that cannot wrap in line, saying why", () => {
    render(
      <FormatPanel
        open
        onOpenChange={() => undefined}
        format={FORMAT}
        width={100}
        height={50}
        transparencyLabel="Fill transparency"
        canWrap={false}
        onWrap={() => undefined}
        onChange={() => undefined}
      />
    );

    const wrapping = screen.getByRole("radiogroup", { name: "Text wrapping" });
    expect(wrapping).toHaveAccessibleDescription(/Text wraps only around/);
    for (const radio of within(wrapping).getAllByRole("radio")) expect(radio).toBeDisabled();
    expect(screen.queryByRole("spinbutton", { name: "From the left" })).toBeNull();
  });
});
