/**
 * How a relation reads to a person, and which edge asserting one writes.
 *
 * The database stores one direction and the API renders every edge from the side
 * that asked, so which way a relation runs is a presentation question — and this
 * is the only place that answers it. A component asks for a group and is told
 * what to call it, what to draw beside it, and what to POST; it never decides
 * that `depends_on` outbound is the blocked end.
 *
 * Two of the primitives are absent on purpose. `tagged_with` keeps its own
 * tag picker — a label is not something you pick a relationship type for. And
 * `references` is derived: it is read out of a body when that body is saved, so
 * it is shown and never asserted. The kinds of `depends_on`, which say which
 * end waits for which, share its two groups.
 */

import {
  ArrowUpRight,
  Ban,
  Blocks,
  type LucideIcon,
  Package,
  Paperclip,
  Quote,
  Link2 as Related,
  Shapes,
  Tag,
} from "lucide-react";

import {
  ContentKind,
  type EndpointRef,
  type RelatedEnd,
  type RelationshipCreate,
  type RelationshipRead,
  RelationshipType,
} from "@/api/generated/initiativeAPI.schemas";
import type { Direction } from "@/api/relationships";
import type { SearchTarget } from "@/lib/searchResults";
import { FINISHING_KINDS, STARTING_KINDS } from "@/lib/tools";

/** What a built-in link's end may be: a tool or a kind inside one, a tag, or
 * a person. The API takes any kind its community has, as a string. */
export const EndpointKind = { ...ContentKind, tag: "tag", user: "user" } as const;
export type EndpointKind = (typeof EndpointKind)[keyof typeof EndpointKind];

/** An end of something that takes time. */
export type End = "start" | "finish";

/**
 * Each dependency: which end of the waiting thing it holds back, and which end
 * of the other it waits for. `depends_on` doesn't say, and is the usual kind.
 */
const WAITS: Partial<Record<RelationshipType, { waiting: End; on: End }>> = {
  depends_on: { waiting: "start", on: "finish" },
  starts_after_finish: { waiting: "start", on: "finish" },
  starts_after_start: { waiting: "start", on: "start" },
  finishes_after_finish: { waiting: "finish", on: "finish" },
  finishes_after_start: { waiting: "finish", on: "start" },
};

/** What a link waits by, or undefined for one that is no dependency. */
export const waitsOf = (type: RelationshipType) => WAITS[type];

/** The dependency that holds back `waiting` until the other's `on`. */
export const dependencyOf = (waiting: End, on: End): RelationshipType =>
  `${waiting === "start" ? "starts" : "finishes"}_after_${on}` as const;

/** The groups a relations surface can show, each its own heading. */
export type RelationGroupKey =
  | "attached"
  | "related"
  | "blockedBy"
  | "blocks"
  | "partOf"
  | "parts"
  | "referencedBy"
  | "references"
  | "tagged";

export interface RelationGroup {
  key: RelationGroupKey;
  relationshipType: RelationshipType;
  /**
   * Which side of the anchor this group lists. `both` is for the symmetric
   * relations, where an edge either way is the same fact.
   */
  direction: Direction;
  /** Whether a person may add to this group, or only read it. */
  assertable: boolean;
  icon: LucideIcon;
}

/**
 * Every group, keyed. The two directional primitives appear twice — once per
 * side — because "what blocks this" and "what this blocks" are different
 * questions with different answers, and a heading that served both would have to
 * be vague enough to be useless.
 */
export const RELATION_GROUPS: Record<RelationGroupKey, RelationGroup> = {
  attached: {
    key: "attached",
    relationshipType: RelationshipType.attached,
    direction: "both",
    assertable: true,
    icon: Paperclip,
  },
  related: {
    key: "related",
    relationshipType: RelationshipType.related_to,
    direction: "both",
    assertable: true,
    icon: Related,
  },
  blockedBy: {
    key: "blockedBy",
    relationshipType: RelationshipType.depends_on,
    direction: "outbound",
    assertable: true,
    icon: Ban,
  },
  blocks: {
    key: "blocks",
    relationshipType: RelationshipType.depends_on,
    direction: "inbound",
    assertable: true,
    icon: Blocks,
  },
  partOf: {
    key: "partOf",
    relationshipType: RelationshipType.part_of,
    direction: "outbound",
    assertable: true,
    icon: Package,
  },
  parts: {
    key: "parts",
    relationshipType: RelationshipType.part_of,
    direction: "inbound",
    assertable: true,
    icon: Shapes,
  },
  referencedBy: {
    key: "referencedBy",
    relationshipType: RelationshipType.references,
    direction: "inbound",
    assertable: false,
    icon: Quote,
  },
  /** What this thing mentions: the other side of `referencedBy`. */
  references: {
    key: "references",
    relationshipType: RelationshipType.references,
    direction: "outbound",
    assertable: false,
    icon: ArrowUpRight,
  },
  /**
   * Labels. Deliberately absent from {@link RELATION_GROUP_ORDER}, so no list
   * of links grows a Tags heading — a thing's tags are shown and picked where
   * tags belong. It exists for the one surface that may want them anyway: a
   * graph, where a shared label is a real path between two things.
   */
  tagged: {
    key: "tagged",
    relationshipType: RelationshipType.tagged_with,
    direction: "outbound",
    assertable: false,
    icon: Tag,
  },
};

/**
 * The order groups are shown in: what this thing holds, then what stands in its
 * way, then how it sits in a larger whole, then what it mentions and what
 * mentions it. Read top to bottom that is decreasing urgency, which is the
 * order somebody opening a task wants them.
 */
export const RELATION_GROUP_ORDER: RelationGroupKey[] = [
  "attached",
  "blockedBy",
  "blocks",
  "partOf",
  "parts",
  "related",
  "references",
  "referencedBy",
];

/** The groups a person may add to, in display order. */
export const ASSERTABLE_GROUPS: RelationGroup[] = RELATION_GROUP_ORDER.map(
  (key) => RELATION_GROUPS[key]
).filter((group) => group.assertable);

/**
 * The kinds that are a thing you attach rather than a thing you depend on.
 *
 * A file, or a collection of them, is almost always evidence about the work
 * rather than a step in it, so a link touching one reads as "attached" unless
 * somebody says otherwise.
 */
const FILE_LIKE: ReadonlySet<EndpointKind> = new Set([EndpointKind.file, EndpointKind.collection]);

/**
 * The link to offer first, given what was picked.
 *
 * The dialog asks for the thing before it asks what the link says, so by the
 * time this is consulted both ends are known and the common case can be
 * answered for the reader. What it answers is deliberately the least committal
 * reading that is still accurate:
 *
 * **It never proposes a dependency.** "Blocked by" is a claim with consequences
 * — it shows on the board, it counts, it says somebody is waiting — and it is
 * not one to assert on a reader's behalf because they picked a task. Leaving
 * the sentence saying something harmless but not quite right is also what
 * teaches people the verb is theirs to change; a guess that happens to be right
 * teaches nothing, and a guess that is wrong is worse than a default.
 * {@link linkChoices} promotes it in the list instead, where choosing it is
 * one click and still a choice.
 *
 * A person is related to a thing rather than attached to it.
 */
export const defaultGroupFor = (anchor: EndpointKind, picked: EndpointKind): RelationGroupKey => {
  if (picked === EndpointKind.user) return "related";
  if (FILE_LIKE.has(picked) || FILE_LIKE.has(anchor)) return "attached";
  if (anchor === picked) return "related";
  return "attached";
};

/** One way to say what a link is: a group, and for a dependency that names
 *  its ends, which end of the thing the link is made from it is about. */
export interface LinkChoice {
  key: string;
  group: RelationGroup;
  end: End | null;
}

/**
 * The ways to link two things, `groups` as far as each fits the pair.
 *
 * A task waits on something that starts by one end of each. Anything else that
 * waits on something that finishes is just blocked by it, and nothing waits on
 * a thing that does neither. `finishes` says whether what was picked finishes,
 * which a tool plug-in's item answers for itself.
 *
 * Two things of one kind are usually sequenced rather than filed, so waiting
 * rises to where it can be found without reading the whole menu.
 */
export const linkChoices = (
  groups: RelationGroup[],
  anchor: EndpointKind,
  picked: EndpointKind,
  finishes = FINISHING_KINDS.has(picked)
): LinkChoice[] => {
  const choices = groups.flatMap((group): LinkChoice[] => {
    const whole = { key: group.key, group, end: null };
    if (!waitsOf(group.relationshipType)) return [whole];
    const inbound = group.direction === "inbound";
    const [waiting, on] = inbound ? [picked, anchor] : [anchor, picked];
    if (waiting === EndpointKind.task && STARTING_KINDS.has(on)) {
      return (["start", "finish"] as const).map((end) => ({
        key: `${group.key}.${end}`,
        group,
        end,
      }));
    }
    return (inbound ? FINISHING_KINDS.has(on) : finishes) ? [whole] : [];
  });
  if (anchor !== picked) return choices;
  const rank = ({ group }: LinkChoice) => (waitsOf(group.relationshipType) ? 0 : 1);
  return choices.sort((a, b) => rank(a) - rank(b));
};

/** The end of the other thing a choice reads with until one is picked: "starts
 *  after … finishes", "finishes before … starts". */
export const usualFarEnd = (choice: LinkChoice): End =>
  choice.group.direction === "inbound" ? "start" : "finish";

/**
 * The edge a choice asserts, written as the API takes it.
 *
 * A group listing the *inbound* side is asserted from the far end: "this task
 * blocks that one" is the fact that *that one* depends on this. Storing it the
 * other way round would record the opposite of what was asked, which is the one
 * thing this module exists to get right.
 *
 * A symmetric relation names the anchor as source, and the server normalises the
 * pair into node-id order — so it does not matter which end is given.
 */
export const edgeFor = (
  { group, end }: Pick<LinkChoice, "group" | "end">,
  anchor: EndpointRef,
  other: EndpointRef,
  farEnd: End = "finish"
): RelationshipCreate =>
  group.direction === "inbound"
    ? {
        source: other,
        relationship_type: end ? dependencyOf(farEnd, end) : group.relationshipType,
        target: anchor,
      }
    : {
        source: anchor,
        relationship_type: end ? dependencyOf(end, farEnd) : group.relationshipType,
        target: other,
      };

/**
 * Whether this link is the anchor's to make, given what was picked.
 *
 * A group listing the *inbound* side asserts its edge from the far end — "this
 * blocks that" is the fact that *that* depends on this — and a relation that
 * describes its source is the source's to assert. So those groups need the
 * picked thing to be one the reader may change, not merely one they may open.
 *
 * A symmetric group describes neither end and asks only that both be readable,
 * which having found it in the picker already proved.
 */
export const canAssert = (group: RelationGroup, otherIsWritable: boolean): boolean =>
  group.direction !== "inbound" || otherIsWritable;

/**
 * Which shown group an edge belongs to, or null when none of them claims it.
 *
 * One request asks for every edge touching a thing, and each row carries its own
 * type and the side it runs relative to that thing — so the headings are filters
 * over one answer rather than a request each. A symmetric group takes an edge
 * either way, because for those the two directions are the same fact, and a
 * dependency's takes every kind of it.
 */
export const groupOf = (
  row: Pick<RelationshipRead, "relationship_type" | "direction">,
  groups: RelationGroup[]
): RelationGroup | null =>
  groups.find(
    (group) =>
      (group.relationshipType === row.relationship_type ||
        (waitsOf(group.relationshipType) && waitsOf(row.relationship_type))) &&
      (group.direction === "both" || group.direction === row.direction)
  ) ?? null;

/** A page of edges split into the groups being shown, in display order. */
export const groupEdges = <T extends Pick<RelationshipRead, "relationship_type" | "direction">>(
  rows: T[],
  groups: RelationGroup[]
): Map<RelationGroupKey, T[]> => {
  const grouped = new Map<RelationGroupKey, T[]>(groups.map((group) => [group.key, []]));
  for (const row of rows) {
    const group = groupOf(row, groups);
    if (group) grouped.get(group.key)?.push(row);
  }
  return grouped;
};

/**
 * What a link end is when it is not a person: the kinds search and links share.
 * Search also finds comments, which are never an end; a link can also end at a
 * person, who is never a search hit.
 */
export type ItemEndKind = Exclude<EndpointKind, typeof EndpointKind.user>;

/**
 * Whether a link end is an item rather than a person.
 *
 * What reads a kind's tool, page, icon or state reads items only. A person has
 * none of those: they are drawn by their face and reached by their profile.
 */
export const isItem = <T extends { type: string }>(end: T): end is T & { type: ItemEndKind } =>
  end.type !== EndpointKind.user;

/**
 * A far end as the search helpers take it.
 *
 * `hitIcon` and `searchHitPath` already know how every kind is drawn and
 * addressed — including that a task is reached through its project and a page
 * through its wiki. An edge's far end carries the same five facts under its
 * own names, so it is adapted rather than having that knowledge restated here.
 */
export const relatedTarget = (end: RelatedEnd & { type: ItemEndKind }): SearchTarget => ({
  entity_type: end.type,
  entity_id: end.id,
  initiative_id: end.initiative_id,
  tool: end.tool,
  tool_id: end.tool_id,
});

/** One linked thing, as a compact chip or form value needs it. */
export interface LinkedRef {
  type: ItemEndKind;
  id: number;
  title: string | null;
  /**
   * What the thing it lives in is called — the project a task sits in, the
   * wiki a page sits in. Optional because it is only ever shown: a caller that
   * has a title and nothing else still names a thing, it just names it less
   * clearly when two of them share a name.
   */
  toolTitle?: string | null;
}

/** A linked thing as a reference spells it — `task:12`, and a stable list key. */
export const refKey = (ref: Pick<LinkedRef, "type" | "id">) => `${ref.type}:${ref.id}`;

/** The ids in a set of links, grouped by kind. */
export const idsByKind = (rows: LinkedRef[]): Map<ItemEndKind, number[]> => {
  const map = new Map<ItemEndKind, number[]>();
  for (const row of rows) {
    map.set(row.type, [...(map.get(row.type) ?? []), row.id]);
  }
  return map;
};

/** Whether two id lists name the same things, whatever order they arrived in. */
export const sameIds = (a: number[], b: number[]) =>
  a.length === b.length && [...a].sort().join(",") === [...b].sort().join(",");
