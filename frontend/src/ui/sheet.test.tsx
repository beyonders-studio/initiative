import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Sheet, SheetContent, SheetTitle } from "./sheet";

describe("SheetContent", () => {
  it("draws inside its overlay when the sheet is modal", () => {
    render(
      <Sheet open>
        <SheetContent>
          <SheetTitle>Anything</SheetTitle>
        </SheetContent>
      </Sheet>
    );

    const content = screen.getByRole("dialog");
    expect(content.parentElement?.className).toContain("bg-black/50");
  });

  it("draws with no overlay when the sheet is not modal", () => {
    // Radix renders no overlay for a non-modal dialog, so content inside one
    // would never be drawn: the mobile sidebar opened to its backdrop alone.
    render(
      <Sheet open modal={false}>
        <SheetContent>
          <SheetTitle>Sidebar</SheetTitle>
        </SheetContent>
      </Sheet>
    );

    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(screen.getByText("Sidebar")).toBeInTheDocument();
  });

  it("starts a non-modal sheet below a title bar the page draws", () => {
    // A modal sheet's overlay starts below the bar; a docked one has none, and
    // drawn from the window's top its close button sat under the window's own.
    render(
      <Sheet open modal={false}>
        <SheetContent>
          <SheetTitle>Docked</SheetTitle>
        </SheetContent>
      </Sheet>
    );

    expect(screen.getByRole("dialog").className).toContain("top-app");
  });

  it("starts a modal sheet at the top of its overlay", () => {
    render(
      <Sheet open>
        <SheetContent>
          <SheetTitle>Anything</SheetTitle>
        </SheetContent>
      </Sheet>
    );

    const { className } = screen.getByRole("dialog");
    expect(className).toContain("top-0");
    expect(className).not.toContain("top-app");
  });
});
