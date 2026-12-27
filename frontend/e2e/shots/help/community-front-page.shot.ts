import { type APIRequestContext, expect, type Page, request, test } from "@playwright/test";

import { laterForUpdates } from "../../support";
import { shoot, shootHelp } from "../shoot";
import { signInAs } from "../signedIn";

test.beforeEach(async ({ page }) => laterForUpdates(page));

type Target = { task: string } | { post: string } | { wikiPage: string };

// What the Dungeon Master's players said this week in Curse of Strahd. The
// seed writes no activity, and the feed shows only other people's changes.
const COMMENTS: { email: string; target: Target; content: string }[] = [
  {
    email: "user2@example.com",
    target: { task: "Destroy the shambling mound" },
    content: "Bringing fire this time. Lots of fire.",
  },
  {
    email: "user3@example.com",
    target: { post: "Which night suits everyone for the finale?" },
    content: "Friday works for me. Saturday at a push.",
  },
  {
    email: "user4@example.com",
    target: { wikiPage: "Barovia" },
    content: "The fog turned us back twice on the road out. Worth a line under Getting out.",
  },
  {
    email: "user5@example.com",
    target: { task: "Retrieve the Tome of Strahd" },
    content: "I can carry it, if the curse lets me.",
  },
];

/** Primary Community's id, as the signed-in person's list has it. */
async function primaryCommunity(page: Page) {
  const { items }: { items: { id: number; name: string }[] } = await (
    await page.request.get("/api/v1/communities")
  ).json();
  const primary = items.find((community) => community.name === "Primary Community");
  if (!primary) throw new Error("Primary Community is not in the seed");
  return primary.id;
}

/** The comment's subject as the API takes it, looked up by name. */
async function resolve(api: APIRequestContext, base: string, target: Target) {
  if ("task" in target) {
    const conditions = JSON.stringify([{ field: "title", op: "eq", value: target.task }]);
    const { items } = await (await api.get(`${base}/tasks`, { params: { conditions } })).json();
    return { subject_type: "task", subject_id: items[0].id as number };
  }
  if ("post" in target) {
    const { items } = await (await api.get(`${base}/posts`)).json();
    return {
      subject_type: "post",
      subject_id: items.find((post: { name: string }) => post.name === target.post).id,
    };
  }
  const { items: wikis } = await (await api.get(`${base}/wikis`)).json();
  for (const wiki of wikis) {
    const { items } = await (await api.get(`${base}/wikis/${wiki.id}/pages`)).json();
    const page = items.find((item: { title: string }) => item.title === target.wikiPage);
    if (page) return { subject_type: "wiki_page", subject_id: page.id as number };
  }
  throw new Error(`No wiki page named ${target.wikiPage}`);
}

/** The API as one of the seeded people, on a request context of their own,
 *  without the run's session. */
async function apiAs(email: string) {
  const storageState = { cookies: [], origins: [] };
  const login = await request.newContext({ storageState });
  const token = await login.post("/api/v1/auth/token", {
    form: { username: email, password: "changeme" },
  });
  const { access_token } = await token.json();
  await login.dispose();
  return request.newContext({
    storageState,
    extraHTTPHeaders: { Authorization: `Bearer ${access_token}` },
  });
}

/** Leave each comment as its author, unless they already have. */
async function leaveComments(communityId: number) {
  const base = `/api/v1/c/${communityId}`;
  for (const { email, target, content } of COMMENTS) {
    const api = await apiAs(email);
    try {
      const on = await resolve(api, base, target);
      const { comments } = await (
        await api.get(`${base}/comments`, { params: { ...on, limit: 100 } })
      ).json();
      if (comments.some((comment: { content: string }) => comment.content === content)) continue;
      const made = await api.post(`${base}/comments`, { data: { ...on, content } });
      expect(made.ok(), await made.text()).toBe(true);
    } finally {
      await api.dispose();
    }
  }
}

// A member who is in the community's initiatives, so the front page has
// their players' comments and what's coming up on it.
test("community front page", async ({ page }) => {
  await leaveComments(await primaryCommunity(page));
  await signInAs(page, "user1@example.com");
  await page.getByRole("button", { name: "Switch to Primary Community" }).click();
  await expect(page.getByRole("heading", { name: "Primary Community", level: 1 })).toBeVisible({
    timeout: 30_000,
  });
  await expect(page.getByText("Thorn Ironforge commented").first()).toBeVisible();
  // Wide enough for the initiative cards' names, and tall enough to reach from
  // the banner to the first row of Coming up, with the floating buttons just
  // under it.
  await page.setViewportSize({ width: 1440, height: 800 });
  const firstComingUp = page
    .getByRole("listitem")
    .filter({ hasText: /^.*(Task due|Task starts|Event|Project starts|Project ends|Poll closes)/ })
    .first();
  await expect(firstComingUp).toBeAttached({ timeout: 30_000 });
  const box = await firstComingUp.boundingBox();
  if (!box) throw new Error("Coming up has nothing in it");
  await page.setViewportSize({ width: 1440, height: Math.ceil(box.y + box.height) + 96 });
  await shootHelp(page, "communities/community-front-page", page.getByRole("main"));
});

/** What a player puts beside the comments, unless it is there: a task to do,
 *  an approval to give and one task finished. */
async function giveWork(communityId: number, readerId: number) {
  const base = `/api/v1/c/${communityId}`;
  const api = await apiAs("user2@example.com");
  const named = async (title: string) => {
    const conditions = JSON.stringify([{ field: "title", op: "eq", value: title }]);
    return (await (await api.get(`${base}/tasks`, { params: { conditions } })).json()).items[0];
  };
  try {
    const { project_id } = await named("Destroy the shambling mound");
    for (const { done, ...data } of [
      { title: "Paint the wolves", done: true },
      { title: "Letter from Strahd, final wording", approver_ids: [readerId], done: false },
      { title: "Copy the map of Castle Ravenloft", assignee_ids: [readerId], done: false },
    ]) {
      if (await named(data.title)) continue;
      const made = await api.post(`${base}/tasks`, { data: { project_id, ...data } });
      expect(made.ok(), await made.text()).toBe(true);
      if (!done) continue;
      const { id } = await made.json();
      const finished = await api.patch(`${base}/tasks/${id}`, {
        data: { status_category: "done" },
      });
      expect(finished.ok(), await finished.text()).toBe(true);
    }
  } finally {
    await api.dispose();
  }
}

test("activity feed", async ({ page }) => {
  const community = await primaryCommunity(page);
  await leaveComments(community);
  await signInAs(page, "user1@example.com");
  const me = await (await page.request.get("/api/v1/me")).json();
  await giveWork(community, me.id);
  await page.getByRole("button", { name: "Switch to Primary Community" }).click();
  await expect(page.getByRole("button", { name: "Mark done" }).first()).toBeVisible({
    timeout: 30_000,
  });
  await page.setViewportSize({ width: 1280, height: 1900 });
  await shoot(page, "activity-feed", page.getByRole("region", { name: "Today" }));
});
