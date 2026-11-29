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
        fields: ["title", "priority"].map((name) => ({
          name,
          type: name === "priority" ? "enum" : "text",
          kind: "text",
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

function Harness({ initial }: { initial: QueryBuildRequest }) {
  const [spec, setSpec] = useState(initial);
  held = spec;
  return (
    <QueryBuilder
      spec={spec}
      onChange={setSpec}
      initiativeId={7}
      spreadsheets={[]}
      plugins={[]}
      names={spec.columns.map((column) => column.alias || column.field)}
    />
  );
}

const mount = (initial: QueryBuildRequest) => {
  renderWithProviders(<Harness initial={initial} />);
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

    await user.click(within(section).getByRole("button", { name: /add filter/i }));
    await user.type(within(section).getByRole("spinbutton"), "3");

    await waitFor(() => expect(held.having).toEqual([{ field: "count", op: "gt", value: "3" }]));
  });

  it.each([
    ["nothing is counted", [{ field: "priority" }]],
    ["nothing is grouped", [COUNT_ALL]],
  ])("is not offered while %s", (_while, columns) => {
    mount({ ...BY_PRIORITY, columns, group_by: [] } as QueryBuildRequest);
    expect(screen.queryByText("Only groups where")).not.toBeInTheDocument();
  });
});
