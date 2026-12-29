import { describe, expect, it } from "vitest";

import { type Piece, placeOnPages } from "@/ui/editor/page-flow";

const ROOM = { height: 100, between: 30 };

/** Pieces one under another, each `height` px tall. */
const stack = (...pieces: (Partial<Piece> & { height: number })[]): Piece[] => {
  let top = 0;
  return pieces.map(({ height, ...piece }) => {
    const placed = { ...piece, top, bottom: top + height };
    top += height;
    return placed;
  });
};

/** A paragraph of `count` lines of 10px, from `top`. */
const paragraph = (count: number, top = 0): Partial<Piece> & { height: number } => ({
  height: count * 10,
  lines: () => Array.from({ length: count }, (_, line) => top + line * 10),
});

describe("placeOnPages", () => {
  it("moves what does not fit to the next page", () => {
    const { places, pages } = placeOnPages(stack({ height: 60 }, { height: 60 }), ROOM);
    expect(places.map(({ push }) => push)).toEqual([0, 70]);
    expect(pages.map(({ top }) => top)).toEqual([0, 130]);
  });

  it("parts a paragraph between its lines, over as many pages as it takes", () => {
    const { places, pages } = placeOnPages(stack(paragraph(25)), ROOM);
    expect(places[0]).toEqual({
      page: 0,
      push: 0,
      cuts: [
        { line: 10, by: 30 },
        { line: 20, by: 30 },
      ],
    });
    expect(pages).toHaveLength(3);
  });

  it("leaves at least two lines of a paragraph on each side", () => {
    // Room for one line: it starts on the next page.
    const start = placeOnPages(stack({ height: 90 }, paragraph(5, 90)), ROOM);
    expect(start.places[1]).toMatchObject({ push: 40, cuts: [] });
    // All but one line fits: two go on.
    const end = placeOnPages(stack({ height: 60 }, paragraph(5, 60)), ROOM);
    expect(end.places[1].cuts).toEqual([{ line: 3, by: 40 }]);
  });

  it("keeps a heading with what follows it", () => {
    const { places } = placeOnPages(
      stack({ height: 70 }, { height: 20, keepNext: true }, { height: 50 }),
      ROOM
    );
    expect(places.map(({ push }) => push)).toEqual([0, 60, 0]);
  });

  it("starts a page after a break, once for breaks in a row", () => {
    const { places, pages } = placeOnPages(
      stack(
        { height: 10 },
        { height: 0, breaksPage: true },
        { height: 0, breaksPage: true },
        { height: 10 }
      ),
      ROOM
    );
    expect(pages).toHaveLength(2);
    expect(places[3].page).toBe(1);
  });

  it("leaves room for a table's header above the row that starts a page", () => {
    const row = { height: 40, header: 20 };
    const { places, pages } = placeOnPages(
      stack({ height: 20, keepNext: true }, row, row, row, row, { height: 90, header: 20 }),
      ROOM
    );
    // Two rows under the header on each page, and one too tall to share one.
    expect(places.map(({ page, push, header }) => [page, push, header])).toEqual([
      [0, 0, undefined],
      [0, 0, undefined],
      [0, 0, undefined],
      [1, 50, 20],
      [1, 0, undefined],
      [2, 30, undefined],
    ]);
    expect(pages.map(({ top }) => top)).toEqual([0, 130, 260]);
  });

  it("makes a page taller for what cannot part", () => {
    const { places, pages } = placeOnPages(
      stack({ height: 20 }, { height: 250 }, { height: 20 }),
      ROOM
    );
    expect(pages).toEqual([
      { top: 0, height: 100 },
      { top: 130, height: 250 },
      { top: 410, height: 100 },
    ]);
    expect(places.map(({ page }) => page)).toEqual([0, 1, 2]);
  });

  it("gives a tall header and footer room, the first page's apart", () => {
    const taken = [
      { above: 40, below: 0 },
      { above: 10, below: 20 },
    ] as const;
    const { places, pages } = placeOnPages(stack({ height: 60 }, { height: 70 }, { height: 10 }), {
      ...ROOM,
      taken,
    });
    expect(pages).toEqual([
      { top: 0, height: 60, above: 40, below: 0 },
      { top: 100, height: 70, above: 10, below: 20 },
      { top: 230, height: 70, above: 10, below: 20 },
    ]);
    expect(places.map(({ page }) => page)).toEqual([0, 1, 2]);
  });

  it("keeps a footnote on its number's page, whose text ends above it", () => {
    // A note takes 4px over it, and a page's first 17px more.
    const { places, pages } = placeOnPages(
      stack({ height: 50, notes: [{ at: 5, height: 20 }] }, { height: 20 }),
      ROOM
    );
    expect(places.map(({ page }) => page)).toEqual([0, 1]);
    expect(pages.map(({ noted = 0 }) => noted)).toEqual([41, 0]);

    const moved = placeOnPages(stack({ ...paragraph(10), notes: [{ at: 75, height: 20 }] }), ROOM);
    expect(moved.places[0]).toMatchObject({ cuts: [{ line: 7 }], notes: [1] });
    expect(moved.pages.map(({ noted = 0 }) => noted)).toEqual([0, 41]);
  });
});
