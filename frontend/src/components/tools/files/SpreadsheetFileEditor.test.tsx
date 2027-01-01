/**
 * The spreadsheet editor's grid.
 *
 * A hidden row or column is not drawn. The virtualizer keeps a hidden line in its layout at zero size, so the
 * lines after it sit at the right offsets. Drawing it anyway puts its cells
 * at the same offset as the next line's, which is what
 * https://github.com/beyonders-studio/initiative/issues/1562 showed: hiding a row
 * left its text painted on top of the row below.
 *
 * The virtualizer is stubbed because jsdom gives every element a size of
 * zero, so the real one reports nothing to draw. The stub lays items out
 * from the same `estimateSize` the component supplies — which is where a
 * hidden line's zero height comes from — so what is under test is the
 * component's own decision about what to render.
 *
 * The toolbar is stubbed to count renders: it re-renders whenever the editor
 * body does, so it shows whether a keystroke redrew more than the input.
 */

import { act, fireEvent, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { renderWithProviders } from "@/__tests__/helpers/render";
import type { TableTools } from "@/components/tools/files/spreadsheet/useSpreadsheetTables";
import { FakeWorker, startEngineForTests } from "@/lib/spreadsheet/formula-engine.testing";

const toolbarRenders = vi.hoisted(() => ({
  count: 0,
  table: null as unknown as TableTools,
}));
vi.mock("@/components/tools/files/spreadsheet/SpreadsheetToolbar", () => ({
  SpreadsheetToolbar: ({ table }: { table: TableTools }) => {
    toolbarRenders.count += 1;
    toolbarRenders.table = table;
    return null;
  },
}));

vi.mock("@tanstack/react-virtual", () => ({
  useVirtualizer: (options: { count: number; estimateSize: (index: number) => number }) => {
    const items: { index: number; start: number; size: number; key: number }[] = [];
    let start = 0;
    // Enough of the sheet to cover the rows this test cares about.
    const shown = Math.min(options.count, 20);
    for (let index = 0; index < shown; index += 1) {
      const size = options.estimateSize(index);
      items.push({ index, start, size, key: index });
      start += size;
    }
    return {
      getVirtualItems: () => items,
      getTotalSize: () => start,
      measurementsCache: items,
      measure: () => {},
      scrollToIndex: () => {},
      scrollToOffset: () => {},
      options,
    };
  },
}));

const content = (hidden: Record<string, { hidden: true }>) => ({
  schema_version: 3,
  kind: "spreadsheet",
  sheets: [
    {
      id: "s1",
      name: "Sheet1",
      dimensions: { rows: 20, cols: 4 },
      cells: { "0:0": "Test1", "1:0": "Test2", "2:0": "Test3" },
      columns: {},
      rows: hidden,
      cellStyles: {},
      frozen: { rows: 0, cols: 0 },
    },
  ],
});

const renderSheet = async (
  rows: Record<string, { hidden: true }>,
  props: Partial<Parameters<typeof import("./SpreadsheetFileEditor").SpreadsheetFileEditor>[0]> = {}
) => {
  const { SpreadsheetFileEditor } = await import("./SpreadsheetFileEditor");
  renderWithProviders(
    <SpreadsheetFileEditor
      initialContent={content(rows) as any}
      onContentChange={() => {}}
      fileTitle="Sheet"
      readOnly={false}
      {...props}
    />
  );
};

describe("a hidden row", () => {
  it("is not drawn once hidden, so it cannot land on the row below", async () => {
    await renderSheet({ "1": { hidden: true } });

    expect(screen.queryByText("Test2")).not.toBeInTheDocument();
    // Its neighbours are untouched. ``Test1`` is the focused cell, so it is
    // on screen twice — in the grid and in the formula bar.
    expect(screen.getAllByText("Test1").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Test3").length).toBeGreaterThan(0);
  });
});

describe("a cell being edited", () => {
  it("redraws only its input as it is typed, and takes a clicked cell into the formula", async () => {
    startEngineForTests();
    vi.stubGlobal("Worker", FakeWorker);
    await renderSheet({});

    fireEvent.doubleClick(screen.getByText("Test2"));
    const input = document.activeElement as HTMLInputElement;
    const renders = toolbarRenders.count;
    fireEvent.change(input, { target: { value: "T" } });
    fireEvent.change(input, { target: { value: "Te" } });
    fireEvent.change(input, { target: { value: "=" } });
    expect(input.value).toBe("=");
    expect(screen.getByLabelText(/^Formula bar/)).toHaveValue("=");
    expect(toolbarRenders.count).toBe(renders);

    fireEvent.mouseDown(screen.getByText("Test1"), { button: 0 });
    expect(input.value).toBe("=A1");

    fireEvent.keyDown(input, { key: "Enter" });
    expect(screen.getByText("…")).toBeInTheDocument();
    act(() => FakeWorker.started[0].answer());
    // A1 itself, and A2 showing what its formula computes.
    expect(screen.getAllByText("Test1")).toHaveLength(2);
    expect(screen.queryByText("Test2")).not.toBeInTheDocument();
  });
});

describe("a cell's history", () => {
  it("is offered on the cell's own menu, for the cell right-clicked", async () => {
    const onCellHistory = vi.fn();
    await renderSheet({}, { onCellHistory });

    fireEvent.contextMenu(screen.getByText("Test3"));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Cell history" }));

    expect(onCellHistory).toHaveBeenCalledWith(
      expect.objectContaining({ sheet: "s1", cell: "2:0", label: "A3" })
    );
    // A formula it held reads as the sheet shows formulas.
    const [{ show }] = onCellHistory.mock.calls[0];
    expect(show("=SUM(`0.0`:`1.0`)")).toBe("=SUM(A1:A2)");
  });

  it("names the cell right-clicked inside a selection, not the selection's focus", async () => {
    const onCellHistory = vi.fn();
    await renderSheet({}, { onCellHistory });

    // A1 to A3 selected, A1 its focus.
    fireEvent.mouseDown(screen.getAllByText("Test1")[0], { button: 0 });
    fireEvent.mouseDown(screen.getByText("Test3"), { button: 0, shiftKey: true });
    fireEvent.contextMenu(screen.getByText("Test2"));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Cell history" }));

    expect(onCellHistory).toHaveBeenCalledWith(
      expect.objectContaining({ sheet: "s1", cell: "1:0", label: "A2" })
    );
  });

  it("is offered nowhere without a way to read it", async () => {
    await renderSheet({});

    fireEvent.contextMenu(screen.getByText("Test3"));
    expect(screen.queryByRole("menuitem", { name: "Cell history" })).not.toBeInTheDocument();
  });

  it("tints a version's changed cells in the colour each is given", async () => {
    const tint = "rgba(217, 119, 6, 0.2)";
    await renderSheet({}, { readOnly: true, marks: { s1: { "1:0": tint } } });

    expect(screen.getByText("Test2").parentElement).toHaveStyle({ backgroundColor: tint });
    expect(screen.getByText("Test3").parentElement).not.toHaveStyle({ backgroundColor: tint });
  });
});

describe("a table", () => {
  const fillOf = (text: string) =>
    (screen.getAllByText(text).at(-1)?.closest("[style*=background]") as HTMLElement | null)?.style
      .backgroundColor;

  it("is made of the filled cells round the active one, previewed first, and taken off", async () => {
    await renderSheet({});
    fireEvent.mouseDown(screen.getByText("Test2"), { button: 0 });
    expect(toolbarRenders.table.current).toBeNull();

    act(() =>
      toolbarRenders.table.preview({ ...toolbarRenders.table.format, style: "header-gray" })
    );
    const previewed = fillOf("Test3");
    act(() => toolbarRenders.table.preview(null));
    expect(toolbarRenders.table.current).toBeNull();

    act(() => toolbarRenders.table.pick("header-gray"));
    expect(toolbarRenders.table.current).toMatchObject({
      cell: "0:0",
      rows: 3,
      cols: 1,
      style: "header-gray",
      headerRow: true,
      rowStripes: true,
    });
    expect(fillOf("Test3")).toBe(previewed);

    act(() => toolbarRenders.table.remove());
    expect(toolbarRenders.table.current).toBeNull();
    expect(screen.getByText("Test3")).toBeInTheDocument();
  });

  it("sorts between its header and its total, and grows by a row added after its last", async () => {
    await renderSheet(
      {},
      {
        initialContent: {
          schema_version: 3,
          kind: "spreadsheet",
          sheets: [
            {
              id: "s1",
              name: "Sheet1",
              dimensions: { rows: 20, cols: 4 },
              cells: { "0:0": "zz", "1:0": "b", "2:0": "c", "3:0": "a", "4:0": "aa", "2:1": "n" },
              tables: { t: { cell: "1:0", rows: 4, cols: 1, headerRow: true, totalRow: true } },
            },
          ],
        } as any,
      }
    );
    const column = () => screen.getByRole("grid").textContent?.match(/zz|aa|[abcn]/g);
    fireEvent.contextMenu(screen.getByRole("button", { name: "A" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Sort A → Z" }));
    expect(column()).toEqual(["zz", "b", "a", "n", "c", "aa"]);

    fireEvent.mouseDown(screen.getByText("aa"), { button: 0 });
    act(() => toolbarRenders.table.toggle("totalRow", false));
    fireEvent.contextMenu(screen.getByRole("button", { name: "5" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Insert row below" }));
    expect(toolbarRenders.table.current).toMatchObject({ cell: "1:0", rows: 5 });
  });

  it("is resized to a selection begun in it, and takes in a row typed right under it", async () => {
    await renderSheet({});
    act(() => toolbarRenders.table.pick("header-gray"));
    // Dragged out past its edge, the selection is where it can reach to.
    fireEvent.mouseDown(screen.getByText("Test3"), { button: 0 });
    fireEvent.keyDown(screen.getByRole("grid"), { key: "ArrowRight", shiftKey: true });
    expect(toolbarRenders.table.current).not.toBeNull();
    act(() => toolbarRenders.table.resize?.());
    expect(toolbarRenders.table.current).toMatchObject({ cell: "2:0", rows: 1, cols: 2 });

    fireEvent.mouseDown(screen.getByText("Test3"), { button: 0 });
    fireEvent.keyDown(screen.getByRole("grid"), { key: "ArrowDown" });
    fireEvent.keyDown(screen.getByRole("grid"), { key: "x" });
    fireEvent.keyDown(document.activeElement as HTMLElement, { key: "Enter" });
    fireEvent.mouseDown(screen.getByText("x"), { button: 0 });
    expect(toolbarRenders.table.current).toMatchObject({ rows: 2 });
  });
});

describe("a table's filters", () => {
  const withTable = {
    ...content({}).sheets[0],
    cells: { "0:0": "Item", "1:0": "Tea", "2:0": "Coffee", "3:0": "Tea" },
    tables: {
      t1: { cell: "0:0", rows: 4, cols: 1, name: "Loot", headerRow: true, filterButtons: true },
    },
    filterPanels: { p1: { cell: "5:1", rows: 5, cols: 2, table: "t1", column: 0, title: "Pick" } },
  };
  const rowsWith = (text: string) => screen.queryAllByText(text, { ignore: "button" }).length;

  it("hide the rows a value's tick is taken from, and a panel's button brings them back", async () => {
    await renderSheet({}, { initialContent: { ...content({}), sheets: [withTable] } as any });
    expect(rowsWith("Coffee")).toBe(1);

    fireEvent.click(screen.getByRole("button", { name: "Filter Item" }));
    fireEvent.click(await screen.findByRole("checkbox", { name: "Coffee" }));
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    expect(rowsWith("Coffee")).toBe(0);
    expect(rowsWith("Tea")).toBe(2);

    const panel = within(screen.getByRole("region", { name: "Pick" }));
    fireEvent.click(panel.getByRole("button", { name: "Coffee" }));
    expect(rowsWith("Coffee")).toBe(1);
    expect(rowsWith("Tea")).toBe(0);
  });
});
