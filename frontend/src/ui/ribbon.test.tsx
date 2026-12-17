import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { DropdownMenuItem } from "@/ui/dropdown-menu";
import type { Find } from "@/ui/find-bar";
import { Ribbon, RibbonField } from "@/ui/ribbon";

const FIND: Find = {
  query: "",
  setQuery: vi.fn(),
  replacement: "",
  setReplacement: vi.fn(),
  toggles: [],
  matchCount: 0,
  matchIndex: 0,
  step: vi.fn(),
  replace: vi.fn(),
  replaceAll: vi.fn(),
  replacing: false,
  setReplacing: vi.fn(),
  focusKey: 0,
  ask: vi.fn(),
};

describe("Ribbon", () => {
  it("draws the menus and tabs that have something in them", async () => {
    const user = userEvent.setup();
    render(
      <Ribbon
        find={FIND}
        menus={{ file: [null], view: <DropdownMenuItem>Ruler</DropdownMenuItem> }}
        tabs={[
          {
            id: "home",
            label: "Home",
            groups: [{ id: "font", label: "Font", node: <button type="button">Bold</button> }],
          },
          { id: "design", label: "Design", groups: [null, false] },
          {
            id: "tools",
            label: "Tools",
            groups: [{ id: "voice", label: "Voice", node: <button type="button">Dictate</button> }],
          },
        ]}
      />
    );

    expect(screen.getAllByRole("menuitem").map((title) => title.textContent)).toEqual(["View"]);
    expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual(["Home", "Tools"]);

    await user.click(screen.getByRole("tab", { name: "Tools" }));
    expect(screen.getByRole("button", { name: "Dictate" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Bold" })).toBeNull();
  });

  it("moves between the menus with the arrow keys once one is open", async () => {
    const user = userEvent.setup();
    render(
      <Ribbon
        find={FIND}
        menus={{
          file: <DropdownMenuItem>Import…</DropdownMenuItem>,
          view: <DropdownMenuItem>Ruler</DropdownMenuItem>,
        }}
        tabs={[]}
      />
    );

    await user.click(screen.getByRole("menuitem", { name: "File" }));
    expect(await screen.findByRole("menuitem", { name: "Import…" })).toBeInTheDocument();

    await user.keyboard("{ArrowDown}{ArrowRight}");
    expect(await screen.findByRole("menuitem", { name: "Ruler" })).toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: "Import…" })).toBeNull();

    // Round from the last menu to the first.
    await user.keyboard("{ArrowRight}");
    expect(await screen.findByRole("menuitem", { name: "Import…" })).toBeInTheDocument();
  });
});

describe("RibbonField", () => {
  it("takes a measure typed, and steps to the next whole step", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(
      <RibbonField
        icon={null}
        label="Left"
        name="Left indent"
        value={0.3}
        format={(value) => `${value}″`}
        step={0.25}
        max={5}
        onChange={onChange}
      />
    );

    const box = screen.getByRole("textbox", { name: "Left indent" });
    await user.clear(box);
    await user.type(box, "0,75{Enter}");
    expect(onChange).toHaveBeenLastCalledWith(0.75);

    await user.click(screen.getByRole("button", { name: "Left indent: more" }));
    expect(onChange).toHaveBeenLastCalledWith(0.5);

    await user.clear(box);
    await user.type(box, "99{Enter}");
    expect(onChange).toHaveBeenLastCalledWith(5);
  });
});
