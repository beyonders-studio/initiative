/**
 * A project's tasks on a time axis. What a drag writes, what a drag across an
 * empty track gives a task with no dates, which dependencies are drawn late,
 * the link a drag from an end of a bar to another row makes, what the keyboard moves,
 * what folds and how it is kept, and that only the rows in view are drawn.
 */
import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { HttpResponse } from "msw";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

import { buildDefaultTaskStatuses, buildTask, buildTaskListResponse } from "@/__tests__/factories";
import { communityHttp } from "@/__tests__/helpers/communityHttp";
import { layOutVirtualList } from "@/__tests__/helpers/layOutVirtualList";
import { server } from "@/__tests__/helpers/msw-server";
import { renderPage } from "@/__tests__/helpers/render";
import type { TaskEdgeRead, TaskListRead } from "@/api/generated/initiativeAPI.schemas";
import { DAY, PX_PER_DAY } from "@/lib/gantt";
import { ContextMenuContent } from "@/ui/context-menu";
import { DropdownMenuItem } from "@/ui/dropdown-menu";

import { ProjectTasksGanttView } from "./ProjectTasksGanttView";

layOutVirtualList((element) => element.dataset.testid === "gantt", {
  height: 600,
  rowHeight: 32,
});

const at = (iso: string) => new Date(`${iso}T09:00:00`).toISOString();

/** `source` waits on `target`. */
const waits = (
  source_id: number,
  target_id: number,
  id = source_id * 1000 + target_id,
  relationship_type: TaskEdgeRead["relationship_type"] = "depends_on"
): TaskEdgeRead => ({ id, source_id, target_id, relationship_type });

/** `source` is part of `target`. */
const partOf = (source_id: number, target_id: number) =>
  ({
    id: -(source_id * 1000 + target_id),
    source_id,
    target_id,
    relationship_type: "part_of",
  }) as TaskEdgeRead;

/** Another project's task, as the task list reads it. */
const theirTask = (overrides: Partial<TaskListRead> = {}) =>
  buildTask({
    id: 99,
    title: "Their task",
    start_date: at("2026-03-01"),
    due_date: at("2026-03-02"),
    project_id: 2,
    project_name: "Other project",
    initiative_id: 1,
    ...overrides,
  });

/** The view over `tasks`, each carrying the `edges` it is an end of; the task
 *  list answers the read of the far ends by id with `others`. */
const mount = (
  tasks: ReturnType<typeof buildTask>[],
  edges: TaskEdgeRead[] = [],
  onReschedule = vi.fn(async (_task: unknown, _dates: unknown) => true),
  others: TaskListRead[] = [],
  taskMenu?: () => ReactNode
) => {
  const asked = vi.fn();
  server.use(
    communityHttp.get("/tasks", ({ request }) => {
      asked(JSON.parse(new URL(request.url).searchParams.get("conditions") ?? "[]"));
      return HttpResponse.json(buildTaskListResponse(others));
    })
  );
  const rows = tasks.map((task) => ({
    ...task,
    relations: edges.filter((edge) => edge.source_id === task.id || edge.target_id === task.id),
  }));
  const view = renderPage(
    () => (
      <ProjectTasksGanttView
        initiativeId={1}
        projectId={1}
        tasks={rows}
        taskStatuses={buildDefaultTaskStatuses(1)}
        scale="week"
        grouping={[]}
        taskHref={(task) => `/tasks/${task.id}`}
        canEditTasks
        onReschedule={onReschedule}
        taskMenu={taskMenu}
      />
    ),
    { initialRoute: "/c/1" }
  );
  return { ...view, onReschedule, asked };
};

/** The ways the open menu offers to link two tasks, or the ones made. */
const ways = (checked?: true) =>
  screen.getAllByRole("menuitemcheckbox", { checked }).map((item) => item.textContent);

describe("ProjectTasksGanttView", () => {
  it("moves a bar's dates by the days it is dragged", async () => {
    const task = buildTask({
      title: "Design",
      start_date: at("2026-03-02"),
      due_date: at("2026-03-04"),
    });
    const { onReschedule } = mount([task]);
    const bar = await screen.findByTitle(/^Design ·/);

    fireEvent.pointerDown(bar, { button: 0, clientX: 100 });
    fireEvent.pointerMove(bar, { clientX: 100 + 2 * PX_PER_DAY.week });
    fireEvent.pointerUp(bar);

    await waitFor(() => expect(onReschedule).toHaveBeenCalledTimes(1));
    const [moved, dates] = onReschedule.mock.calls[0] as unknown as [
      typeof task,
      { start_date: string; due_date: string },
    ];
    expect(moved.id).toBe(task.id);
    expect(dates).toEqual({ start_date: at("2026-03-04"), due_date: at("2026-03-06") });
  });

  it("moves only a bar's end when its end is dragged", async () => {
    const task = buildTask({
      title: "Design",
      start_date: at("2026-03-02"),
      due_date: at("2026-03-04"),
    });
    const { onReschedule } = mount([task]);
    const bar = await screen.findByTitle(/^Design ·/);
    const end = bar.querySelectorAll(":scope > span")[1];

    fireEvent.pointerDown(end, { button: 0, clientX: 100 });
    fireEvent.pointerMove(end, { clientX: 100 + 2 * PX_PER_DAY.week });
    fireEvent.pointerUp(end);

    await waitFor(() => expect(onReschedule).toHaveBeenCalledTimes(1));
    expect(onReschedule.mock.calls[0]?.[1]).toEqual({ due_date: at("2026-03-06") });
  });

  it("opens a bar's menu on a long press, and leaves its task closed", async () => {
    const task = buildTask({
      title: "Design",
      start_date: at("2026-03-02"),
      due_date: at("2026-03-04"),
    });
    const { router } = mount([task], [], undefined, [], () => (
      <ContextMenuContent>
        <DropdownMenuItem>Assign to me</DropdownMenuItem>
      </ContextMenuContent>
    ));
    const bar = await screen.findByTitle(/^Design ·/);

    vi.useFakeTimers();
    try {
      fireEvent.pointerDown(bar, { button: 0, pointerType: "touch", clientX: 100 });
      await act(() => vi.advanceTimersByTimeAsync(800));
      fireEvent.pointerUp(bar, { pointerType: "touch" });
    } finally {
      vi.useRealTimers();
    }
    expect(screen.getByRole("menuitem", { name: "Assign to me" })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/c/1");
  });

  it("gives a task with no dates the days dragged across its track", async () => {
    const task = buildTask({ title: "Someday", start_date: null, due_date: null });
    const { onReschedule } = mount([task]);
    const track = await screen.findByTitle("Drag across the days to give this task dates");

    // A click alone picks nothing.
    fireEvent.pointerDown(track, { button: 0, clientX: 0 });
    fireEvent.pointerUp(track);
    expect(onReschedule).not.toHaveBeenCalled();

    fireEvent.pointerDown(track, { button: 0, clientX: 0 });
    fireEvent.pointerMove(track, { clientX: 3 * PX_PER_DAY.week });
    fireEvent.pointerUp(track);
    await waitFor(() => expect(onReschedule).toHaveBeenCalledTimes(1));
    const [, dates] = onReschedule.mock.calls[0] as unknown as [
      unknown,
      { start_date: string; due_date: string },
    ];
    expect(Math.round((Date.parse(dates.due_date) - Date.parse(dates.start_date)) / DAY)).toBe(3);
  });

  it("draws a dependency late where the task starts before what it waits on ends", async () => {
    const first = buildTask({
      title: "First",
      start_date: at("2026-03-02"),
      due_date: at("2026-03-04"),
    });
    const after = buildTask({
      title: "After",
      start_date: at("2026-03-06"),
      due_date: at("2026-03-07"),
    });
    const early = buildTask({
      title: "Early",
      start_date: at("2026-03-03"),
      due_date: at("2026-03-05"),
    });
    const { container } = mount(
      [first, after, early],
      [waits(after.id, first.id), waits(early.id, first.id)]
    );

    await waitFor(() => expect(container.querySelectorAll("path[marker-end]")).toHaveLength(2));
    const late = [...container.querySelectorAll("path[marker-end]")].map((path) =>
      path.classList.contains("stroke-destructive")
    );
    expect(late).toEqual([false, true]);
  });

  it("makes the task a link is dragged onto wait on, or part of, the one it starts from", async () => {
    const first = buildTask({
      title: "First",
      start_date: at("2026-03-02"),
      due_date: at("2026-03-04"),
    });
    const next = buildTask({
      title: "Next",
      start_date: at("2026-03-05"),
      due_date: at("2026-03-06"),
    });
    const sent = vi.fn();
    server.use(
      communityHttp.post("/relationships", async ({ request }) => {
        sent(await request.json());
        return HttpResponse.json({}, { status: 201 });
      })
    );
    mount([first, next]);
    await screen.findByTitle(/^First ·/);
    const [fromFirst] = screen.getAllByTestId("gantt-link-finish");

    fireEvent.pointerDown(fromFirst, { button: 0, clientX: 0, clientY: 16 });
    // Onto the second row, which is a row's height down.
    fireEvent.pointerMove(fromFirst, { clientX: 40, clientY: 48 });
    fireEvent.pointerUp(fromFirst, { clientX: 40, clientY: 48 });

    expect(await screen.findByText("How is “Next” linked to “First”?")).toBeVisible();
    expect(ways()).toEqual([
      "Starts after it finishes",
      "Finishes after it finishes",
      "Part of it",
    ]);
    fireEvent.click(screen.getByRole("menuitemcheckbox", { name: "Part of it" }));
    await waitFor(() =>
      expect(sent).toHaveBeenCalledWith({
        source: { type: "task", id: next.id },
        relationship_type: "part_of",
        target: { type: "task", id: first.id },
      })
    );

    // From its other end, the row waits for it to start.
    const [start] = screen.getAllByTestId("gantt-link-start");
    fireEvent.pointerDown(start, { button: 0, clientX: 0, clientY: 16 });
    fireEvent.pointerUp(start, { clientX: 40, clientY: 48 });
    fireEvent.click(
      await screen.findByRole("menuitemcheckbox", { name: "Finishes after it starts" })
    );
    await waitFor(() =>
      expect(sent).toHaveBeenLastCalledWith({
        source: { type: "task", id: next.id },
        relationship_type: "finishes_after_start",
        target: { type: "task", id: first.id },
      })
    );
  });

  it("ticks the links already made, and dims the rows a link can't go to", async () => {
    const dates = { start_date: at("2026-03-02"), due_date: at("2026-03-04") };
    const first = buildTask({ title: "First", ...dates });
    const next = buildTask({ title: "Next", start_date: null, due_date: at("2026-03-04") });
    const theirs = { ...buildTask({ title: "Theirs", ...dates }), ownProject: { canEdit: false } };
    mount([first, next, theirs as typeof next], [waits(next.id, first.id)]);
    await screen.findByTitle(/^First ·/);
    const [fromFirst] = screen.getAllByTestId("gantt-link-finish");
    const row = (title: string) =>
      screen.getAllByRole("row").find((each) => each.getAttribute("aria-label")?.startsWith(title));

    fireEvent.pointerDown(fromFirst, { button: 0, clientX: 0, clientY: 16 });
    expect(row("Theirs")).toHaveClass("opacity-40");
    expect(row("Next")).not.toHaveClass("opacity-40");
    fireEvent.pointerMove(fromFirst, { clientX: 40, clientY: 80 });
    fireEvent.pointerUp(fromFirst, { clientX: 40, clientY: 80 });
    expect(screen.queryByRole("menu")).toBeNull();
    // A task with one date has only its finish to be waited for.
    expect(screen.getAllByTestId("gantt-link-start")).toHaveLength(1);

    fireEvent.pointerDown(fromFirst, { button: 0, clientX: 0, clientY: 16 });
    fireEvent.pointerUp(fromFirst, { clientX: 40, clientY: 48 });
    await screen.findByRole("menu");
    expect(ways(true)).toEqual(["Starts after it finishes"]);
  });

  it("moves between rows with the arrows, and a task's dates with Alt", async () => {
    const first = buildTask({
      title: "First",
      start_date: at("2026-03-02"),
      due_date: at("2026-03-04"),
    });
    const second = buildTask({
      title: "Second",
      start_date: at("2026-03-02"),
      due_date: at("2026-03-04"),
    });
    const { onReschedule } = mount([first, second]);
    const rows = await screen.findAllByRole("row");
    expect(rows.map((row) => row.tabIndex)).toEqual([0, -1]);

    rows[0].focus();
    fireEvent.keyDown(rows[0], { key: "ArrowDown" });
    await waitFor(() => expect(screen.getAllByRole("row")[1]).toHaveFocus());

    // Two presses are one move of two days, saved once they stop.
    const focused = screen.getAllByRole("row")[1];
    fireEvent.keyDown(focused, { key: "ArrowRight", altKey: true });
    fireEvent.keyDown(focused, { key: "ArrowRight", altKey: true });
    await waitFor(() => expect(onReschedule).toHaveBeenCalledTimes(1));
    const [moved, dates] = onReschedule.mock.calls[0] as unknown as [
      typeof second,
      { start_date: string; due_date: string },
    ];
    expect(moved.id).toBe(second.id);
    expect(dates).toEqual({ start_date: at("2026-03-04"), due_date: at("2026-03-06") });

    // With Shift as well, only the due date.
    fireEvent.keyDown(focused, { key: "ArrowLeft", altKey: true, shiftKey: true });
    await waitFor(() => expect(onReschedule).toHaveBeenCalledTimes(2));
    expect((onReschedule.mock.calls[1] as unknown as [unknown, unknown])[1]).toEqual({
      due_date: at("2026-03-03"),
    });

    // A move not yet saved is saved before Enter opens the task.
    fireEvent.keyDown(focused, { key: "ArrowRight", altKey: true });
    fireEvent.keyDown(focused, { key: "Enter" });
    expect(onReschedule).toHaveBeenCalledTimes(3);
    expect(onReschedule.mock.calls[2]).toEqual([
      expect.objectContaining({ id: second.id }),
      { start_date: at("2026-03-03"), due_date: at("2026-03-05") },
    ]);
  });

  it("draws only the rows in view", async () => {
    const tasks = Array.from({ length: 300 }, (_, index) =>
      buildTask({ title: `Task ${index}`, start_date: null, due_date: null })
    );
    mount(tasks);
    await screen.findByText("Task 0");
    expect(screen.getAllByRole("row").length).toBeLessThan(50);
    expect(screen.getByRole("treegrid")).toHaveAttribute("aria-rowcount", "300");
  });

  it("changes a link from its arrow, and takes it back", async () => {
    const first = buildTask({
      title: "First",
      start_date: at("2026-03-02"),
      due_date: at("2026-03-04"),
    });
    const after = buildTask({
      title: "After",
      start_date: at("2026-03-06"),
      due_date: at("2026-03-07"),
    });
    const removed = vi.fn();
    const sent = vi.fn();
    server.use(
      communityHttp.post("/relationships", async ({ request }) => {
        sent(await request.json());
        return HttpResponse.json({}, { status: 201 });
      }),
      communityHttp.delete("/relationships/:id", ({ params }) => {
        removed(Number(params.id));
        return new HttpResponse(null, { status: 204 });
      })
    );
    mount([first, after], [waits(after.id, first.id, 7, "finishes_after_finish")]);

    fireEvent.click(await screen.findByTestId("gantt-arrow"));
    expect(await screen.findByText("How is “After” linked to “First”?")).toBeVisible();
    expect(ways()).toHaveLength(4);
    expect(ways(true)).toEqual(["Finishes after it finishes"]);
    fireEvent.click(screen.getByRole("menuitemcheckbox", { name: "Starts after it starts" }));
    await waitFor(() =>
      expect(sent).toHaveBeenCalledWith({
        source: { type: "task", id: after.id },
        relationship_type: "starts_after_start",
        target: { type: "task", id: first.id },
      })
    );

    fireEvent.click(screen.getByTestId("gantt-arrow"));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Remove the link" }));
    await waitFor(() => expect(removed).toHaveBeenCalledWith(7));
  });

  it("moves what waits on a task by as many days, filtered out or not, when asked to", async () => {
    const first = buildTask({
      title: "First",
      start_date: at("2026-03-02"),
      due_date: at("2026-03-04"),
    });
    const after = buildTask({
      title: "After",
      start_date: at("2026-03-06"),
      due_date: at("2026-03-07"),
    });
    const last = buildTask({
      title: "Last",
      start_date: at("2026-03-09"),
      due_date: at("2026-03-10"),
    });
    // The task in the middle of the chain is one the filters hide.
    server.use(communityHttp.get("/tasks/:id", () => HttpResponse.json(after)));
    const { onReschedule } = mount(
      [first, last],
      [waits(after.id, first.id), waits(last.id, after.id)],
      undefined,
      [after]
    );
    const bar = await screen.findByTitle(/^First ·/);

    fireEvent.pointerDown(bar, { button: 0, clientX: 100 });
    fireEvent.pointerMove(bar, { clientX: 100 + 2 * PX_PER_DAY.week });
    // While dragged, what waits on it in view is drawn where it would go too.
    expect(screen.getAllByTestId("gantt-follows")).toHaveLength(1);
    fireEvent.pointerUp(bar);
    expect(screen.queryByTestId("gantt-follows")).toBeNull();
    expect(
      await screen.findByText("2 tasks wait on “First”. Move them later by as many days?")
    ).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Move as well" }));

    await waitFor(() => expect(onReschedule).toHaveBeenCalledTimes(3));
    const moved = onReschedule.mock.calls.map((call) => {
      const [task, dates] = call as unknown as [{ id: number }, { start_date: string }];
      return [task.id, dates.start_date];
    });
    expect(moved).toEqual([
      [first.id, at("2026-03-04")],
      [after.id, at("2026-03-08")],
      [last.id, at("2026-03-11")],
    ]);
    // The project's own task, hidden, is not another project's.
    expect(screen.queryByText("Linked from other projects")).toBeNull();
  });

  it("offers nothing to move when the task's own move is not saved", async () => {
    const first = buildTask({
      title: "First",
      start_date: at("2026-03-02"),
      due_date: at("2026-03-04"),
    });
    const after = buildTask({
      title: "After",
      start_date: at("2026-03-06"),
      due_date: at("2026-03-07"),
    });
    const refused = vi.fn(async (_task: unknown, _dates: unknown) => false);
    mount([first, after], [waits(after.id, first.id)], refused);
    const bar = await screen.findByTitle(/^First ·/);

    fireEvent.pointerDown(bar, { button: 0, clientX: 100 });
    fireEvent.pointerMove(bar, { clientX: 100 + 2 * PX_PER_DAY.week });
    fireEvent.pointerUp(bar);
    await waitFor(() => expect(refused).toHaveBeenCalledTimes(1));
    expect(screen.queryByText(/wait on “First”/)).not.toBeInTheDocument();
  });

  it("picks out the critical path, and draws other projects' linked tasks apart", async () => {
    const first = buildTask({
      title: "First",
      start_date: at("2026-03-02"),
      due_date: at("2026-03-04"),
    });
    const after = buildTask({
      title: "After",
      start_date: at("2026-03-06"),
      due_date: at("2026-03-09"),
    });
    const side = buildTask({
      title: "Side",
      start_date: at("2026-03-02"),
      due_date: at("2026-03-03"),
    });
    // One from another project, filed in this one, whose own link to a task
    // not listed is not drawn.
    const filed = {
      ...buildTask({ title: "Filed", project_id: 3 }),
      ownProject: { canEdit: true },
    };
    const { asked } = mount(
      [first, after, side, filed as typeof side],
      [waits(after.id, first.id), waits(first.id, 99), waits(filed.id, 98)],
      undefined,
      [theirTask()]
    );

    expect(await screen.findByText("Linked from other projects")).toBeVisible();
    expect(screen.getByRole("row", { name: /^Their task, Other project/ })).toBeVisible();
    expect(asked).toHaveBeenCalledWith([{ field: "id", op: "in_", value: [99] }]);
    fireEvent.click(await screen.findByRole("button", { name: "Critical path" }));
    const track = (title: RegExp) => screen.getByTitle(title).closest('[role="gridcell"]');
    await waitFor(() => expect(track(/^Side ·/)).toHaveClass("opacity-30"));
    expect(track(/^After ·/)).not.toHaveClass("opacity-30");
  });

  it("folds every task to the top of its tree and opens them again, as left last time", async () => {
    const dated = { start_date: at("2026-03-02"), due_date: at("2026-03-04") };
    const phase = buildTask({
      title: "Launch",
      ...dated,
      subtask_progress: { completed: 1, total: 2 },
    });
    const post = buildTask({
      title: "Out now",
      ...dated,
      subtask_progress: { completed: 0, total: 1 },
    });
    const answers = buildTask({ title: "Questions", ...dated });
    const copy = buildTask({ title: "Write the copy", ...dated });
    const tasks = [phase, post, answers, copy];
    const edges = [
      partOf(post.id, phase.id),
      partOf(answers.id, phase.id),
      partOf(copy.id, post.id),
    ];
    const titles = () =>
      screen.getAllByRole("row").map((row) => row.getAttribute("aria-label")?.split(",")[0]);

    const first = mount(tasks, edges);
    await screen.findByText("Write the copy");
    // How many of its parts are done, beside it and as far as its bracket fills.
    expect(screen.getByRole("row", { name: /^Launch, .*, 1\/2 subtasks$/ })).toBeVisible();
    expect((await screen.findAllByTestId("gantt-parts-done"))[0]).toHaveStyle({ width: "50%" });

    fireEvent.click(screen.getByRole("button", { name: "Collapse all" }));
    await waitFor(() => expect(titles()).toEqual(["Launch"]));
    // Opening one shows its parts, themselves folded.
    fireEvent.click(screen.getByRole("button", { name: "Show the parts of Launch" }));
    await waitFor(() => expect(titles()).toEqual(["Launch", "Out now", "Questions"]));

    first.unmount();
    mount(tasks, edges);
    await waitFor(() => expect(titles()).toEqual(["Launch", "Out now", "Questions"]));
    fireEvent.click(screen.getByRole("button", { name: "Expand all" }));
    await waitFor(() =>
      expect(titles()).toEqual(["Launch", "Out now", "Write the copy", "Questions"])
    );
  });

  it("folds a group's band, by its heading or the arrow keys", async () => {
    const mine = buildTask({
      title: "Mine",
      start_date: at("2026-03-02"),
      due_date: at("2026-03-04"),
    });
    mount([mine], [waits(mine.id, 99)], undefined, [theirTask()]);
    const heading = await screen.findByRole("button", { name: "Linked from other projects" });

    fireEvent.click(heading);
    await waitFor(() =>
      expect(screen.queryByRole("row", { name: /^Their task/ })).not.toBeInTheDocument()
    );
    const band = heading.closest('[role="row"]') as HTMLElement;
    expect(band).toHaveAttribute("aria-expanded", "false");

    act(() => band.focus());
    fireEvent.keyDown(band, { key: "ArrowRight" });
    expect(await screen.findByRole("row", { name: /^Their task/ })).toBeVisible();
  });

  it("draws a repeating task's coming occurrences on its row", async () => {
    const weekly = buildTask({
      title: "Standup",
      start_date: at("2026-03-02"),
      due_date: at("2026-03-02"),
      recurrence: "FREQ=WEEKLY",
    });
    server.use(
      communityHttp.get("/calendar-entries", () =>
        HttpResponse.json({
          events: [],
          tasks: [],
          task_occurrences: [
            { ...weekly, start_date: at("2026-03-09"), due_date: at("2026-03-09") },
            { ...weekly, start_date: at("2026-03-16"), due_date: at("2026-03-16") },
          ],
        })
      )
    );
    mount([weekly]);
    await waitFor(() => expect(screen.getAllByTestId("gantt-next")).toHaveLength(2));
  });
});
