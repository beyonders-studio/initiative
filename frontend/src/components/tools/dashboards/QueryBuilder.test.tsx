/**
 * What the builder describes beyond columns and filters: the order, how many
 * rows, counting different values, and a condition on each group's count.
 *
 * Driven through a harness that holds the description the way the dialog
 * does, so each choice is made against what the last one produced.
 */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse } from "msw";
import { useState } from "react";
import { beforeEach, describe, expect, it } from "vitest";

import { communityHttp } from "@/__tests__/helpers/communityHttp";
import { server } from "@/__tests__/helpers/msw-server";
import { renderWithProviders } from "@/__tests__/helpers/render";
import type { QueryBuildRequest } from "@/api/generated/initiativeAPI.schemas";

import { QueryBuilder } from "./QueryBuilder";

const COUNT_ALL = { field: "*", aggregate: "count", alias: "count" };

/** By priority, counted: the shape most of these start from. */
const BY_PRIORITY = {
  dataset: "tasks",
  columns: [{ field: "priority" }, COUNT_ALL],
  where: [],
  group_by: ["priority"],
} as QueryBuildRequest;

beforeEach(() => {
  server.use(
    communityHttp.get("/fields/:dataset", ({ params }) =>
      HttpResponse.json({
        dataset: params.dataset,
        fields: ["title", "priority", "due_date"].map((name) => ({
          name,
          type: name === "priority" ? "enum" : name === "due_date" ? "date" : "text",
          kind: name === "due_date" ? "date" : "text",
          ops: ["eq"],
          multiple: false,
          sortable: true,
          options: [],
        })),
        relations: [],
        default_filters: [],
      })
    )
  );
});

/** The description as it last stood. */
let held: QueryBuildRequest;

/** The server's names for these columns, as it would answer: a column with no
 *  alias of its own goes by its field, or by its field and its aggregate. */
const answered = (spec: QueryBuildRequest) =>
  spec.columns.map(
    (column) =>
      column.alias || (column.aggregate ? `${column.field}_${column.aggregate}` : column.field)
  );

function Harness({
  initial,
  pending,
  dashboardControls,
}: {
  initial: QueryBuildRequest;
  pending: boolean;
  dashboardControls: boolean;
}) {
  const [spec, setSpec] = useState(initial);
  held = spec;
  return (
    <QueryBuilder
      spec={spec}
      onChange={setSpec}
      initiativeId={7}
      spreadsheets={[]}
      plugins={[]}
      names={pending ? undefined : answered(spec)}
      dashboardControls={dashboardControls}
    />
  );
}

/** The builder over *initial*; *pending* is a server that has not answered for
 *  it yet, and *dashboardControls* a widget on a dashboard. */
const mount = (initial: QueryBuildRequest, pending = false, dashboardControls = false) => {
  renderWithProviders(
    <Harness initial={initial} pending={pending} dashboardControls={dashboardControls} />
  );
  return userEvent.setup();
};

describe("the order and how many rows", () => {
  it("sorts by a column it shows, largest first, and stops where it is told", async () => {
    const user = mount(BY_PRIORITY);

    await user.click(screen.getByRole("combobox", { name: "Sort by" }));
    await user.click(await screen.findByRole("option", { name: "Count" }));
    await waitFor(() => expect(held.order_by).toEqual({ field: "count", descending: true }));

    await user.type(screen.getByRole("spinbutton", { name: "Show at most" }), "5");
    await waitFor(() => expect(held.limit).toBe(5));
  });

  it("drops a sort and a group condition on a column that is removed", async () => {
    const user = mount({
      ...BY_PRIORITY,
      order_by: { field: "count", descending: true },
      having: [{ field: "count", op: "gt", value: "1" }],
    });

    await user.click(screen.getAllByRole("button", { name: "Remove this column" })[1]);

    await waitFor(() => expect(held.columns).toEqual([{ field: "priority" }]));
    expect(held.order_by).toBeNull();
    expect(held.having).toEqual([]);
  });

  it("waits for the server to name the columns before it sorts by one", () => {
    // An earlier answer's names belong to other columns, and sorting by one
    // of them would name a column the statement does not have.
    mount({ ...BY_PRIORITY, order_by: { field: "count", descending: true } }, true);
    const sortBy = screen.getByRole("combobox", { name: "Sort by" });
    expect(sortBy).toBeDisabled();
    expect(sortBy).toHaveTextContent("Loading");
  });
});

describe("counting different values", () => {
  it("is offered for a field and not for rows, which have no values to tell apart", async () => {
    const user = mount(BY_PRIORITY);
    const [field, rows] = screen.getAllByRole("combobox", { name: "Show as" });

    await user.click(rows);
    expect(screen.queryByRole("option", { name: "Count unique" })).not.toBeInTheDocument();
    await user.keyboard("{Escape}");

    await user.click(field);
    await user.click(await screen.findByRole("option", { name: "Count unique" }));
    await waitFor(() => expect(held.columns[0]?.aggregate).toBe("count_distinct"));
  });
});

describe("a condition on each group", () => {
  it("is offered once something is counted, and asks about the count by its name", async () => {
    const user = mount(BY_PRIORITY);
    const section = screen.getByText("Only groups where").closest("section") as HTMLElement;

    await user.click(await within(section).findByRole("button", { name: /add filter/i }));
    await user.type(within(section).getByRole("spinbutton"), "3");

    await waitFor(() => expect(held.having).toEqual([{ field: "count", op: "gt", value: "3" }]));
  });

  it("goes with the grouping, rather than narrowing the answer out of sight", async () => {
    const user = mount({ ...BY_PRIORITY, having: [{ field: "count", op: "gt", value: "5" }] });

    await user.click(screen.getAllByRole("button", { name: "Remove this column" })[0]);

    await waitFor(() => expect(held.columns).toEqual([COUNT_ALL]));
    expect(held.having).toEqual([]);
    expect(screen.queryByText("Only groups where")).not.toBeInTheDocument();
  });

  it("compares the latest of a date as a date", async () => {
    const user = mount({
      ...BY_PRIORITY,
      columns: [{ field: "priority" }, { field: "due_date", aggregate: "max" }],
    });
    const section = screen.getByText("Only groups where").closest("section") as HTMLElement;

    await user.click(await within(section).findByRole("button", { name: /add filter/i }));

    expect(
      within(section).getByRole("spinbutton", { name: "Days from today" })
    ).toBeInTheDocument();
    await waitFor(() =>
      expect(held.having).toEqual([{ field: "due_date_max", op: "gt", value: { relative: 0 } }])
    );
  });

  it.each([
    ["nothing is counted", [{ field: "priority" }]],
    ["nothing is grouped", [COUNT_ALL]],
  ])("is not offered while %s", (_while, columns) => {
    mount({ ...BY_PRIORITY, columns, group_by: [] } as QueryBuildRequest);
    expect(screen.queryByText("Only groups where")).not.toBeInTheDocument();
  });
});

describe("the dashboard's grouping", () => {
  const BY_DUE = {
    ...BY_PRIORITY,
    columns: [{ field: "due_date" }, COUNT_ALL],
  } as QueryBuildRequest;

  it("groups a date by whatever the dashboard's Date grouping says", async () => {
    const user = mount(BY_DUE, false, true);
    await user.click(await screen.findByRole("combobox", { name: "Group dates" }));
    await user.click(await screen.findByRole("option", { name: "Dashboard's grouping" }));
    await waitFor(() => expect(held.columns[0]?.bucket).toBe("grain"));
  });

  it("is not offered off a dashboard", async () => {
    const user = mount(BY_DUE);
    await user.click(await screen.findByRole("combobox", { name: "Group dates" }));
    expect(await screen.findByRole("option", { name: "By week" })).toBeInTheDocument();
    expect(screen.queryByRole("option", { name: "Dashboard's grouping" })).not.toBeInTheDocument();
  });
});
