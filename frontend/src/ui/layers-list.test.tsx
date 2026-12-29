import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { dropAt, type LayerRow, type LayerSide, LayersList } from "@/ui/layers-list";

const layer = (id: string) => ({
  id,
  name: `Layer ${id}`,
  drawing: null,
  hidden: false,
  locked: false,
});

const row = (id: string, side: LayerSide, group: string | null = null): LayerRow => ({
  id,
  side,
  item: id === "text" ? null : layer(id),
  group,
});

const GROUP = { id: "g", name: "Badge", parts: [layer("b"), layer("c")] };

/** a, then the group g of b and c, the text with d in it, and e behind. */
const ROWS: LayerRow[] = [
  row("a", "front"),
  { id: "g", side: "front", item: GROUP, group: null },
  row("b", "front", "g"),
  row("c", "front", "g"),
  row("text", "text"),
  row("d", "text"),
  row("e", "behind"),
];

describe("where a layer is let go", () => {
  it.each([
    ["between two parts of a group, it joins", "a", "b", 0, "front", "c", "g"],
    ["under the last part, it stays out", "a", "c", 0, "front", null, null],
    ["under the last part and to the right, it joins", "a", "c", 30, "front", null, "g"],
    ["a part to the left, it leaves", "c", "c", -30, "front", null, null],
    ["over the group, it goes over its first part", "e", "g", 0, "front", "b", null],
    ["behind the text", "a", "e", 0, "behind", null, null],
    ["right under Text, it is in the text", "a", "text", 0, "text", null, null],
    ["a group whole, never in another", "g", "a", 0, "front", "a", null],
  ] as const)("%s", (_, active, over, across, side, before, group) => {
    expect(dropAt(ROWS, active, over, across)).toEqual({ side, before, group });
  });
});

describe("the list of layers", () => {
  it("selects, names, hides and locks, a group by its parts", async () => {
    const user = userEvent.setup();
    const [onSelect, onRename, onHide, onLock] = [vi.fn(), vi.fn(), vi.fn(), vi.fn()];
    render(
      <LayersList
        front={[layer("a"), GROUP]}
        selected={["a"]}
        onSelect={onSelect}
        onMove={() => undefined}
        onRename={onRename}
        onHide={onHide}
        onLock={onLock}
      />
    );

    await user.keyboard("{Shift>}");
    await user.click(screen.getByRole("button", { name: "Badge" }));
    await user.keyboard("{/Shift}");
    expect(onSelect).toHaveBeenLastCalledWith(["a", "b", "c"]);
    await user.click(screen.getByRole("button", { name: "Hide Badge" }));
    expect(onHide).toHaveBeenLastCalledWith(["b", "c"], true);
    await user.click(screen.getByRole("button", { name: "Lock Layer a" }));
    expect(onLock).toHaveBeenLastCalledWith(["a"], true);

    await user.dblClick(screen.getByRole("button", { name: "Badge" }));
    const name = screen.getByRole("textbox", { name: "Name" });
    await user.clear(name);
    await user.type(name, "Logo{Enter}");
    expect(onRename).toHaveBeenLastCalledWith(GROUP, "Logo");

    await user.click(screen.getByRole("button", { name: "Parts of Badge" }));
    expect(screen.queryByRole("button", { name: "Layer b" })).toBeNull();
  });
});
