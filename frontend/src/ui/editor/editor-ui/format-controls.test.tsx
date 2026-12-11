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
});
