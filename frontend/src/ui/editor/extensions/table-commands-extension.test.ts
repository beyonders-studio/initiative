import { describe, expect, it } from "vitest";

import { columnDragLimits } from "@/ui/editor/extensions/table-commands-extension";

describe("columnDragLimits", () => {
  it("stops the last column at the page's edge", () => {
    expect(columnDragLimits([100, 200], 1, 401)).toEqual({ room: 100, least: -168, most: 100 });
  });

  it("goes on into the next column, down to its narrowest", () => {
    expect(columnDragLimits([100, 200], 0, 401)).toMatchObject({ room: 100, most: 268 });
    expect(columnDragLimits([200, 200], 0, 401)).toMatchObject({ room: 0, most: 168 });
  });

  it("gives back what rounding a full table's columns added", () => {
    expect(columnDragLimits([214, 214, 214], 0, 641)).toMatchObject({ room: -2, most: 180 });
  });

  it("never widens a table already past the page", () => {
    expect(columnDragLimits([500, 500], 1, 401)).toEqual({ room: 0, least: -468, most: 0 });
  });
});
