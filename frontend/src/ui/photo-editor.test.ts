import { describe, expect, it } from "vitest";

import {
  colorOf,
  flipped,
  NO_EDITS,
  type PhotoEdits,
  readEdits,
  reshape,
  turnedLeft,
} from "@/ui/photo-editor";

const crop = { x: 0.1, y: 0.2, w: 0.5, h: 0.4 };
const near = (edits: PhotoEdits) => ({
  ...edits,
  crop: {
    x: expect.closeTo(edits.crop.x),
    y: expect.closeTo(edits.crop.y),
    w: expect.closeTo(edits.crop.w),
    h: expect.closeTo(edits.crop.h),
  },
});

describe("a picture's edits", () => {
  it("turn and flip the crop with the picture, and come back round", () => {
    const edits: PhotoEdits = { ...NO_EDITS, crop, straighten: 10 };
    const once = turnedLeft(edits);
    expect(once.turns).toBe(3);
    expect(once.crop).toEqual({ x: 0.2, y: 0.4, w: 0.4, h: 0.5 });
    const around = [1, 2, 3].reduce((turned) => turnedLeft(turned), once);
    expect(around).toEqual(near(edits));

    const mirrored = flipped(edits);
    expect(mirrored.straighten).toBe(-10);
    expect(mirrored.crop.x).toBeCloseTo(0.4);
    expect(flipped(mirrored)).toEqual(near(edits));
    // Mirrored, a turn to the left goes the other way round the picture.
    expect(turnedLeft(mirrored).turns).toBe(1);
  });

  it("keep a cropped area inside the picture, and to its shape", () => {
    expect(reshape(crop, { x: 0, y: 0 }, 1, -1, null)).toEqual({ ...crop, x: 0.5, y: 0 });
    expect(reshape(crop, { x: 1, y: 1 }, 0.2, 0.1, null)).toEqual({
      x: 0.1,
      y: 0.2,
      w: expect.closeTo(0.7),
      h: expect.closeTo(0.5),
    });
    // Square, dragged past the edge: as big as fits, from the corner held.
    const square = reshape(crop, { x: 1, y: 1 }, 2, 0, 1);
    expect(square).toEqual({ x: 0.1, y: 0.2, w: expect.closeTo(0.8), h: expect.closeTo(0.8) });
    // Dragged in on one side only, it still shrinks.
    expect(reshape({ ...crop, h: 0.5 }, { x: -1, y: 1 }, 0.1, 0, 1).w).toBeCloseTo(0.4);
    // Shrunk as far as it goes, a shape wider than tall (a square on a
    // portrait picture) keeps both sides at the smallest a crop is, so it
    // opens again as it was saved.
    const smallest = reshape({ x: 0, y: 0, w: 0.6, h: 0.4 }, { x: 1, y: 1 }, -1, 0, 1.5);
    expect(smallest).toEqual({ x: 0, y: 0, w: expect.closeTo(0.075), h: expect.closeTo(0.05) });
    expect(readEdits({ ...NO_EDITS, crop: smallest })).toEqual(
      near({ ...NO_EDITS, crop: smallest })
    );
  });

  it("change no color until one is asked for, and take stored values only in range", () => {
    expect(colorOf(NO_EDITS)).toBeNull();
    expect(colorOf({ ...NO_EDITS, filter: "mono", filterStrength: 0 })).toBeNull();
    const mono = colorOf({ ...NO_EDITS, filter: "mono" }) as number[];
    const [r, g, b] = [0, 4, 8].map((row) => mono[row] * 200 + mono[row + 1] * 40 + mono[row + 3]);
    expect(r).toBeCloseTo(g);
    expect(g).toBeCloseTo(b);

    expect(
      readEdits({
        turns: 9,
        crop: { x: 2, w: "wide" },
        brightness: Number.NaN,
        filter: "x",
        shape: "line",
      })
    ).toEqual(near({ ...NO_EDITS, turns: 3, crop: { x: 0.95, y: 0, w: 0.05, h: 1 } }));
    // A shape the gallery offers is kept; a rectangle is the crop itself.
    expect(readEdits({ shape: "heart" }).shape).toBe("heart");
    expect(readEdits({ shape: "rect" }).shape).toBeNull();
  });
});
