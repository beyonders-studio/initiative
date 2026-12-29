import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { buildProjectTaskStatus, buildTaskType } from "@/__tests__/factories";
import { communityHttp } from "@/__tests__/helpers/communityHttp";
import { server } from "@/__tests__/helpers/msw-server";
import { renderWithProviders } from "@/__tests__/helpers/render";
import { ActorKind, type TaskApprovalAnswer } from "@/api/generated/initiativeAPI.schemas";
import { DetailLayoutView } from "@/ui/layouts/DetailLayoutView";

import { blankTask, TASK_DETAIL, taskFillContext } from "./taskLayout";

const APPROVER = 7;

/** A task asking `APPROVER` to approve it, drawn for them while its
 *  conversation is `locked` or open; what they answer lands in `sent`. */
const draw = (locked: boolean) => {
  const sent: TaskApprovalAnswer[] = [];
  const task = {
    ...blankTask(1, buildProjectTaskStatus(), buildTaskType()),
    id: 4,
    created_at: "2026-12-01T09:00:00Z",
    updated_at: "2026-12-01T09:00:00Z",
    approvals: [
      {
        id: 3,
        approver: {
          id: APPROVER,
          username: "reviewer",
          discriminator: 1,
          display_name: "Reviewer",
          avatar_url: null,
          status: "active" as const,
        },
        answer: null,
        answered_at: null,
        created_by: 1,
        created_by_kind: ActorKind.member,
        created_by_install: null,
      },
    ],
  };
  server.use(
    communityHttp.get("/comments", () =>
      HttpResponse.json({ comments: [], next_cursor: null, locked, can_moderate: false })
    ),
    communityHttp.put("/tasks/:id/approval", async ({ request }) => {
      sent.push((await request.json()) as TaskApprovalAnswer);
      return HttpResponse.json(task);
    })
  );
  renderWithProviders(
    <DetailLayoutView
      detail={TASK_DETAIL}
      item={task}
      layout={{ main: [{ type: "field", props: { field: "approvals" } }], side: [] }}
      context={{ ...taskFillContext(1), currentUserId: APPROVER }}
    />
  );
  return sent;
};

describe("a task's approvals", () => {
  it("answers with a comment while the task's conversation is open", async () => {
    const sent = draw(false);
    const user = userEvent.setup();

    await user.type(await screen.findByLabelText("Add a comment (optional)"), "Looks good");
    await user.click(screen.getByRole("button", { name: "Approve" }));

    await waitFor(() => expect(sent).toEqual([{ answer: "approved", comment: "Looks good" }]));
  });

  it("answers without a comment while the task's conversation is locked", async () => {
    const sent = draw(true);
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Approve" }));

    await waitFor(() => expect(sent).toEqual([{ answer: "approved", comment: null }]));
    expect(screen.queryByLabelText("Add a comment (optional)")).not.toBeInTheDocument();
  });
});
