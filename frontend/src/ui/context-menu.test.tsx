import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { createPortal } from "react-dom";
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

describe("what keeps the platform's own menu", () => {
  /** A comment: its words with a link, and a reaction picker's search box,
   *  which a portal draws outside it. */
  const Comment = ({ onCard }: { onCard?: () => void }) => (
    <div onClick={onCard}>
      <ContextMenu>
        <ContextMenuTrigger>
          <div>
            <p data-written="">
              Words and <a href="https://example.com">the bakery's site</a>,{" "}
              <img alt="The new rye" src="/rye.png" />, for{" "}
              <ContextMenu>
                <ContextMenuTrigger asChild>
                  <a href="/u/priya">Priya</a>
                </ContextMenuTrigger>
                <ContextMenuContent>
                  <DropdownMenuItem>Message</DropdownMenuItem>
                </ContextMenuContent>
              </ContextMenu>
            </p>
            {createPortal(<input aria-label="Search emoji" />, document.body)}
          </div>
        </ContextMenuTrigger>
        <ContextMenuContent>
          <DropdownMenuItem>Reply</DropdownMenuItem>
        </ContextMenuContent>
      </ContextMenu>
    </div>
  );

  it("leaves a written link and picture, selected words and a portal's field to the platform", () => {
    render(<Comment />);
    expect(fireEvent.contextMenu(screen.getByRole("link", { name: "the bakery's site" }))).toBe(
      true
    );
    expect(fireEvent.contextMenu(screen.getByRole("img", { name: "The new rye" }))).toBe(true);
    expect(fireEvent.contextMenu(screen.getByRole("textbox", { name: "Search emoji" }))).toBe(true);

    const words = screen.getByText(/Words and/);
    window.getSelection()?.selectAllChildren(words);
    expect(fireEvent.contextMenu(words)).toBe(true);
    window.getSelection()?.removeAllRanges();
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();

    expect(fireEvent.contextMenu(words)).toBe(false);
  });

  it("opens a written link's own menu, as a mention has", async () => {
    render(<Comment />);
    expect(fireEvent.contextMenu(screen.getByRole("link", { name: "Priya" }))).toBe(false);
    expect(screen.getAllByRole("menuitem").map((item) => item.textContent)).toEqual(["Message"]);
  });

  it("keeps a click in the menu from the card around it", async () => {
    const onCard = vi.fn();
    render(<Comment onCard={onCard} />);
    fireEvent.contextMenu(screen.getByText(/Words and/));
    await userEvent.click(await screen.findByRole("menuitem", { name: "Reply" }));
    expect(onCard).not.toHaveBeenCalled();
  });

  it("turns down a long press off any item without cancelling the touch", async () => {
    vi.useFakeTimers();
    try {
      render(
        <ContextMenuArea
          menu={() => (
            <ContextMenuContent>
              <DropdownMenuItem>Open</DropdownMenuItem>
            </ContextMenuContent>
          )}
        >
          <ul>
            <li data-menu-item="1">First</li>
            <li>Gap</li>
          </ul>
        </ContextMenuArea>
      );
      expect(fireEvent.pointerDown(screen.getByText("Gap"), { pointerType: "touch" })).toBe(true);
      await act(() => vi.advanceTimersByTimeAsync(800));
      expect(screen.queryByRole("menu")).not.toBeInTheDocument();

      fireEvent.pointerDown(screen.getByText("First"), { pointerType: "touch" });
      await act(() => vi.advanceTimersByTimeAsync(800));
      expect(screen.getByRole("menuitem", { name: "Open" })).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("opens only the innermost menu on a long press", async () => {
    vi.useFakeTimers();
    try {
      render(
        <ContextMenu>
          <ContextMenuTrigger asChild>
            <div>
              <ContextMenu>
                <ContextMenuTrigger asChild>
                  <button type="button">Card</button>
                </ContextMenuTrigger>
                <ContextMenuContent>
                  <DropdownMenuItem>Card's</DropdownMenuItem>
                </ContextMenuContent>
              </ContextMenu>
            </div>
          </ContextMenuTrigger>
          <ContextMenuContent>
            <DropdownMenuItem>List's</DropdownMenuItem>
          </ContextMenuContent>
        </ContextMenu>
      );
      fireEvent.pointerDown(screen.getByRole("button", { name: "Card" }), { pointerType: "touch" });
      await act(() => vi.advanceTimersByTimeAsync(800));
      expect(screen.getAllByRole("menuitem").map((item) => item.textContent)).toEqual(["Card's"]);
    } finally {
      vi.useRealTimers();
    }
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

  it("opens the menu around on a gap in a list inside it, as a table's rows are", async () => {
    render(
      <ContextMenuArea
        menu={() => null}
        emptySpace={
          <ContextMenuContent>
            <DropdownMenuItem>New</DropdownMenuItem>
          </ContextMenuContent>
        }
      >
        <div>
          <List />
        </div>
      </ContextMenuArea>
    );
    expect(fireEvent.contextMenu(screen.getByText("Gap"))).toBe(false);
    expect(await screen.findByRole("menuitem", { name: "New" })).toBeInTheDocument();
  });
});
