import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse } from "msw";
import { useState } from "react";
import { describe, expect, it } from "vitest";

import {
  buildActivityEntry,
  buildCommunity,
  buildTask,
  buildTaskAssignee,
  buildUser,
} from "@/__tests__/factories";
import { communityHttp } from "@/__tests__/helpers/communityHttp";
import { server } from "@/__tests__/helpers/msw-server";
import { renderPage } from "@/__tests__/helpers/render";
import { type ActivityEntry, FeedView, Tool } from "@/api/generated/initiativeAPI.schemas";
import type { ActivityScope } from "@/lib/recentRoute";

import { CommunityActivityFeed } from "./CommunityActivityFeed";

const READER = buildUser({ id: 42 });

const stubFeed = (...items: ActivityEntry[]) =>
  server.use(
    communityHttp.get("/activity", () =>
      HttpResponse.json({ items, page: 1, page_size: 10, has_next: false })
    )
  );

const renderFeed = () =>
  renderPage(() => <CommunityActivityFeed view={FeedView.all} lastVisit={null} />, {
    auth: { user: READER },
    communities: { activeCommunityId: 1, activeCommunity: buildCommunity({ id: 1 }) },
  });

/** The drawer's feed, moved from one project to another while it is open. */
function MovingFeed() {
  const [scope, setScope] = useState<ActivityScope>({ tool: Tool.project, toolId: 1 });
  return (
    <>
      <button type="button" onClick={() => setScope({ tool: Tool.project, toolId: 2 })}>
        Next project
      </button>
      <CommunityActivityFeed view={FeedView.all} lastVisit={null} scope={scope} />
    </>
  );
}

describe("CommunityActivityFeed", () => {
  it("names what an edit changed, and offers its history to whoever can edit it", async () => {
    stubFeed(
      buildActivityEntry({
        entity_type: "file",
        entity_id: 1,
        title: "Price list",
        verbs: ["edited"],
        fields: ["due_date", "body", "a_column_nobody_names"],
        editable: true,
      }),
      buildActivityEntry({
        entity_id: 3,
        title: "Synced",
        verbs: ["created"],
        actors: [],
        installs: [7],
      })
    );
    const user = userEvent.setup();
    renderFeed();

    expect(await screen.findByText("Edited: Due date and Text")).toBeInTheDocument();
    // A plug-in the reader has no name for, as here, is still said to be one.
    expect(screen.getByText("A plug-in created")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Price list/ }));
    expect(await screen.findByRole("menuitem", { name: "Version history" })).toBeInTheDocument();
  });

  it("puts each change under its day, and shows what a move took an item from", async () => {
    const day = (ago: number) => new Date(Date.now() - ago * 24 * 60 * 60 * 1000).toISOString();
    // Noon where the test runs, so the card names that day in any time zone.
    const noon = (month: number, date: number) => new Date(2027, month - 1, date, 12).toISOString();
    const [todo, doing] = ["To do", "In progress"].map((name, id) => ({
      ...buildTask().task_status,
      id: id + 1,
      name,
    }));
    stubFeed(
      buildActivityEntry({ entity_id: 1, title: "New one", latest: new Date().toISOString() }),
      buildActivityEntry({
        entity_id: 2,
        title: "Moved one",
        latest: day(1),
        verbs: ["moved"],
        task: buildTask({ task_status: doing, task_status_id: doing.id }),
        was: { task_status: todo, start_date: null, due_date: null, start_at: null },
      }),
      buildActivityEntry({
        entity_id: 3,
        title: "Starts later",
        latest: day(1),
        verbs: ["scheduled"],
        latest_changed: ["start_date"],
        task: buildTask({
          start_date: noon(1, 15),
          due_date: noon(2, 20),
        }),
        was: {
          task_status: null,
          start_date: noon(1, 8),
          due_date: null,
          start_at: null,
        },
      })
    );
    renderFeed();

    const today = await screen.findByRole("region", { name: "Today" });
    const yesterday = screen.getByRole("region", { name: "Yesterday" });
    expect(within(today).getByText("New one")).toBeInTheDocument();
    expect(within(yesterday).getByText("To do")).toBeInTheDocument();
    expect(within(yesterday).getByText("In progress")).toBeInTheDocument();
    // The date that moved, and not the deadline that didn't.
    expect(within(yesterday).getByText(/Jan 8, 2027/)).toBeInTheDocument();
    expect(within(yesterday).getByText(/^Starts .*Jan 15, 2027/)).toBeInTheDocument();
    expect(within(yesterday).queryByText(/Feb 20/)).not.toBeInTheDocument();
  });

  it("finishes a task given to the reader from its card, and reads the feed again", async () => {
    let done = false;
    const sent: unknown[] = [];
    const task = buildTask({
      id: 4,
      completed_at: null,
      assignees: [buildTaskAssignee({ id: READER.id })],
    });
    server.use(
      communityHttp.get("/activity", () =>
        HttpResponse.json({
          items: [
            buildActivityEntry({
              verbs: ["edited"],
              latest_changed: ["assignees"],
              editable: true,
              task: done ? { ...task, completed_at: "2026-01-16T00:00:00.000Z" } : task,
            }),
          ],
          page: 1,
          page_size: 10,
          has_next: false,
        })
      ),
      communityHttp.patch("/tasks/4", async ({ request }) => {
        sent.push(await request.json());
        done = true;
        return HttpResponse.json(task);
      })
    );
    const user = userEvent.setup();
    renderFeed();

    await user.click(await screen.findByRole("button", { name: "Mark done" }));
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Mark done" })).not.toBeInTheDocument()
    );
    expect(sent).toEqual([expect.objectContaining({ status_category: "done" })]);
  });

  it("keeps an approval's buttons beside a newer comment", async () => {
    stubFeed(
      buildActivityEntry({
        verbs: ["commented"],
        task: buildTask({
          completed_at: null,
          approvals: [
            {
              id: 1,
              approver: buildTaskAssignee({ id: READER.id }),
              answer: null,
              answered_at: null,
              created_by: 8,
              created_by_kind: "member",
              created_by_install: null,
            },
          ],
        }),
        comment: { id: 5, content: "Is this the last one?", author: null, reactions: [] },
      })
    );
    renderFeed();

    expect(await screen.findByText("Is this the last one?")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Approve" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Request changes" })).toBeEnabled();
  });

  it("names an all-day event's own day, and offers no comments where it has none", async () => {
    stubFeed(
      buildActivityEntry({
        entity_type: "calendar_event",
        entity_id: 9,
        title: "Fair",
        verbs: ["created"],
        commentable: false,
        event: {
          start_at: "2027-01-09T00:00:00.000Z",
          end_at: "2027-01-10T00:00:00.000Z",
          all_day: true,
          rsvp_status: null,
        },
      })
    );
    renderFeed();

    expect(await screen.findByText(/Jan 9, 2027/)).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Comments" })).not.toBeInTheDocument();
  });

  it("answers an invitation from its card", async () => {
    const sent: unknown[] = [];
    stubFeed(
      buildActivityEntry({
        entity_type: "calendar_event",
        entity_id: 9,
        title: "Blending day",
        tool: "calendar",
        verbs: ["created"],
        event: {
          start_at: "2027-01-09T10:00:00.000Z",
          end_at: "2027-01-09T11:00:00.000Z",
          all_day: false,
          rsvp_status: "pending",
        },
      })
    );
    server.use(
      communityHttp.patch("/calendar-events/9/rsvp", async ({ request }) => {
        sent.push(await request.json());
        return HttpResponse.json({});
      })
    );
    const user = userEvent.setup();
    renderFeed();

    await user.click(await screen.findByRole("button", { name: "Respond" }));
    await user.click(await screen.findByRole("menuitem", { name: "Maybe" }));
    await waitFor(() => expect(sent).toEqual([{ rsvp_status: "tentative" }]));
  });

  it("shows nothing of the last place's activity while the next one's arrives", async () => {
    let release = () => {};
    const arrived = new Promise<void>((resolve) => {
      release = resolve;
    });
    server.use(
      communityHttp.get("/activity", async ({ request }) => {
        const toolId = new URL(request.url).searchParams.get("tool_id");
        // The second place's feed is held until the first has been looked for.
        if (toolId === "2") await arrived;
        const items = toolId === "1" ? [buildActivityEntry({ title: "The first project's" })] : [];
        return HttpResponse.json({ items, page: 1, page_size: 10, has_next: false });
      })
    );
    const user = userEvent.setup();

    renderPage(MovingFeed, {
      communities: { activeCommunityId: 1, activeCommunity: buildCommunity({ id: 1 }) },
    });
    await screen.findByText("The first project's");
    await user.click(screen.getByRole("button", { name: "Next project" }));

    expect(screen.queryByText("The first project's")).not.toBeInTheDocument();
    release();
    expect(
      await screen.findByText("Nobody else has changed anything here this week.")
    ).toBeInTheDocument();
  });
});
