import { expect, test } from "@playwright/test";

import { laterForUpdates } from "../support";
import { api } from "./help/request";
import { shoot } from "./shoot";
import { signInAs } from "./signedIn";

test.beforeEach(async ({ page }) => laterForUpdates(page));

const NAME = "Castle Ravenloft: the way down";

const block = (type: string, words: string, rest = {}) => ({
  type,
  version: 1,
  children: [{ type: "text", version: 1, text: words, format: 0 }],
  ...rest,
});
const numbered = (start: number, ...items: string[]) => ({
  type: "list",
  version: 1,
  listType: "number",
  start,
  tag: "ol",
  children: items.map((words, index) => block("listitem", words, { value: start + index })),
});

/** Steps parted by a paragraph, the second list still counting from one. */
const STEPS = {
  root: {
    type: "root",
    version: 1,
    children: [
      block("heading", NAME, { tag: "h1" }),
      numbered(
        1,
        "Cross the drawbridge while it is still there.",
        "Decline the dinner invitation.",
        "Take the stairs behind the organ."
      ),
      block("paragraph", "Rest here if anybody is below half. The candles are safe to light."),
      numbered(1, "Count the coffins.", "Count them again, quietly.", "Leave by the east tunnel."),
    ],
  },
};

test("list-start", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await signInAs(page, "user1@example.com");
  type Named = { items: { id: number; name: string }[] };
  const initiatives = await api<Named>(page, "GET", "/c/1/initiatives");
  const strahd = initiatives.items.find(({ name }) => name === "Campaign: Curse of Strahd");
  if (!strahd) throw new Error("No Curse of Strahd campaign");
  const file = await api<{ id: number }>(page, "POST", "/c/1/files", {
    name: `${NAME} ${Date.now()}`,
    initiative_id: strahd.id,
    content: STEPS,
  });
  await page.goto(`/c/1/i/${strahd.id}/files/${file.id}`);

  const body = page.locator(".ContentEditable__root");
  let opened = 0;
  await expect(async () => {
    if (opened++ > 0) await page.reload();
    await expect(body).toContainText("Count the coffins", { timeout: 15_000 });
  }).toPass({ timeout: 90_000 });

  await body.getByText("Count the coffins").click();
  await page.getByRole("tab", { name: "Home", exact: true }).click();
  const menu = page.getByRole("button", { name: "Number style" });
  const start = page.getByRole("menuitem", { name: "Start at…" });
  await menu.click();
  await start.click();
  const dialog = page.getByRole("dialog", { name: "Start numbering at" });
  await dialog.getByRole("spinbutton", { name: "Number" }).fill("4");
  await shoot(page, "list-start-dialog", dialog);
  await dialog.getByRole("button", { name: "Apply" }).click();
  await expect(body.locator("ol").nth(1)).toHaveAttribute("start", "4");

  await menu.click();
  await expect(start).toBeVisible();
  const editor = body.locator(
    "xpath=ancestor::div[contains(concat(' ', @class, ' '), ' rounded-lg ')][1]"
  );
  await shoot(page, "list-start", editor);
});
