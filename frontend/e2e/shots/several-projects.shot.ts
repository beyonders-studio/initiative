import { expect, test } from "@playwright/test";

import { laterForUpdates } from "../support";
import { showTasks, taskSection } from "./barovia";
import { api, send } from "./help/request";
import { shoot } from "./shoot";
import { signInAs } from "./signedIn";

// Wide enough for the board's three columns side by side.
test.use({ viewport: { width: 1600, height: 1100 } });

test.beforeEach(async ({ page }) => laterForUpdates(page));

interface Named {
  id: number;
  name: string;
}

// Castle Ravenloft's tasks, made part of Barovia Arc for the picture only.
test("a board with another project's tasks", async ({ page }) => {
  await signInAs(page, "user1@example.com");
  const { items: projects } = await api<{ items: Named[] }>(
    page,
    "GET",
    "/c/1/projects?page_size=100"
  );
  const idOf = (name: string) => projects.find((project) => project.name === name)?.id;
  const barovia = idOf("Barovia Arc");
  const ravenloft = [{ field: "project_id", op: "eq", value: idOf("Castle Ravenloft") }];
  const { items: tasks } = await api<{ items: { id: number; initiative_id: number }[] }>(
    page,
    "GET",
    `/c/1/tasks?conditions=${encodeURIComponent(JSON.stringify(ravenloft))}`
  );
  const links: number[] = [];
  try {
    for (const { id } of tasks) {
      const link = await api<{ id: number }>(page, "POST", "/c/1/relationships", {
        source: { type: "task", id },
        relationship_type: "part_of",
        target: { type: "project", id: barovia },
      });
      links.push(link.id);
    }
    await page.goto(`/c/1/i/${tasks[0].initiative_id}/projects/${barovia}`);
    await showTasks(page, "Board");
    await expect(page.getByText("From Castle Ravenloft").first()).toBeVisible();
    await page.locator(":focus").blur();
    await shoot(page, "several-projects-board", await taskSection(page));
  } finally {
    for (const id of links) await send(page, "DELETE", `/c/1/relationships/${id}`);
  }
});
