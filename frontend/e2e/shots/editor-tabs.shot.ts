import { expect, type Page, test } from "@playwright/test";

import { laterForUpdates } from "../support";
import { api } from "./help/request";
import { shoot } from "./shoot";
import { signInAs } from "./signedIn";

test.beforeEach(async ({ page }) => laterForUpdates(page));

const NAME = "Festival of the Blazing Sun: the plan";

const text = (words: string) => ({ type: "text", version: 1, text: words, format: 0 });
const block = (type: string, words: string, rest = {}) => ({
  type,
  version: 1,
  children: [text(words)],
  ...rest,
});
const cell = (words: string, header: boolean) => ({
  type: "tablecell",
  version: 1,
  headerState: header ? 1 : 0,
  colSpan: 1,
  rowSpan: 1,
  children: [block("paragraph", words)],
});

/** A plan with a title, headings, a table and a list. */
const PLAN = {
  root: {
    type: "root",
    version: 1,
    children: [
      block("heading", NAME, { tag: "h1" }),
      block(
        "paragraph",
        "The Baron wants cheering by Saturday. The wicker sun goes up in the square, and everybody is to look as if they are enjoying it."
      ),
      block("heading", "Who brings what", { tag: "h2" }),
      {
        type: "table",
        version: 1,
        children: [
          ["Who", "Brings", "By"],
          ["Ismark", "The ladder and the rope", "Thursday"],
          ["Ireena", "Lanterns, forty of them", "Friday"],
          ["Father Lucian", "A blessing, kept short", "Saturday"],
        ].map((row, index) => ({
          type: "tablerow",
          version: 1,
          children: row.map((words) => cell(words, index === 0)),
        })),
      },
      block("heading", "If the sun won't light", { tag: "h2" }),
      {
        type: "list",
        version: 1,
        listType: "bullet",
        start: 1,
        tag: "ul",
        children: [
          "Nobody laughs. Nobody. The Baron is watching.",
          "The party leaves by the east gate.",
        ].map((words, index) => block("listitem", words, { value: index + 1 })),
      },
    ],
  },
};

async function openPlan(page: Page) {
  await signInAs(page, "user1@example.com");
  type Named = { items: { id: number; name: string }[] };
  const initiatives = await api<Named>(page, "GET", "/c/1/initiatives");
  const strahd = initiatives.items.find(({ name }) => name === "Campaign: Curse of Strahd");
  if (!strahd) throw new Error("No Curse of Strahd campaign");
  const { items } = await api<Named>(page, "GET", "/c/1/files?page_size=100");
  const plan =
    items.find(({ name }) => name === NAME) ??
    (await api<{ id: number }>(page, "POST", "/c/1/files", {
      name: NAME,
      initiative_id: strahd.id,
      content: PLAN,
    }));
  await page.goto(`/c/1/i/${strahd.id}/files/${plan.id}`);

  // A dev server's first connection to a room sometimes never settles; the
  // page is opened again until the document arrives.
  const body = page.locator(".ContentEditable__root");
  let opened = 0;
  await expect(async () => {
    if (opened++ > 0) await page.reload();
    await expect(body).toContainText("The Baron wants", { timeout: 15_000 });
  }).toPass({ timeout: 90_000 });
  const editor = body.locator(
    "xpath=ancestor::div[contains(concat(' ', @class, ' '), ' rounded-lg ')][1]"
  );
  return { body, editor, tab: (name: string) => page.getByRole("tab", { name, exact: true }) };
}

test("editor-tabs", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  const { body, editor, tab } = await openPlan(page);

  await body.getByText("The Baron wants").click();
  await tab("Home").click();
  await shoot(page, "editor-tabs", editor);

  await body.getByText("Lanterns, forty").click();
  await tab("Table design").click();
  await shoot(page, "editor-table-tabs", editor);

  // In a theme of its own, and back for the next run.
  await tab("Design").click();
  const theme = page.getByRole("button", { name: "Dispatch", exact: true });
  await theme.click();
  await expect(theme).toHaveAttribute("aria-pressed", "true");
  await shoot(page, "editor-design", editor);
  await page.getByRole("button", { name: "Brand", exact: true }).click();

  // On a page, its margins open.
  await tab("Layout").click();
  await page.getByRole("button", { name: "Paper size" }).click();
  await page.getByRole("menuitemradio", { name: /^Letter/ }).click();
  await page.getByRole("button", { name: "Margins" }).click();
  await expect(page.getByRole("menuitemradio", { name: /^Narrow/ })).toBeVisible();
  await shoot(page, "editor-page", editor);
});

test("theme-colors", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  const { body, editor, tab } = await openPlan(page);

  // A theme's twelve colors in Customize, then in the text color's swatches.
  await tab("Design").click();
  await page.getByRole("button", { name: "All: Themes" }).click();
  const last = page.getByRole("button", { name: "Grimoire", exact: true });
  await expect(last).toBeVisible();
  await shoot(page, "theme-gallery", editor);
  await page.keyboard.press("Escape");
  await expect(last).toBeHidden();
  const theme = page.getByRole("button", { name: "Carnival", exact: true });
  await theme.click();
  await expect(theme).toHaveAttribute("aria-pressed", "true");
  await page.getByRole("button", { name: "Customize…" }).click();
  await page.getByRole("button", { name: "More colors" }).click();
  await shoot(page, "theme-customize", page.getByRole("dialog"));
  await page.keyboard.press("Escape");

  await body.getByText("Who brings what").click({ clickCount: 3 });
  await tab("Home").click();
  await page.getByRole("button", { name: "Text color" }).click();
  await shoot(page, "theme-colors", editor);

  await page.keyboard.press("Escape");
  await tab("Design").click();
  await page.getByRole("button", { name: "Brand", exact: true }).click();
});
