/**
 * What every list's `sort` and `conditions` are written from.
 */

import type { FilterCondition } from "@/api/generated/initiativeAPI.schemas";
import type { SortField } from "@/ui/layouts/layoutSet";
import type { PropertyFilterCondition } from "@/ui/properties/PropertyFilter";

/** Fields to order by, first to last, as a list's `sort`. */
export const sortParam = (fields: readonly SortField[]): string | undefined =>
  fields.map(({ field, dir }) => (dir === "desc" ? `-${field}` : field)).join(",") || undefined;

/** Kept conditions on properties and tags, with whatever is not one dropped. */
export const keptProperties = (raw: unknown): PropertyFilterCondition[] =>
  Array.isArray(raw)
    ? raw.filter(
        (entry): entry is PropertyFilterCondition =>
          typeof entry?.property_id === "number" || typeof entry?.tag_id === "number"
      )
    : [];

/** Conditions on properties and tags, as a list's `conditions`. */
export const propertyConditions = (
  properties: readonly PropertyFilterCondition[]
): FilterCondition[] =>
  properties.map((condition) => ({
    ...("tag_id" in condition
      ? { field: "tag_values", value: { tag_id: condition.tag_id, value: condition.value } }
      : {
          field: "property_values",
          value: { property_id: condition.property_id, value: condition.value },
        }),
    // Kept as text; the control only ever sets an operator the API has.
    op: condition.op as FilterCondition["op"],
  }));
