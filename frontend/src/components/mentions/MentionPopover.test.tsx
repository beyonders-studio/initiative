/**
 * The list under a half-typed mention is walked with the arrow keys, and the
 * list `[[` offers is no exception.
 */
import { fireEvent, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { buildInitiative } from "@/__tests__/factories";
import { renderWithProviders } from "@/__tests__/helpers/render";
import type { SearchSuggestion } from "@/api/generated/initiativeAPI.schemas";
import { type ActiveMention, activeMention } from "@/lib/mentions";
import { linkableToolTypes } from "@/lib/references";

import { MentionPopover } from "./MentionPopover";

const initiative = buildInitiative();
const items: SearchSuggestion[] = ["Roadmap", "Budget"].map((title, index) => ({
  entity_type: linkableToolTypes(initiative)[0],
  entity_id: index + 1,
  title,
}));

vi.mock("@/hooks/useInitiatives", () => ({ useInitiative: () => ({ data: initiative }) }));
const lookup = vi.hoisted(() => ({ stale: false }));
vi.mock("@/hooks/useSearch", () => ({
  useCommunityPickerSuggestions: () => ({ items, isLoading: false, stale: lookup.stale }),
}));
vi.mock("@/hooks/useUsers", () => ({
  useMemberSearch: () => ({ data: undefined, isLoading: false }),
}));

describe("the mention picker", () => {
  beforeEach(() => {
    lookup.stale = false;
  });

  it("moves through what [[ offers with the arrow keys, and says which is current", () => {
    const field = document.createElement("div");
    renderWithProviders(
      <MentionPopover
        active={activeMention("see [[") as ActiveMention}
        initiativeId={initiative.id}
        field={field}
        onSelect={vi.fn()}
        onClose={vi.fn()}
      />
    );

    fireEvent.keyDown(document, { key: "ArrowDown" });

    const budget = screen.getByRole("option", { name: "Budget", selected: true });
    expect(screen.getByRole("option", { name: "Roadmap", selected: false })).toBeInTheDocument();
    expect(field).toHaveAttribute("aria-activedescendant", budget.id);
  });

  it("picks nothing from a list that answers earlier words, and then the answer", () => {
    lookup.stale = true;
    const onSelect = vi.fn();
    const popover = () => (
      <MentionPopover
        active={activeMention("see [[Budg") as ActiveMention}
        initiativeId={initiative.id}
        onSelect={onSelect}
        onClose={vi.fn()}
      />
    );
    const { rerender } = renderWithProviders(popover());

    expect(fireEvent.keyDown(document, { key: "Enter" })).toBe(false);
    expect(onSelect).not.toHaveBeenCalled();
    expect(screen.queryByText(/^Create/)).toBeNull();

    lookup.stale = false;
    rerender(popover());
    expect(onSelect).toHaveBeenCalledTimes(1);
    expect(onSelect).toHaveBeenCalledWith({ user: false, suggestion: items[0] });
  });
});
