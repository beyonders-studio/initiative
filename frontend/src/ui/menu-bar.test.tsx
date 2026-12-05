import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { DropdownMenuItem } from "@/ui/dropdown-menu";
import { MenuBar } from "@/ui/menu-bar";

describe("MenuBar", () => {
  it("draws the menus that have entries, in a word processor's order", () => {
    render(
      <MenuBar
        menus={{
          tools: [<DropdownMenuItem key="dictate">Dictate</DropdownMenuItem>],
          edit: [false, null],
          file: [null, <DropdownMenuItem key="import">Import…</DropdownMenuItem>],
        }}
      />
    );

    expect(screen.getAllByRole("menuitem").map((title) => title.textContent)).toEqual([
      "File",
      "Tools",
    ]);
  });

  it("moves to the next menu with the arrow keys once one is open", async () => {
    const user = userEvent.setup();
    render(
      <MenuBar
        menus={{
          file: [<DropdownMenuItem key="import">Import…</DropdownMenuItem>],
          view: [<DropdownMenuItem key="outline">Show contents</DropdownMenuItem>],
        }}
      />
    );

    await user.click(screen.getByRole("menuitem", { name: "File" }));
    expect(await screen.findByRole("menuitem", { name: "Import…" })).toBeInTheDocument();

    await user.keyboard("{ArrowDown}{ArrowRight}");
    expect(await screen.findByRole("menuitem", { name: "Show contents" })).toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: "Import…" })).toBeNull();

    // Round from the last menu to the first.
    await user.keyboard("{ArrowRight}");
    expect(await screen.findByRole("menuitem", { name: "Import…" })).toBeInTheDocument();
  });
});
