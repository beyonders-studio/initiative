import type { ClientRect, CollisionDetection, UniqueIdentifier } from "@dnd-kit/core";
import { arrayMove } from "@dnd-kit/sortable";
import { describe, expect, it } from "vitest";

import { type MasonryEntry, makingRoom, pack } from "./MasonryWall";

const entries = [1.5, 0.75, 1, 1.8, 0.6, 1.33, 1, 0.8].map(
  (aspectRatio, index): MasonryEntry => ({ key: index + 1, aspectRatio, render: () => null })
);
const packed = (items: MasonryEntry[]) =>
  pack(items, { columns: 3, columnWidth: 200, gap: 12 }).placements;

describe("makingRoom", () => {
  it("shows the wall as each drop leaves it, and holds still where it shows it", () => {
    const wall = packed(entries);
    const { strategy, collisionDetection } = makingRoom(wall, packed);
    // The wall starts some way into the screen.
    const tiles = new Map<UniqueIdentifier, ClientRect>(
      wall.map(({ entry, left, top, width, height }) => [
        String(entry.key),
        { left: left + 40, top: top + 90, width, height, right: 0, bottom: 0 },
      ])
    );

    entries.forEach((dragged, from) => {
      entries.forEach((over, to) => {
        const placeOf = (index: number) => {
          const moved = strategy({
            activeIndex: from,
            overIndex: to,
            index,
            rects: [],
            activeNodeRect: null,
          });
          return {
            left: wall[index].left + (moved?.x ?? 0),
            top: wall[index].top + (moved?.y ?? 0),
          };
        };
        const dropped = packed(arrayMove(entries, from, to));
        for (const { entry, left, top } of dropped) {
          const place = placeOf(entries.indexOf(entry));
          expect(place.left).toBeCloseTo(left);
          expect(place.top).toBeCloseTo(top);
        }

        // Held where the wall made room for it, it is still dropped there.
        const { left, top } = placeOf(from);
        const [nearest] = collisionDetection({
          active: { id: String(dragged.key) },
          collisionRect: {
            ...(tiles.get(String(dragged.key)) as ClientRect),
            left: left + 40,
            top: top + 90,
          },
          droppableRects: tiles,
          droppableContainers: [...tiles.keys()].map((id) => ({ id })),
          pointerCoordinates: null,
        } as unknown as Parameters<CollisionDetection>[0]);
        expect(nearest.id).toBe(String(over.key));
      });
    });
  });
});
