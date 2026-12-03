import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { FontSizePicker } from "@/ui/font-size-picker";

describe("FontSizePicker", () => {
  it("picks a size from the list, or takes one typed at its end", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(<FontSizePicker value={16} onChange={onChange} />);

    await user.click(screen.getByRole("button", { name: "Font size" }));
    // It opens on the size in use.
    expect(screen.getByRole("button", { name: "16" })).toHaveFocus();
    await user.click(screen.getByRole("button", { name: "24" }));
    expect(onChange).toHaveBeenLastCalledWith(24);

    await user.click(screen.getByRole("button", { name: "Font size" }));
    await user.type(screen.getByRole("textbox", { name: "Other size" }), "13{Enter}");
    expect(onChange).toHaveBeenLastCalledWith(13);

    await user.click(screen.getByRole("button", { name: "Font size" }));
    await user.type(screen.getByRole("textbox", { name: "Other size" }), "big{Enter}");
    expect(onChange).toHaveBeenCalledTimes(2);
  });
});
