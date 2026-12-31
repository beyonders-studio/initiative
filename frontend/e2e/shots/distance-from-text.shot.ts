import { expect, test } from "@playwright/test";

import { laterForUpdates } from "../support";
import { api } from "./help/request";
import { shoot } from "./shoot";
import { signInAs } from "./signedIn";

test.beforeEach(async ({ page }) => laterForUpdates(page));

const NAME = "Notice at the Blood of the Vine";

const text = (words: string) => ({ type: "text", version: 1, text: words, format: 0 });
const block = (type: string, children: object[], rest = {}) => ({
  type,
  version: 1,
  children,
  ...rest,
});

const NOTICE = {
  root: {
    type: "root",
    version: 1,
    $: {
      pgSz: { w: 12240, h: 15840 },
      pgMar: { top: 1440, right: 1440, bottom: 1440, left: 1440 },
    },
    children: [
      block("heading", [text(NAME)], { tag: "h1" }),
      block("paragraph", [
        text(
          "Travelers are welcome until dusk, when the shutters close and the door is barred. Knock twice after that, and say your name. "
        ),
        {
          type: "shape",
          version: 1,
          shape: "roundRect",
          width: 300,
          height: 110,
          fill: "red",
          $: { wrap: { mode: "topAndBottom", x: 190, distT: 16, distB: 24 } },
          textBody: {
            editorState: {
              root: {
                type: "root",
                version: 1,
                children: [block("paragraph", [text("No wolves after dark")])],
              },
            },
          },
        },
        text(
          "Wine is a copper a glass and a silver the bottle. The purple label is all there is until the wagons come from the winery, and nobody knows when that will be."
        ),
      ]),
    ],
  },
};

test("distance-from-text", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await signInAs(page, "user1@example.com");
  type Named = { items: { id: number; name: string }[] };
  const initiatives = await api<Named>(page, "GET", "/c/1/initiatives");
  const strahd = initiatives.items.find(({ name }) => name === "Campaign: Curse of Strahd");
  if (!strahd) throw new Error("No Curse of Strahd campaign");
  // Left by a run that stopped partway.
  const files = await api<Named>(
    page,
    "GET",
    `/c/1/files?initiative_id=${strahd.id}&page_size=100`
  );
  for (const { id, name } of files.items) {
    if (name === NAME) await api(page, "DELETE", `/c/1/files/${id}`);
  }
  const file = await api<{ id: number }>(page, "POST", "/c/1/files", {
    name: NAME,
    initiative_id: strahd.id,
    content: NOTICE,
  });
  await page.goto(`/c/1/i/${strahd.id}/files/${file.id}`);
  const sign = page.locator('[data-wrap="topAndBottom"]');
  await expect(sign).toBeVisible({ timeout: 60_000 });
  await page.getByRole("button", { name: "Fullscreen", exact: true }).click();
  await sign.click({ position: { x: 12, y: 12 } });
  await page.getByRole("tab", { name: "Shape" }).click();
  await page.getByRole("button", { name: "Format", exact: true }).first().click();
  await expect(page.getByRole("spinbutton", { name: "Below it" })).toBeVisible();
  await shoot(page, "distance-from-text");
  await api(page, "DELETE", `/c/1/files/${file.id}`);
});
