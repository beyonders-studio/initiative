import { expect, test } from "@playwright/test";

import { laterForUpdates } from "../support";
import { api } from "./help/request";
import { shoot } from "./shoot";
import { signInAs } from "./signedIn";

test.beforeEach(async ({ page }) => laterForUpdates(page));

type Preferences = { items: Record<string, { widgets?: { options?: { collapsed?: boolean } }[] }> };

// The Dungeon Master's Home on a laptop with Focus folded to its title and My
// Tasks moved up under it. Unfolding it afterwards leaves nothing folded.
test("home fold", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 1000 });
  await signInAs(page, "user1@example.com");
  // The grid, not the stack a narrow screen shows.
  await expect(page.locator(".react-grid-layout")).toBeVisible({ timeout: 30_000 });
  const fold = page.getByRole("button", { name: "Focus", exact: true });
  await expect(fold).toHaveAttribute("aria-expanded", "true", { timeout: 30_000 });
  await fold.click();
  await expect(fold).toHaveAttribute("aria-expanded", "false");
  const tasks = page.getByRole("heading", { name: "My Tasks" });
  await expect(tasks).toBeVisible();
  // The grid moves My Tasks up as it compacts; wait for it to settle.
  await page.waitForTimeout(500);

  // A clear frame over the page marks the crop: from under the shell's bar of
  // open tabs, which change with whatever was opened last, to a little of My
  // Tasks' list.
  await tasks.evaluate((heading) => {
    const area = heading.closest("main")?.parentElement;
    const bar = area?.previousElementSibling;
    if (!area || !bar) throw new Error("No shell bar above the page");
    const top = bar.getBoundingClientRect().bottom;
    const { left, width } = area.getBoundingClientRect();
    const frame = document.createElement("div");
    frame.dataset.shotFrame = "";
    Object.assign(frame.style, {
      position: "fixed",
      left: `${left}px`,
      top: `${top}px`,
      width: `${width}px`,
      height: `${heading.getBoundingClientRect().top + 260 - top}px`,
      pointerEvents: "none",
    });
    document.body.append(frame);
  });
  await shoot(page, "home-fold", page.locator("[data-shot-frame]"));
  await page.locator("[data-shot-frame]").evaluate((frame) => frame.remove());

  await fold.click();
  await expect(fold).toHaveAttribute("aria-expanded", "true");
  await expect
    .poll(async () => {
      const { items } = await api<Preferences>(page, "GET", "/user-view-preferences");
      return Object.entries(items)
        .filter(([key]) => key.startsWith("home:"))
        .some(([, layout]) => layout.widgets?.some((widget) => widget.options?.collapsed));
    })
    .toBe(false);
});
