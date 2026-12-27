import { expect, test } from "@playwright/test";

import { laterForUpdates } from "../support";
import { api } from "./help/request";
import { shoot } from "./shoot";
import { signInAs } from "./signedIn";

test.beforeEach(async ({ page }) => laterForUpdates(page));

const NAME = "Castle Ravenloft: what to pack";

const block = (type: string, words: string, rest = {}) => ({
  type,
  version: 1,
  children: [{ type: "text", version: 1, text: words, format: 0 }],
  ...rest,
});
const list = (...children: object[]) => ({
  type: "list",
  version: 1,
  listType: "bullet",
  start: 1,
  tag: "ul",
  children,
});
const item = (words: string) => block("listitem", words, { value: 1 });

const PACKING = {
  root: {
    type: "root",
    version: 1,
    children: [
      block("heading", NAME, { tag: "h1" }),
      block("paragraph", "The Burgomaster's shop shuts at dusk, so buy these first:"),
      list(
        item("Candles, more than you think."),
        item("Things he can't stand:"),
        {
          type: "listitem",
          version: 1,
          value: 3,
          children: [list(item("Garlic."), item("Mirrors."), item("Being interrupted."))],
        },
        item("A spare cloak, in case somebody is polite enough to take yours.")
      ),
    ],
  },
};

/** A lit candle. */
const CANDLE = `<svg xmlns="http://www.w3.org/2000/svg" width="96" height="96" viewBox="0 0 24 24">
  <path d="M12 1c3 3.500 4 5 4 6.500a4 4 0 0 1-8 0C8 6 9 4.500 12 1z" fill="#f59e0b"/>
  <rect x="8" y="12.500" width="8" height="10.500" rx="1" fill="#b91c1c"/></svg>`;

test("bullets", async ({ page, context }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  const canvas = await context.newPage();
  await canvas.setContent(`<body style="margin:0">${CANDLE}</body>`);
  const candle = await canvas.locator("svg").screenshot({ omitBackground: true });
  await canvas.close();

  await signInAs(page, "user1@example.com");
  type Named = { items: { id: number; name: string }[] };
  const initiatives = await api<Named>(page, "GET", "/c/1/initiatives");
  const strahd = initiatives.items.find(({ name }) => name === "Campaign: Curse of Strahd");
  if (!strahd) throw new Error("No Curse of Strahd campaign");
  const file = await api<{ id: number }>(page, "POST", "/c/1/files", {
    name: `${NAME} ${Date.now()}`,
    initiative_id: strahd.id,
    content: PACKING,
  });
  await page.goto(`/c/1/i/${strahd.id}/files/${file.id}`);

  const body = page.locator(".ContentEditable__root");
  let opened = 0;
  await expect(async () => {
    if (opened++ > 0) await page.reload();
    await expect(body).toContainText("Candles", { timeout: 15_000 });
  }).toPass({ timeout: 90_000 });

  const menu = page.getByRole("button", { name: "Bullet style" });
  await body.getByText("Candles").click();
  await menu.click();
  await page.getByRole("menuitem", { name: "Picture" }).click();
  const chooser = page.waitForEvent("filechooser");
  await page.getByRole("menuitem", { name: /My computer/ }).click();
  await (await chooser).setFiles({ name: "candle.png", mimeType: "image/png", buffer: candle });
  await expect(body.locator("ul").first()).toHaveAttribute("data-picture-bullet", "");

  // A symbol from every one there is.
  await body.getByText("Garlic").click();
  await menu.click();
  await page.getByRole("menuitem", { name: "Symbol…" }).click();
  const search = page.getByRole("textbox", { name: "Find a symbol by name or code" });
  await search.fill("2192");
  await search.press("Enter");
  await expect(search).toHaveCount(0);

  await menu.click();
  await page.getByRole("menuitemradio", { name: "Arrow" }).click();
  await menu.click();
  await expect(page.getByRole("menuitemradio", { name: "Arrow" })).toBeChecked();
  const editor = body.locator(
    "xpath=ancestor::div[contains(concat(' ', @class, ' '), ' rounded-lg ')][1]"
  );
  await shoot(page, "bullets", editor);
});
