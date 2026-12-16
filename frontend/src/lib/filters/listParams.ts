/**
 * What every list's `sort` and `conditions` are written from.
 */

import type { FilterCondition } from "@/api/generated/initiativeAPI.schemas";
import type { SortField } from "@/ui/layouts/layoutSet";
import type { PropertyFilterCondition } from "@/ui/properties/PropertyFilter";

/** Fields to order by, first to last, as a list's `sort`. */
export const sortParam = (fields: readonly SortField[]): string | undefined =>
  fields.map(({ field, dir }) => (dir === "desc" ? `-${field}` : field)).join(",") || undefined;

/** Kept conditions on properties, with whatever is not one dropped. */
export const keptProperties = (raw: unknown): PropertyFilterCondition[] =>
  Array.isArray(raw)
    ? (raw as PropertyFilterCondition[]).filter((entry) => typeof entry?.property_id === "number")
    : [];

/** Conditions on properties, as a list's `conditions`. */
export const propertyConditions = (
  properties: readonly PropertyFilterCondition[]
): FilterCondition[] =>
  properties.map(({ property_id, op, value }) => ({
    field: "property_values",
    // Kept as text; the control only ever sets an operator the API has.
    op: op as FilterCondition["op"],
    value: { property_id, value },
  }));
