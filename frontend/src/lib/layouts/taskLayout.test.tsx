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

describe("a task's approvals", () => {
  it("answers without a comment while the task's conversation is locked", async () => {
    let sent: TaskApprovalAnswer | null = null;
    server.use(
      communityHttp.get("/comments", () =>
        HttpResponse.json({ comments: [], next_cursor: null, locked: true, can_moderate: false })
      ),
      communityHttp.put("/tasks/:id/approval", async ({ request }) => {
        sent = (await request.json()) as TaskApprovalAnswer;
        return HttpResponse.json(task);
      })
    );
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
    const user = userEvent.setup();
    renderWithProviders(
      <DetailLayoutView
        detail={TASK_DETAIL}
        item={task}
        layout={{ main: [{ type: "field", props: { field: "approvals" } }], side: [] }}
        context={{ ...taskFillContext(1), currentUserId: APPROVER }}
      />
    );

    const approve = await screen.findByRole("button", { name: "Approve" });
    await waitFor(() =>
      expect(screen.queryByLabelText("Add a comment (optional)")).not.toBeInTheDocument()
    );
    await user.click(approve);

    await waitFor(() => expect(sent).toEqual({ answer: "approved", comment: null }));
  });
});
