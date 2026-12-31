import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it } from "vitest";

import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/ui/dropdown-menu";

const Menu = ({ held }: { held?: boolean }) => {
  const [open, setOpen] = useState(false);
  return (
    <DropdownMenu {...(held ? { open, onOpenChange: setOpen } : {})}>
      <DropdownMenuTrigger>Paper size</DropdownMenuTrigger>
      <DropdownMenuContent>
        <DropdownMenuItem>Letter</DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
};

const press = (pointerType: string) =>
  fireEvent.pointerDown(screen.getByText("Paper size"), { button: 0, ctrlKey: false, pointerType });

describe("DropdownMenu", () => {
  it("opens as a mouse presses its trigger", () => {
    render(<Menu />);
    press("mouse");
    expect(screen.getByText("Letter")).toBeInTheDocument();
  });

  it.each([false, true])("opens on a finger's tap, not its press (held %s)", (held) => {
    render(<Menu held={held} />);
    press("touch");
    expect(screen.queryByText("Letter")).not.toBeInTheDocument();
    fireEvent.click(screen.getByText("Paper size"));
    expect(screen.getByText("Letter")).toBeInTheDocument();
  });

  it("stays shut when a finger's press turns into a scroll", () => {
    render(<Menu />);
    press("touch");
    // The browser sends no click after a press it scrolled with.
    fireEvent.pointerCancel(screen.getByText("Paper size"));
    expect(screen.queryByText("Letter")).not.toBeInTheDocument();
  });
});
