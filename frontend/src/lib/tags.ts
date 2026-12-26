import {
  MetadataType,
  type TagBulkEditRequest,
  type TagRead,
  type TagSummary,
} from "@/api/generated/initiativeAPI.schemas";
import {
  holdsChoices,
  normalizePropertyValue,
  signatureValue,
  tagAsProperty,
} from "@/ui/properties/propertyHelpers";

/** A tag as it is listed, without a value on any one thing. */
export type ListedTag = Omit<TagSummary, "value">;

/** A tag as a thing carries it: one listed, with the value it holds there. */
export const onThing = (tag: ListedTag | TagRead, value: unknown = null): TagSummary => ({
  id: tag.id,
  name: tag.name,
  color: tag.color,
  initiative_id: tag.initiative_id,
  type: tag.type,
  options: tag.options,
  currency: tag.currency,
  counter: tag.counter,
  value,
});

/** The options a choice tag holds on a thing, in its order. */
export const chosen = (tag: TagSummary): string[] =>
  Array.isArray(tag.value)
    ? tag.value.filter((each): each is string => typeof each === "string")
    : typeof tag.value === "string"
      ? [tag.value]
      : [];

/** One row of a tag list: a tag, or one choice of a choice tag. */
export interface TagRow {
  /** Its value in a picker: `t:<id>`, or `c:<id>:<option>` for a choice. */
  key: string;
  tag: ListedTag;
  /** The choice's option value, for a choice row. */
  option?: string;
  /** "Approval: Draft" for a choice, the name for a tag. */
  label: string;
}

const tagKey = (id: number) => `t:${id}`;
const choiceKey = (id: number, option: string) => `c:${id}:${option}`;

/** Whether a tag is listed as a row per choice: a choice tag with options,
 *  where `choices` are listed at all (a filter by the tags carried lists
 *  each tag once). */
const byChoice = (tag: ListedTag, choices: boolean) =>
  choices && holdsChoices(tag) && !!tag.options?.length;

/** Each tag as its rows: one per choice of a choice tag, else one. */
export const tagRows = (tags: readonly ListedTag[], choices = true): TagRow[] =>
  tags.flatMap((tag): TagRow[] =>
    byChoice(tag, choices) && tag.options
      ? tag.options.map((option) => ({
          key: choiceKey(tag.id, option.value),
          tag,
          option: option.value,
          label: `${tag.name}: ${option.label}`,
        }))
      : [{ key: tagKey(tag.id), tag, label: tag.name }]
  );

/** The rows a thing's tags fill: each choice it holds, or the tag itself. */
export const heldKeys = (tags: readonly TagSummary[], choices = true): string[] =>
  tags.flatMap((tag) =>
    byChoice(tag, choices)
      ? chosen(tag).map((option) => choiceKey(tag.id, option))
      : [tagKey(tag.id)]
  );

/**
 * A thing's tags once the rows `keys` are picked, from `tags` as it held them
 * and `listed`, what may be picked. A tag picked keeps the value it held; one
 * new to it starts empty. Picking a choice of a single-choice tag replaces the
 * one it held; a choice tag with none picked comes off. Without `choices`,
 * every tag is one row.
 */
export const pickedTags = (
  tags: readonly TagSummary[],
  keys: readonly string[],
  listed: readonly ListedTag[],
  choices = true
): TagSummary[] => {
  const before = new Set(heldKeys(tags, choices));
  const held = new Map(tags.map((tag) => [tag.id, tag]));
  const known = new Map<number, ListedTag>([
    ...listed.map((tag): [number, ListedTag] => [tag.id, tag]),
    ...tags.map((tag): [number, ListedTag] => [tag.id, tag]),
  ]);
  const picks = new Map<number, string[]>();
  for (const key of keys) {
    const [kind, id, ...option] = key.split(":");
    const options = picks.get(Number(id)) ?? [];
    if (kind === "c") options.push(option.join(":"));
    picks.set(Number(id), options);
  }
  // A choice tag held with no choice has no row to take it off by: it stays.
  const unpicked = tags.filter(
    (tag) => !picks.has(tag.id) && heldKeys([tag], choices).length === 0
  );
  return [
    ...unpicked,
    ...[...picks].flatMap(([id, options]) => {
      const tag = known.get(id);
      if (!tag) return [];
      if (!byChoice(tag, choices)) return [held.get(id) ?? onThing(tag)];
      if (tag.type === MetadataType.multi_select) return [onThing(tag, options)];
      const added = options.filter((option) => !before.has(choiceKey(id, option)));
      return [onThing(tag, added.at(-1) ?? options[0])];
    }),
  ];
};

/** What a bulk write sends to take one thing from `before`'s tags to
 *  `after`'s: the tags put on or given another value, the ones taken off, and
 *  for a multi-select the options put on and taken off, so another's change
 *  to the same tag meanwhile stands. */
export type TagChange = Pick<TagBulkEditRequest, "add_tags" | "remove_tag_ids" | "options">;

export const tagChange = (
  before: readonly TagSummary[],
  after: readonly TagSummary[]
): TagChange => {
  const held = new Map(before.map((tag) => [tag.id, tag]));
  const kept = new Set(after.map((tag) => tag.id));
  const change: Required<TagChange> = { add_tags: [], remove_tag_ids: [], options: [] };
  for (const tag of after) {
    const was = held.get(tag.id);
    if (was && tag.type === MetadataType.multi_select) {
      const had = chosen(was);
      const has = chosen(tag);
      const add = has.filter((option) => !had.includes(option));
      const remove = had.filter((option) => !has.includes(option));
      if (add.length || remove.length) change.options.push({ tag_id: tag.id, add, remove });
    } else if (!was || JSON.stringify(was.value) !== JSON.stringify(tag.value)) {
      change.add_tags.push(...tagsIn([tag]));
    }
  }
  change.remove_tag_ids = before.filter((tag) => !kept.has(tag.id)).map((tag) => tag.id);
  return change;
};

/** What a bulk write sends to put `tags` on many things: a choice picked is
 *  set (a multi-select's added to what each holds), and any other tag is put
 *  on where it is not, leaving a value one holds as it is. */
export const tagsAdded = (tags: readonly TagSummary[]): TagChange => ({
  add_tags: tags
    .filter((tag) => tag.type !== MetadataType.multi_select || chosen(tag).length === 0)
    .map((tag) =>
      holdsChoices(tag) && chosen(tag).length
        ? { tag_id: tag.id, value: tag.value }
        : { tag_id: tag.id }
    ),
  options: tags
    .filter((tag) => tag.type === MetadataType.multi_select && chosen(tag).length > 0)
    .map((tag) => ({ tag_id: tag.id, add: chosen(tag), remove: [] })),
});

/** Whether a change changes nothing. */
export const unchanged = (change: TagChange): boolean =>
  !change.add_tags?.length && !change.remove_tag_ids?.length && !change.options?.length;

/** How a thing's tags are given in a create or update body: a person's or a
 *  file's value by its id, and a signature only as the name just typed or
 *  cleared, since the server keeps one a write doesn't name. */
export const tagsIn = (tags: readonly TagSummary[]) =>
  tags
    .filter((tag) => tag.type !== MetadataType.signature || !signatureValue(tag.value))
    .map((tag) =>
      tag.type
        ? { tag_id: tag.id, value: normalizePropertyValue(tagAsProperty(tag)) }
        : { tag_id: tag.id }
    );

/** How a tag on a thing is named in a chip: a choice tag with what it holds
 *  ("Approval: Draft"), any other by its name. */
export const tagLabel = (tag: TagSummary): string => {
  const options = holdsChoices(tag) ? chosen(tag) : [];
  if (options.length === 0) return tag.name;
  const labels = options.map(
    (value) => tag.options?.find((option) => option.value === value)?.label ?? value
  );
  return `${tag.name}: ${labels.join(", ")}`;
};
