import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  ContextMenu,
  ContextMenuArea,
  ContextMenuContent,
  ContextMenuTrigger,
} from "@/ui/context-menu";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuShortcut,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
  DropdownMenuTrigger,
} from "@/ui/dropdown-menu";
import { setHost } from "@/ui/host";

/** One menu's content, as a ⋯ button and a right click both show it. */
const Items = ({ onRename, onMove }: { onRename: () => void; onMove: () => void }) => (
  <>
    <DropdownMenuItem onSelect={onRename}>
      Rename
      <DropdownMenuShortcut>F2</DropdownMenuShortcut>
    </DropdownMenuItem>
    <DropdownMenuSub>
      <DropdownMenuSubTrigger>Move to</DropdownMenuSubTrigger>
      <DropdownMenuSubContent>
        <DropdownMenuItem onSelect={onMove}>Done</DropdownMenuItem>
      </DropdownMenuSubContent>
    </DropdownMenuSub>
  </>
);

describe("one menu's content in both menus", () => {
  afterEach(() => setHost({ haptic: undefined }));

  it("runs the dropdown's items from a right click, without the shortcut", async () => {
    const onRename = vi.fn();
    const onMove = vi.fn();
    render(
      <ContextMenu>
        <ContextMenuTrigger>Row</ContextMenuTrigger>
        <ContextMenuContent>
          <Items onRename={onRename} onMove={onMove} />
        </ContextMenuContent>
      </ContextMenu>
    );

    fireEvent.contextMenu(screen.getByText("Row"));
    const rename = await screen.findByRole("menuitem", { name: "Rename" });
    expect(screen.queryByText("F2")).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("menuitem", { name: "Move to" }));
    await userEvent.click(await screen.findByRole("menuitem", { name: "Done" }));
    expect(onMove).toHaveBeenCalledOnce();

    fireEvent.contextMenu(screen.getByText("Row"));
    await userEvent.click(await screen.findByRole("menuitem", { name: "Rename" }));
    expect(onRename).toHaveBeenCalledOnce();
    expect(rename).not.toBeInTheDocument();
  });

  it("keeps the shortcut in the ⋯ menu", async () => {
    render(
      <DropdownMenu>
        <DropdownMenuTrigger>More</DropdownMenuTrigger>
        <DropdownMenuContent>
          <Items onRename={() => {}} onMove={() => {}} />
        </DropdownMenuContent>
      </DropdownMenu>
    );

    await userEvent.click(screen.getByRole("button", { name: "More" }));
    expect(await screen.findByRole("menuitem", { name: /Rename/ })).toHaveTextContent("F2");
  });

  it("taps when it opens", async () => {
    const haptic = vi.fn();
    setHost({ haptic });
    render(
      <ContextMenu>
        <ContextMenuTrigger>Row</ContextMenuTrigger>
        <ContextMenuContent>
          <DropdownMenuItem>Rename</DropdownMenuItem>
        </ContextMenuContent>
      </ContextMenu>
    );

    fireEvent.contextMenu(screen.getByText("Row"));
    await screen.findByRole("menuitem", { name: "Rename" });
    expect(haptic).toHaveBeenCalledOnce();
  });
});

describe("one menu for a whole list", () => {
  const List = () => (
    <ContextMenuArea
      menu={(key) => (
        <ContextMenuContent>
          <DropdownMenuItem>Open {key}</DropdownMenuItem>
        </ContextMenuContent>
      )}
    >
      <ul>
        <li data-menu-item="1">First</li>
        <li data-menu-item="2">
          Second <input aria-label="Note" />
        </li>
        <li>Gap</li>
      </ul>
    </ContextMenuArea>
  );

  it("opens the menu of the item under the pointer", async () => {
    render(<List />);
    fireEvent.contextMenu(screen.getByText("Second"));
    expect(await screen.findByRole("menuitem", { name: "Open 2" })).toBeInTheDocument();
  });

  it("leaves a gap and a field to the platform's own menu", () => {
    render(<List />);
    expect(fireEvent.contextMenu(screen.getByText("Gap"))).toBe(true);
    expect(fireEvent.contextMenu(screen.getByRole("textbox", { name: "Note" }))).toBe(true);
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  });
});
