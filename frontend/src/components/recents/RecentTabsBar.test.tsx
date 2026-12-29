import { fireEvent, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import {
  buildRecentFileItem,
  buildRecentItem,
  buildRecentProjectItem,
  buildRecentWikiItem,
} from "@/__tests__/factories/recent.factory";
import { renderWithProviders } from "@/__tests__/helpers/render";

import { RecentTabsBar } from "./RecentTabsBar";

describe("RecentTabsBar", () => {
  it("renders nothing when there are no items and we're not loading", () => {
    const { container } = renderWithProviders(
      <RecentTabsBar
        items={[]}
        loading={false}
        onClose={() => {}}
        onCloseOthers={() => {}}
        onCloseAll={() => {}}
      />
    );
    expect(container.firstChild).toBeNull();
  });

  it("renders a tab per item, linked to its community-scoped detail page", () => {
    const items = [
      buildRecentProjectItem({ entity_id: 11, name: "ProjectX", icon: "⚒️" }),
      buildRecentFileItem({ entity_id: 22, name: "DocY" }),
      buildRecentWikiItem({ entity_id: 44, name: "GroupW" }),
    ];
    renderWithProviders(
      <RecentTabsBar
        items={items}
        onClose={() => {}}
        onCloseOthers={() => {}}
        onCloseAll={() => {}}
      />
    );

    expect(screen.getByRole("link", { name: /ProjectX/ })).toHaveAttribute(
      "href",
      "/c/1/i/5/projects/11"
    );
    expect(screen.getByRole("link", { name: /DocY/ })).toHaveAttribute("href", "/c/1/i/5/files/22");
    expect(screen.getByRole("link", { name: /GroupW/ })).toHaveAttribute(
      "href",
      "/c/1/i/5/wikis/44"
    );
    // The project's emoji icon is rendered alongside its name.
    expect(screen.getByText("⚒️")).toBeInTheDocument();
  });

  // Only calendars can be community-level (a plug-in installs one). Those keep a
  // community address rather than being wedged under an initiative they lack.
  it("links a community-level calendar at its community route", () => {
    renderWithProviders(
      <RecentTabsBar
        items={[
          buildRecentItem({
            entity_type: "calendar",
            entity_id: 12,
            name: "PluginCal",
            initiative_id: null,
          }),
        ]}
        onClose={() => {}}
        onCloseOthers={() => {}}
        onCloseAll={() => {}}
      />
    );

    expect(screen.getByRole("link", { name: /PluginCal/ })).toHaveAttribute(
      "href",
      "/c/1/calendars/12"
    );
  });

  it("dispatches onClose with the item when the X is clicked", async () => {
    const onClose = vi.fn();
    const group = buildRecentWikiItem({ entity_id: 7, name: "Combat" });
    renderWithProviders(
      <RecentTabsBar
        items={[group]}
        onClose={onClose}
        onCloseOthers={() => {}}
        onCloseAll={() => {}}
      />
    );

    const closeButton = screen.getByLabelText(/close combat/i);
    await userEvent.click(closeButton);

    expect(onClose).toHaveBeenCalledTimes(1);
    expect(onClose).toHaveBeenCalledWith(group);
  });

  it("dispatches close / close others / close all from the right-click menu", async () => {
    const onClose = vi.fn();
    const onCloseOthers = vi.fn();
    const onCloseAll = vi.fn();
    const alpha = buildRecentProjectItem({ entity_id: 1, name: "Alpha" });
    const beta = buildRecentProjectItem({ entity_id: 2, name: "Beta" });
    renderWithProviders(
      <RecentTabsBar
        items={[alpha, beta]}
        onClose={onClose}
        onCloseOthers={onCloseOthers}
        onCloseAll={onCloseAll}
      />
    );

    fireEvent.contextMenu(screen.getByText("Alpha"));
    await userEvent.click(await screen.findByRole("menuitem", { name: "Close others" }));
    expect(onCloseOthers).toHaveBeenCalledWith(alpha);

    fireEvent.contextMenu(screen.getByText("Alpha"));
    await userEvent.click(await screen.findByRole("menuitem", { name: "Close all" }));
    expect(onCloseAll).toHaveBeenCalledTimes(1);
  });

  it("closes each tab after the one opened on, and none from the last", async () => {
    const onClose = vi.fn();
    const [alpha, beta, gamma] = ["Alpha", "Beta", "Gamma"].map((name, index) =>
      buildRecentProjectItem({ entity_id: index + 1, name })
    );
    renderWithProviders(
      <RecentTabsBar
        items={[alpha, beta, gamma]}
        onClose={onClose}
        onCloseOthers={() => {}}
        onCloseAll={() => {}}
      />
    );

    fireEvent.contextMenu(screen.getByText("Alpha"));
    await userEvent.click(await screen.findByRole("menuitem", { name: "Close to the right" }));
    expect(onClose.mock.calls).toEqual([[beta], [gamma]]);

    fireEvent.contextMenu(screen.getByText("Gamma"));
    expect(await screen.findByRole("menuitem", { name: "Close to the right" })).toHaveAttribute(
      "aria-disabled",
      "true"
    );
  });

  it("disables 'close others' when only one tab is open", async () => {
    const only = buildRecentProjectItem({ entity_id: 1, name: "Solo" });
    renderWithProviders(
      <RecentTabsBar
        items={[only]}
        onClose={() => {}}
        onCloseOthers={() => {}}
        onCloseAll={() => {}}
      />
    );

    fireEvent.contextMenu(screen.getByText("Solo"));
    const closeOthers = await screen.findByRole("menuitem", { name: "Close others" });
    expect(closeOthers).toHaveAttribute("aria-disabled", "true");
  });
});
