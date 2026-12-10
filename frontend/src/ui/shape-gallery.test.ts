import { drawingShapeCatalog } from "@quirekit/drawing-geometry";
import { describe, expect, it } from "vitest";

import ui from "../../public/locales/en/ui.json";

describe("the shape gallery", () => {
  it("names every group and shape it shows", () => {
    const { groups, names } = ui.presetShapes;
    for (const { id, items } of drawingShapeCatalog) {
      expect(groups).toHaveProperty(id);
      for (const [shape] of items) expect(names).toHaveProperty(shape);
    }
  });
});
