import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { TableNode } from "./TableNode";

describe("TableNode", () => {
  it("draws a header column's cells as the names of their rows, wrapping", () => {
    render(
      <TableNode
        node={{
          kind: "table",
          columns: [
            { key: "name", label: "", header: true },
            { key: "value", label: "" },
          ],
          rows: [{ name: "Status", value: "Waiting on the venue to confirm the date" }],
        }}
      />
    );

    expect(screen.getByRole("rowheader", { name: "Status" })).toBeInTheDocument();
    expect(screen.getByRole("cell")).not.toHaveClass("truncate");
  });
});
