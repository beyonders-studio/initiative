import type { Locator, Page } from "@playwright/test";

/**
 * The page from under the shell's bar of open tabs, which change with whatever
 * was opened last, down to `bottom` (in window pixels). The header runs up
 * behind that bar, so a clear frame laid over the page marks the crop.
 */
export async function pageDownTo(page: Page, bottom: number) {
  await page.evaluate((bottom) => {
    const area = document.querySelector("main")?.parentElement;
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
      height: `${bottom - top}px`,
      pointerEvents: "none",
    });
    document.body.append(frame);
  }, bottom);
  return page.locator("[data-shot-frame]");
}

/** Where `target` ends, in window pixels, once nothing more is arriving to move it. */
export async function bottomOf(target: Locator) {
  await target.page().waitForLoadState("networkidle");
  const box = await target.boundingBox();
  if (!box) throw new Error("Not on the page");
  return box.y + box.height;
}

/** The card `text` is on, the first in `scope`. */
export const card = (scope: Page | Locator, text: string) =>
  scope
    .getByText(text, { exact: true })
    .first()
    .locator(
      "xpath=ancestor::div[contains(concat(' ', normalize-space(@class), ' '), ' bg-card ')][1]"
    );
