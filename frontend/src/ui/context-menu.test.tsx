import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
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

  it("gives way to a drag that takes the touch it was opened with", async () => {
    render(
      <ContextMenu>
        <ContextMenuTrigger>Card</ContextMenuTrigger>
        <ContextMenuContent>
          <DropdownMenuItem>Rename</DropdownMenuItem>
        </ContextMenuContent>
      </ContextMenu>
    );
    const card = screen.getByText("Card");
    // The open menu keeps the page from scrolling, which reads the touch.
    const finger = {
      touches: [{ clientX: 5, clientY: 5 }],
      changedTouches: [{ clientX: 5, clientY: 5 }],
    };
    fireEvent.contextMenu(card);
    await screen.findByRole("menuitem", { name: "Rename" });

    // A finger drifting over a list that doesn't drag keeps the menu.
    fireEvent.touchMove(card, finger);
    expect(screen.getByRole("menu")).toBeInTheDocument();

    // A drag stops the touch scrolling, as dnd-kit's sensor does.
    card.addEventListener("touchmove", (event) => event.preventDefault());
    fireEvent.touchMove(card, finger);
    await waitFor(() => expect(screen.queryByRole("menu")).not.toBeInTheDocument());
  });
});

describe("one menu for a whole list", () => {
  const List = ({ emptySpace }: { emptySpace?: ReactNode }) => (
    <ContextMenuArea
      menu={(key) => (
        <ContextMenuContent>
          <DropdownMenuItem>Open {key}</DropdownMenuItem>
        </ContextMenuContent>
      )}
      emptySpace={emptySpace}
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

  it("leaves an item with no menu to the platform, and opens the next one's", async () => {
    render(
      <ContextMenuArea
        menu={(key) =>
          key === "2" ? (
            <ContextMenuContent>
              <DropdownMenuItem>Open 2</DropdownMenuItem>
            </ContextMenuContent>
          ) : null
        }
      >
        <ul>
          <li data-menu-item="1">First</li>
          <li data-menu-item="2">Second</li>
        </ul>
      </ContextMenuArea>
    );
    expect(fireEvent.contextMenu(screen.getByText("First"))).toBe(true);
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();

    fireEvent.contextMenu(screen.getByText("Second"));
    expect(await screen.findByRole("menuitem", { name: "Open 2" })).toBeInTheDocument();
  });

  it("opens the list's own menu on a gap, and still leaves a field alone", async () => {
    render(
      <List
        emptySpace={
          <ContextMenuContent>
            <DropdownMenuItem>New</DropdownMenuItem>
          </ContextMenuContent>
        }
      />
    );
    expect(fireEvent.contextMenu(screen.getByRole("textbox", { name: "Note" }))).toBe(true);
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();

    expect(fireEvent.contextMenu(screen.getByText("Gap"))).toBe(false);
    expect(await screen.findByRole("menuitem", { name: "New" })).toBeInTheDocument();
  });
});
