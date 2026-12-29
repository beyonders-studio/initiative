import {
  CounterLook,
  type CounterSettingsInput,
  type CounterSettingsOutput,
  type CurrencyCode,
  type DisplayFrom,
  type FileType,
  type ListLayoutDefinitionInputDisplays,
  type PropertyOption,
  type PropertySummary,
  PropertyType,
  type TagSummary,
} from "@/api/generated/initiativeAPI.schemas";
import { isMemberId, type MemberId } from "@/ui/member-picker";

/**
 * A value an item may hold, as its definition is read: a tool's or a
 * collection's property, a plug-in's own, or a tag that holds a value
 * (`tag`), which an item carries among its tags. Its initiative is named,
 * which a person-valued filter offers the members of; a property names the
 * tool or collection it is of (`owner`, `owner_id`), and whether it is that
 * tool's own (`own`). A plug-in's names neither.
 */
export interface PropertyDefinition {
  id: number;
  name: string;
  type: PropertyType;
  options: PropertyOption[] | null;
  currency: CurrencyCode | null;
  counter: CounterSettingsOutput | null;
  initiative_id?: number | null;
  owner?: string | null;
  owner_id?: number | null;
  own?: boolean;
  tag?: boolean;
}

/** A tag that holds a value, as a definition the property editors, lists and
 *  filters take. */
export const tagDefinition = (
  tag: Omit<TagSummary, "value" | "type"> & { type: PropertyType }
): PropertyDefinition => ({
  id: tag.id,
  name: tag.name,
  type: tag.type,
  options: tag.options,
  currency: tag.currency,
  counter: tag.counter,
  initiative_id: tag.initiative_id ?? undefined,
  tag: true,
});

/** Whether a tag's value is picked from its options, so each is a row. */
export const holdsChoices = (tag: Pick<TagSummary, "type">): boolean =>
  tag.type === PropertyType.select || tag.type === PropertyType.multi_select;

/** Whether a tag on an item is drawn with its value rather than as a chip:
 *  one holding a value not picked from its options. */
export const drawnWithValue = (tag: Pick<TagSummary, "type">): boolean =>
  tag.type !== null && !holdsChoices(tag);

/** A tag an item carries, as the property editors read a value. */
export const tagAsProperty = (tag: TagSummary): PropertySummary & { tag: true } => ({
  property_id: tag.id,
  name: tag.name,
  type: tag.type ?? PropertyType.checkbox,
  owner: null,
  owner_id: null,
  own: false,
  install_id: null,
  key: null,
  options: tag.options,
  currency: tag.currency,
  counter: tag.counter,
  value: tag.value,
  tag: true,
});

/** What holds an item's values: its properties, and its tags. */
export type ValueHolder = {
  properties?: PropertySummary[] | null;
  tags?: TagSummary[] | null;
};

/** The value `definition` names on an item, as the property editors read it:
 *  among its tags where the definition is a tag's. */
export const valueOn = (
  holder: ValueHolder,
  definition: Pick<PropertyDefinition, "id" | "tag">
): PropertySummary | undefined => {
  if (definition.tag) {
    const tag = holder.tags?.find((each) => each.id === definition.id);
    return tag ? tagAsProperty(tag) : undefined;
  }
  return holder.properties?.find((each) => each.property_id === definition.id);
};

/** Who a property belongs to: a tool, by its kind (its properties on the
 *  items inside it, a project's on its tasks, or with `own` its own, on the
 *  tool itself), or a collection (`collection`, on its files). */
export type PropertyOwner = { kind: string; id: number; own?: boolean };

/** The owner a property is created and listed with. */
export const ownerColumns = (
  owner: PropertyOwner | undefined
): { owner?: string; owner_id?: number; own?: boolean } =>
  owner === undefined
    ? {}
    : { owner: owner.kind, owner_id: owner.id, ...(owner.own ? { own: true } : {}) };

/**
 * Slugify a user-entered label into a stable option value slug. Output is
 * lowercase, alphanumeric plus `_` and `-`, trimmed of leading/trailing
 * underscores, and capped at 64 chars. Used both when creating a whole
 * definition (AddPropertyButton) and when appending a single option inline
 * (PropertyInput).
 */
export const slugify = (raw: string): string =>
  raw
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .slice(0, 64);

/** How a scale or a counter is drawn: a scale as a number, five stars or a
 *  bar; a counter as a number, a bar or a clock. */
export type FieldDisplay = Exclude<
  NonNullable<ListLayoutDefinitionInputDisplays>[string],
  DisplayFrom
>;

/** How each way of drawing a scale is offered, in order. */
export const SCALE_DISPLAYS = ["number", "stars", "bar"] as const satisfies FieldDisplay[];

/** How each way of drawing a counter is offered, in order. */
export const COUNTER_DISPLAYS = ["number", "bar", "clock"] as const satisfies FieldDisplay[];

/** A counter's settings with every default filled in. */
export const counterSettings = (settings: CounterSettingsInput | null | undefined) => ({
  step: settings?.step ?? 1,
  min: settings?.min ?? null,
  max: settings?.max ?? null,
  initial: settings?.initial ?? 0,
  look: settings?.look ?? (CounterLook.number as CounterLook),
});

/** `count` held to a counter's bounds. */
export const withinBounds = (settings: CounterSettingsInput | null | undefined, count: number) => {
  const { min, max } = counterSettings(settings);
  return Math.min(
    max ?? Number.POSITIVE_INFINITY,
    Math.max(min ?? Number.NEGATIVE_INFINITY, count)
  );
};

/** What a counter holds: its value, or its initial value where it has none. */
export const counterCount = (settings: CounterSettingsInput | null | undefined, raw: unknown) =>
  numericValue(raw) ?? counterSettings(settings).initial;

/** What a counter holds once it is stepped up or down, within its bounds. */
export const steppedCount = (
  settings: CounterSettingsInput | null | undefined,
  raw: unknown,
  up: boolean
) => {
  const { step } = counterSettings(settings);
  const count = counterCount(settings, raw);
  return withinBounds(settings, up ? count + step : count - step);
};

/** The figure a scale holds, from 0 to 100, or null where it holds none. A
 *  plug-in's may carry a state beside it, as `{value, state}`. */
export const scaleValue = (raw: unknown): number | null => {
  const figure =
    raw !== null && typeof raw === "object" && "value" in raw
      ? (raw as { value: unknown }).value
      : raw;
  const value = numericValue(figure);
  return value === null ? null : Math.min(100, Math.max(0, value));
};

/** The amount a money or number value holds, or null where it holds none. */
export const numericValue = (raw: unknown): number | null => {
  if (typeof raw === "number") return Number.isFinite(raw) ? raw : null;
  if (typeof raw === "string" && raw.trim() !== "") {
    const parsed = Number(raw);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
};

export const typeRequiresOptions = (type: PropertyType): boolean =>
  type === PropertyType.select || type === PropertyType.multi_select;

export const isEmptyPropertyValue = (value: unknown): boolean => {
  if (value === null || value === undefined) return true;
  if (typeof value === "string" && value.trim() === "") return true;
  if (Array.isArray(value) && value.length === 0) return true;
  return false;
};

/**
 * Build a fresh, unique option slug for a label that's about to be appended
 * to a definition's options array. If the straight-slugified value is already
 * in use, append ``-2``, ``-3``, … until we find a free slot. The caller is
 * expected to have already rejected duplicate labels (case-insensitive).
 */
export const buildUniqueOptionSlug = (label: string, existing: PropertyOption[]): string => {
  const base = slugify(label) || "option";
  const used = new Set(existing.map((o) => o.value));
  if (!used.has(base)) return base;
  for (let i = 2; i < 1000; i += 1) {
    const candidate = `${base}-${i}`;
    if (!used.has(candidate)) return candidate;
  }
  // Extremely unlikely; fall back to a timestamp suffix.
  return `${base}-${Date.now()}`;
};

/**
 * Normalize a draft option list for submission. The editor UI only collects a
 * label per option; the stored ``value`` slug is derived here. An option that
 * already carries a value (i.e. loaded from an existing definition) keeps it
 * verbatim so persisted task/file values stay attached; a freshly added
 * option derives its value from the label. Colliding slugs are disambiguated
 * with a numeric suffix, blank rows are dropped.
 */
export const normalizeOptionList = (options: PropertyOption[]): PropertyOption[] => {
  const result: PropertyOption[] = [];
  const used = new Set<string>();
  for (const option of options) {
    const label = option.label.trim() || option.value.trim();
    if (!label) continue;
    let value = option.value.trim() || slugify(label);
    if (!value) continue;
    if (used.has(value)) {
      let i = 2;
      while (used.has(`${value}-${i}`)) i += 1;
      value = `${value}-${i}`;
    }
    used.add(value);
    result.push({ value, label, color: option.color ?? null });
  }
  return result;
};

export const findOptionByLabel = (
  definition: { options?: PropertyOption[] | null },
  label: string
): PropertyOption | undefined => {
  const needle = label.trim().toLowerCase();
  if (!needle) return undefined;
  return (definition.options ?? []).find((option) => option.label.trim().toLowerCase() === needle);
};

/**
 * The values an item's own properties list: the properties of the tool it is
 * in (a task's project's), or a tool's of its own. A collection's properties are the collection's to
 * show and change, and a plug-in's values are drawn as its fields.
 */
export const ownProperties = (summaries: PropertySummary[]): PropertySummary[] =>
  summaries.filter((summary) => summary.install_id === null && summary.owner !== "collection");

/**
 * Extract the item's own values ({@link ownProperties}) that hold something,
 * in the same order they were returned by the server. Used by card chip rows
 * so empty rows are omitted.
 */
export const nonEmptyPropertySummaries = (
  summaries: PropertySummary[] | undefined | null
): PropertySummary[] => {
  if (!summaries) return [];
  return ownProperties(summaries).filter((summary) => !isEmptyPropertyValue(summary.value));
};

/** A person a value names, as the server reads it back: their handle, name
 *  and picture, or their id alone where the reader cannot see them. */
export interface UserValue {
  id: MemberId;
  username?: string | null;
  discriminator?: number | null;
  display_name?: string | null;
  avatar_url?: string | null;
}

/** The person a ``user_reference`` value carries (the server reads it back as
 *  ``{id, display_name, …}``), so a picker can render them without a search. */
export const userReferenceValue = (property: PropertySummary): UserValue | null => {
  if (property.type !== PropertyType.user_reference) return null;
  const raw = property.value;
  if (raw && typeof raw === "object" && isMemberId((raw as { id?: unknown }).id)) {
    return raw as UserValue;
  }
  return isMemberId(raw) ? { id: raw } : null;
};

/** The file a ``file`` value names, as the server reads it back: what draws
 *  it where the reader can open it, its id alone where they cannot. */
export interface FileFieldValue {
  id: number;
  name?: string;
  file_type?: FileType;
  smart_link_url?: string | null;
}

export const fileFieldValue = (raw: unknown): FileFieldValue | null =>
  raw && typeof raw === "object" && typeof (raw as { id?: unknown }).id === "number"
    ? (raw as FileFieldValue)
    : null;

/** A signature as the server reads it back: who signed (their id alone where
 *  the reader cannot see them, nobody where their account is gone), the name
 *  they typed, and when. */
export interface SignatureValue {
  user: UserValue | null;
  name: string;
  signed_at: string;
}

export const signatureValue = (raw: unknown): SignatureValue | null =>
  raw && typeof raw === "object" && typeof (raw as { signed_at?: unknown }).signed_at === "string"
    ? (raw as SignatureValue)
    : null;

/** Convert a server ``PropertySummary.value`` into the shape an edited value
 *  takes: ``user_reference`` and ``file`` collapse to their id
 *  (``PropertyInput`` round-trips the id), everything else passes through. */
export const normalizePropertyValue = (property: PropertySummary): unknown =>
  property.type === PropertyType.user_reference
    ? (userReferenceValue(property)?.id ?? null)
    : property.type === PropertyType.file
      ? (fileFieldValue(property.value)?.id ?? null)
      : (property.value ?? null);

/** What a list draws of `definition` on an item: its value, or nothing where
 *  it holds none, but a counter, which holds its initial value then. */
export const listedValue = (
  holder: ValueHolder,
  definition: PropertyDefinition
): PropertySummary | null => {
  const summary = valueOn(holder, definition);
  if (definition.type === PropertyType.counter) {
    return summary ?? propertyStubFromDefinition(definition);
  }
  return summary && !isEmptyPropertyValue(summary.value) ? summary : null;
};

/** A property just picked, before it has a value, as an item lists it. */
export const propertyStubFromDefinition = (definition: PropertyDefinition): PropertySummary => ({
  property_id: definition.id,
  name: definition.name,
  type: definition.type,
  owner: definition.owner ?? null,
  owner_id: definition.owner_id ?? null,
  own: definition.own ?? false,
  install_id: null,
  key: null,
  options: definition.options ?? null,
  currency: definition.currency ?? null,
  counter: definition.counter ?? null,
  value: null,
});
