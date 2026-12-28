import { describe, expect, it } from "vitest";

import {
  buildCollectionFile,
  buildPropertyDefinition,
  buildPropertySummary,
} from "@/__tests__/factories";
import { PropertyType } from "@/api/generated/initiativeAPI.schemas";
import type { LayoutNode } from "@/ui/layouts/tree";

import { cardLines, collectionFileFields } from "./files";

const caption = buildPropertyDefinition({
  id: 21,
  name: "Caption",
  owner: "collection",
  owner_id: 5,
});
const price = buildPropertyDefinition({ id: 22, name: "Price", type: PropertyType.currency });
const stock = buildPropertyDefinition({
  id: 23,
  name: "Stock",
  type: PropertyType.counter,
  counter: { step: 1, min: 0, max: null, initial: 4, look: "number" },
});
const fields = collectionFileFields([caption], [price, stock]);

const file = buildCollectionFile({
  name: "Harbour",
  collection_properties: [
    buildPropertySummary({ property_id: 21, name: "Caption", value: "Dusk" }),
  ],
  properties: [buildPropertySummary({ property_id: 22, name: "Price", value: null })],
});

const field = (id: string): LayoutNode => ({ type: "field", props: { field: id } });

describe("collectionFileFields", () => {
  it("reads a collection's field from the file's values there, a property from its own", () => {
    expect(fields.get("name")?.value(file)).toBe(file);
    expect(fields.get("property:21")?.value(file)).toMatchObject({ value: "Dusk" });
    // An empty value is no value, but a counter the file has never held
    // holds its initial value.
    expect(fields.get("property:22")?.value(file)).toBeNull();
    expect(fields.get("property:23")?.value(file)).toMatchObject({
      property_id: 23,
      value: null,
      counter: { initial: 4 },
    });
  });
});

describe("cardLines", () => {
  it("counts a line for each field holding a value, and one for a row of them", () => {
    const card: LayoutNode = {
      type: "card",
      children: [
        field("name"),
        field("property:21"),
        field("property:22"),
        { type: "stack", props: { direction: "row" }, children: [field("type"), field("size")] },
      ],
    };
    expect(cardLines(card, file, fields)).toBe(3);
    // A file in a folder has the folders under its name.
    expect(cardLines(card, { ...file, folder_id: 4 }, fields)).toBe(4);
  });

  it("counts a row as tall as its tallest part, properties in it sharing its line", () => {
    const row: LayoutNode = {
      type: "stack",
      props: { direction: "row" },
      children: [
        { type: "properties" },
        { type: "stack", children: [field("name"), field("property:21")] },
      ],
    };
    expect(cardLines(row, { ...file, properties: file.collection_properties }, fields)).toBe(2);
  });
});
