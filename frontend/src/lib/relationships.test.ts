import { describe, expect, it } from "vitest";

import {
  type RelatedEnd,
  RelationshipType,
  SearchEntityType,
  Tool,
} from "@/api/generated/initiativeAPI.schemas";
import {
  ASSERTABLE_GROUPS,
  canAssert,
  defaultGroupFor,
  type End,
  EndpointKind,
  edgeFor,
  groupEdges,
  groupOf,
  type ItemEndKind,
  idsByKind,
  linkChoices,
  RELATION_GROUP_ORDER,
  RELATION_GROUPS,
  type RelationGroup,
  type RelationGroupKey,
  refKey,
  relatedTarget,
  sameIds,
} from "@/lib/relationships";

const anchor = { type: SearchEntityType.task, id: 1 };
const other = { type: SearchEntityType.task, id: 2 };

const edge = (relationship_type: RelationshipType, direction: "inbound" | "outbound") => ({
  relationship_type,
  direction,
});

const whole = (key: RelationGroupKey) => ({ group: RELATION_GROUPS[key], end: null });

describe("edgeFor", () => {
  it("asserts an outbound group with the anchor as the source", () => {
    // "this task is blocked by that one" is this one depending on that one.
    expect(edgeFor(whole("blockedBy"), anchor, other)).toEqual({
      source: anchor,
      relationship_type: RelationshipType.depends_on,
      target: other,
    });
  });

  it("asserts an inbound group from the far end", () => {
    // "this task blocks that one" is the fact that THAT one depends on this.
    // Storing it the other way round would record the opposite of what was
    // asked, which is the whole reason this function exists.
    expect(edgeFor(whole("blocks"), anchor, other)).toEqual({
      source: other,
      relationship_type: RelationshipType.depends_on,
      target: anchor,
    });
  });

  it("turns the pair round for parts, as it does for blocks", () => {
    expect(edgeFor(whole("partOf"), anchor, other).source).toEqual(anchor);
    expect(edgeFor(whole("parts"), anchor, other).source).toEqual(other);
  });

  it("names the anchor as the source of a symmetric relation", () => {
    // Which end is given does not matter: the server stores the pair in node-id
    // order whichever way it arrives.
    for (const key of ["attached", "related"] as const) {
      expect(edgeFor(whole(key), anchor, other).source).toEqual(anchor);
    }
  });

  it("stores the dependency the two ends in a sentence name", () => {
    const { blockedBy, blocks } = RELATION_GROUPS;
    const sent = (group: RelationGroup, end: End, far: End) => {
      const made = edgeFor({ group, end }, anchor, other, far);
      return [made.source, made.relationship_type];
    };
    // This starts after that starts; this finishes after that finishes.
    expect(sent(blockedBy, "start", "start")).toEqual([anchor, "starts_after_start"]);
    expect(sent(blockedBy, "finish", "finish")).toEqual([anchor, "finishes_after_finish"]);
    // This finishes before that starts: that starts after this finishes.
    expect(sent(blocks, "finish", "start")).toEqual([other, "starts_after_finish"]);
    // This starts before that finishes: that finishes after this starts.
    expect(sent(blocks, "start", "finish")).toEqual([other, "finishes_after_start"]);
  });
});

describe("groupOf", () => {
  const groups = RELATION_GROUP_ORDER.map((key) => RELATION_GROUPS[key]);

  it("splits a directional relation by the side it runs", () => {
    expect(groupOf(edge(RelationshipType.depends_on, "outbound"), groups)?.key).toBe("blockedBy");
    expect(groupOf(edge(RelationshipType.depends_on, "inbound"), groups)?.key).toBe("blocks");
    // Every kind of it, with no heading of its own.
    expect(groupOf(edge(RelationshipType.finishes_after_start, "inbound"), groups)?.key).toBe(
      "blocks"
    );
  });

  it("claims a symmetric relation whichever way it runs", () => {
    expect(groupOf(edge(RelationshipType.attached, "inbound"), groups)?.key).toBe("attached");
    expect(groupOf(edge(RelationshipType.attached, "outbound"), groups)?.key).toBe("attached");
  });

  it("claims nothing for a relation no shown group covers", () => {
    // A tag is stored as an edge but is picked with the tag picker, so no
    // heading here answers for one.
    expect(groupOf(edge(RelationshipType.tagged_with, "outbound"), groups)).toBeNull();
  });

  it("claims nothing when the group that would take it is not shown", () => {
    expect(
      groupOf(edge(RelationshipType.depends_on, "inbound"), [RELATION_GROUPS.attached])
    ).toBeNull();
  });
});

describe("groupEdges", () => {
  it("puts every edge under its own heading and keeps the empty ones", () => {
    const groups = [RELATION_GROUPS.attached, RELATION_GROUPS.blockedBy, RELATION_GROUPS.blocks];
    const grouped = groupEdges(
      [
        edge(RelationshipType.attached, "outbound"),
        edge(RelationshipType.depends_on, "outbound"),
        edge(RelationshipType.depends_on, "inbound"),
        edge(RelationshipType.depends_on, "inbound"),
        edge(RelationshipType.tagged_with, "outbound"),
      ],
      groups
    );

    expect(grouped.get("attached")).toHaveLength(1);
    expect(grouped.get("blockedBy")).toHaveLength(1);
    expect(grouped.get("blocks")).toHaveLength(2);
    // A heading that was asked for but matched nothing is still a key, so a
    // caller can tell "no edges" from "not shown".
    expect(grouped.has("related")).toBe(false);
  });
});

describe("the vocabulary", () => {
  it("offers only what a person may assert", () => {
    // `references` is read out of a body on save, so it is shown and never
    // offered; `tagged_with` has the tag picker.
    const offered = ASSERTABLE_GROUPS.map((group) => group.relationshipType);
    expect(offered).not.toContain(RelationshipType.references);
    expect(offered).not.toContain(RelationshipType.tagged_with);
    expect(new Set(offered)).toEqual(
      new Set([
        RelationshipType.attached,
        RelationshipType.depends_on,
        RelationshipType.part_of,
        RelationshipType.related_to,
      ])
    );
  });

  it("shows references, so a body's mentions are readable", () => {
    expect(RELATION_GROUPS.referencedBy.assertable).toBe(false);
    expect(RELATION_GROUP_ORDER).toContain("referencedBy");
  });
});

describe("canAssert", () => {
  it("lets a symmetric link be made with anything you can open", () => {
    // It describes neither end, so it changes neither — finding it in the
    // picker is the whole of what it asks.
    expect(canAssert(RELATION_GROUPS.attached, false)).toBe(true);
    expect(canAssert(RELATION_GROUPS.related, false)).toBe(true);
  });

  it("lets an outbound link be made with anything you can open", () => {
    // "This is blocked by that" describes *this*, which is already yours.
    expect(canAssert(RELATION_GROUPS.blockedBy, false)).toBe(true);
    expect(canAssert(RELATION_GROUPS.partOf, false)).toBe(true);
  });

  it("asks that a reversed link's far end be yours to change", () => {
    // "This blocks that" is stored as *that* depending on this, so it is a
    // statement about that one — and the server will only take it from
    // somebody who may change it.
    expect(canAssert(RELATION_GROUPS.blocks, false)).toBe(false);
    expect(canAssert(RELATION_GROUPS.parts, false)).toBe(false);
    expect(canAssert(RELATION_GROUPS.blocks, true)).toBe(true);
    expect(canAssert(RELATION_GROUPS.parts, true)).toBe(true);
  });
});

describe("relatedTarget", () => {
  it("renames a far end's five facts into what the search helpers read", () => {
    const end: RelatedEnd & { type: ItemEndKind } = {
      type: SearchEntityType.task,
      id: 7,
      title: "Ship it",
      initiative_id: 3,
      updated_at: null,
      tool: Tool.project,
      tool_id: 11,
      tool_title: null,
      image_urls: [],
      icon: null,
      color: null,
      file_type: null,
      mime_type: null,
      original_filename: null,
      smart_link_url: null,
      is_open: null,
      starts_at: null,
      handle: null,
    };
    expect(relatedTarget(end)).toEqual({
      entity_type: SearchEntityType.task,
      entity_id: 7,
      initiative_id: 3,
      tool: Tool.project,
      tool_id: 11,
    });
  });
});

describe("comparing sets of links", () => {
  it("reads a reorder as no change", () => {
    expect(sameIds([1, 2, 3], [3, 1, 2])).toBe(true);
    expect(sameIds([1, 2], [1, 3])).toBe(false);
    expect(sameIds([1], [1, 2])).toBe(false);
    expect(sameIds([], [])).toBe(true);
  });

  it("groups ids by kind", () => {
    const grouped = idsByKind([
      { type: SearchEntityType.file, id: 1, title: null },
      { type: SearchEntityType.task, id: 2, title: null },
      { type: SearchEntityType.file, id: 3, title: null },
    ]);
    expect(grouped.get(SearchEntityType.file)).toEqual([1, 3]);
    expect(grouped.get(SearchEntityType.task)).toEqual([2]);
  });

  it("spells a reference the way the API does", () => {
    expect(refKey({ type: SearchEntityType.task, id: 12 })).toBe("task:12");
  });

  describe("what the dialog proposes once something is picked", () => {
    it("reads a file or a collection of them as something attached", () => {
      expect(defaultGroupFor(SearchEntityType.task, SearchEntityType.file)).toBe("attached");
      expect(defaultGroupFor(SearchEntityType.file, SearchEntityType.task)).toBe("attached");
      expect(defaultGroupFor(SearchEntityType.project, SearchEntityType.collection)).toBe(
        "attached"
      );
    });

    it("reads two things of one kind as merely related", () => {
      expect(defaultGroupFor(SearchEntityType.task, SearchEntityType.task)).toBe("related");
      expect(defaultGroupFor(SearchEntityType.project, SearchEntityType.project)).toBe("related");
    });

    it("NEVER proposes a dependency", () => {
      // "Blocked by" shows on the board, counts, and says somebody is waiting.
      // It is not a claim to make on a reader's behalf because they picked a
      // task, and a sentence that is visibly not quite right is what teaches
      // them the verb is theirs to change.
      const kinds = Object.values(EndpointKind);
      for (const anchor of kinds) {
        for (const picked of kinds) {
          const proposed = defaultGroupFor(anchor, picked);
          expect(proposed).not.toBe("blockedBy");
          expect(proposed).not.toBe("blocks");
        }
      }
    });

    it("proposes something a reader is actually offered", () => {
      const assertable = ASSERTABLE_GROUPS.map((group) => group.key);
      for (const anchor of Object.values(EndpointKind)) {
        for (const picked of Object.values(EndpointKind)) {
          expect(assertable).toContain(defaultGroupFor(anchor, picked));
        }
      }
    });
  });

  describe("the links a pair is offered", () => {
    const offered = (anchor: EndpointKind, picked: EndpointKind, finishes?: boolean) =>
      linkChoices(ASSERTABLE_GROUPS, anchor, picked, finishes).map((choice) => choice.key);
    const plain = ["attached", "partOf", "parts", "related"];

    it("lets a task wait by either end on what starts and finishes, first for two tasks", () => {
      const waits = ["blockedBy.start", "blockedBy.finish"];
      const before = ["blocks.start", "blocks.finish"];
      expect(offered("task", "task").slice(0, 4)).toEqual([...waits, ...before]);
      // An event and a project wait on a task without saying by which end.
      for (const kind of ["calendar_event", "project"] as const) {
        expect(new Set(offered("task", kind))).toEqual(new Set([...plain, ...waits, "blocks"]));
        expect(new Set(offered(kind, "task"))).toEqual(new Set([...plain, "blockedBy", ...before]));
      }
    });

    it("blocks on anything else only where it can finish", () => {
      expect(new Set(offered("task", "form"))).toEqual(new Set([...plain, "blockedBy", "blocks"]));
      for (const kind of ["file", "user", "contact", "wiki_page"] as const) {
        expect(offered("task", kind)).not.toContain("blockedBy");
        expect(offered(kind, "task")).not.toContain("blocks");
      }
    });

    it("asks a tool plug-in's item whether it finishes", () => {
      const item = "hoard.batch" as EndpointKind;
      expect(offered("task", item)).not.toContain("blockedBy");
      expect(offered("task", item, true)).toContain("blockedBy");
    });
  });
});
