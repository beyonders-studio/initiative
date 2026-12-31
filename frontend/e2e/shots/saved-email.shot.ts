import { expect, test } from "@playwright/test";

import { laterForUpdates } from "../support";
import { openCampaign } from "./help/strahd";
import { shoot } from "./shoot";

test.beforeEach(async ({ page }) => laterForUpdates(page));

const BANNER = `<svg xmlns="http://www.w3.org/2000/svg" width="640" height="110">
<rect width="640" height="110" fill="#3b1d4a"/><circle cx="560" cy="45" r="26" fill="#f3e3b3"/>
<path d="M0 110 90 60l60 30 80-55 70 60 90-40 90 35 160-25v35z" fill="#1d0f26"/>
<text x="28" y="62" font-family="Georgia" font-size="30" fill="#fff">The Blue Water Inn</text></svg>`;

const EMAIL = `From: Urwin Martikov <urwin@bluewaterinn.example>
To: Dungeon Master <dm@example.com>
Cc: Danika Martikov <danika@bluewaterinn.example>
Subject: Rooms for Saturday's session
Date: Thu, 10 Dec 2026 17:30:00 +0000
MIME-Version: 1.0
Content-Type: multipart/mixed; boundary="mixed"

--mixed
Content-Type: multipart/related; boundary="related"

--related
Content-Type: text/html; charset=utf-8

<div style="max-width:640px;font-family:Georgia,serif;line-height:1.5">
<img src="cid:banner" width="640" alt="">
<p>Good evening,</p>
<p>The upstairs room is yours from <b>6 pm on Saturday</b>, with the long table and
seating for seven. Danika is making the wolf steak stew again.</p>
<ul><li>Doors open at 5:30</li><li>Two of you asked for no onions</li>
<li>Please have everybody indoors by dark</li></ul>
<p>The menu is attached.</p><p>Urwin</p></div>
--related
Content-Type: image/svg+xml
Content-ID: <banner>
Content-Transfer-Encoding: base64

${Buffer.from(BANNER).toString("base64")}
--related--
--mixed
Content-Type: application/pdf; name="Menu.pdf"
Content-Disposition: attachment; filename="Menu.pdf"
Content-Transfer-Encoding: base64

JVBERi0xLjQ=
--mixed--
`.replaceAll("\n", "\r\n");

test("a saved email", async ({ page }) => {
  await openCampaign(page, "Files");
  const initiativeId = /\/i\/(\d+)/.exec(page.url())?.[1] ?? "";
  // Sent from the page, as the app sends one.
  const { status, id } = await page.evaluate(
    async ({ email, initiativeId }) => {
      const body = new FormData();
      body.append("name", "Rooms for Saturday");
      body.append("initiative_id", initiativeId);
      body.append("file", new File([email], "Rooms for Saturday.eml"));
      const answer = await fetch("/api/v1/c/1/files/upload", { method: "POST", body });
      return { status: answer.status, id: (await answer.json()).id };
    },
    { email: EMAIL, initiativeId }
  );
  expect(status).toBe(201);
  await page.goto(`/c/1/i/${initiativeId}/files/${id}`);
  const frame = page.frameLocator('iframe[title="Rooms for Saturday.eml"]');
  await expect(frame.getByText("Good evening,")).toBeVisible({ timeout: 30_000 });
  await page.setViewportSize({ width: 1280, height: 1300 });
  await shoot(
    page,
    "saved-email",
    page.locator('div:has(> iframe[title="Rooms for Saturday.eml"])')
  );
});
