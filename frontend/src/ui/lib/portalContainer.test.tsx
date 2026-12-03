import { render, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Dialog, DialogContent, DialogTitle } from "@/ui/dialog";
import { Popover, PopoverContent, PopoverTrigger } from "@/ui/popover";

import { PortalContainer } from "./portalContainer";

describe("PortalContainer", () => {
  it("opens the kit's dialogs and popovers where it names", () => {
    const elsewhere = document.createElement("div");
    document.body.appendChild(elsewhere);
    render(
      <PortalContainer value={elsewhere}>
        <Dialog open>
          <DialogContent aria-describedby={undefined}>
            <DialogTitle>Settings</DialogTitle>
          </DialogContent>
        </Dialog>
        <Popover open>
          <PopoverTrigger>Open</PopoverTrigger>
          <PopoverContent>Choices</PopoverContent>
        </Popover>
      </PortalContainer>
    );
    expect(within(elsewhere).getByText("Settings")).toBeTruthy();
    expect(within(elsewhere).getByText("Choices")).toBeTruthy();
    elsewhere.remove();
  });
});
