import { describe, expect, it } from "vitest";

import { FileType, SearchEntityType } from "@/api/generated/initiativeAPI.schemas";
import { collectCommentReferences } from "@/lib/commentReferences";
import {
  activeMention,
  entityMentionSyntax,
  hasReservedSigil,
  MENTIONABLE_TYPES,
  supportsEntityMentions,
  typeForTrigger,
  typeTrigger,
  userMentionSyntax,
} from "@/lib/mentions";

describe("what can be mentioned", () => {
  it("reaches every kind of thing except what people said about them", () => {
    expect(MENTIONABLE_TYPES).toContain(SearchEntityType.wiki);
    expect(MENTIONABLE_TYPES).toContain(SearchEntityType.calendar_event);
    expect(MENTIONABLE_TYPES).toContain(SearchEntityType.dashboard);
    expect(MENTIONABLE_TYPES).not.toContain(SearchEntityType.comment);
  });

  it("gives every kind a trigger word without one being written down", () => {
    for (const type of MENTIONABLE_TYPES) {
      expect(typeForTrigger(typeTrigger(type))).toBe(type);
    }
  });

  // A name is what a mention points at, so it does not also spell one. The
  // backend holds names to the same two characters; this is this side of it.
  it("keeps the two triggers out of a typed name", () => {
    expect(hasReservedSigil("#1 laptop")).toBe(true);
    expect(hasReservedSigil("me@work")).toBe(true);
    expect(hasReservedSigil("Work laptop")).toBe(false);
  });
});

describe("the mention being typed", () => {
  it("offers everything after a bare #, and narrows once a type is named", () => {
    expect(activeMention("see #ven")).toMatchObject({ types: null, query: "ven" });
    expect(activeMention("see #task:ven")).toMatchObject({
      types: [SearchEntityType.task],
      query: "ven",
    });
  });

  it("narrows to a kind that had no trigger of its own before", () => {
    expect(activeMention("see #calendar-event:q1")).toMatchObject({
      types: [SearchEntityType.calendar_event],
      query: "q1",
    });
  });

  it("narrows to a tool plug-in's kind, spelled as /go spells it", () => {
    expect(activeMention("see #counter-group.tsjvtcm0s7gv2x:q1")).toMatchObject({
      types: ["counter_group.tsjvtcm0s7gv2x"],
      query: "q1",
      length: "#counter-group.tsjvtcm0s7gv2x:q1".length,
    });
    expect(activeMention("see #counter.TSJV:q1")).toBeNull();
  });

  it("reads @ as people and # as things", () => {
    expect(activeMention("hi @al")?.user).toBe(true);
    expect(activeMention("hi #al")?.user).toBe(false);
  });

  it("is not triggered mid-word, so an email address stays an email address", () => {
    expect(activeMention("mail me at sam@example")).toBeNull();
  });

  it("takes a person's whole name where spaces are let in, but not a sentence", () => {
    expect(activeMention("ask @Mary Jane")).toBeNull();
    expect(activeMention("ask @Mary Jane", true)).toMatchObject({ query: "Mary Jane", length: 10 });
    expect(activeMention("ask @Mary ", true)).toMatchObject({ query: "Mary", length: 6 });
    expect(activeMention("ask @ Mary", true)).toBeNull();
    expect(activeMention("ask @Mary whether it will rain", true)).toBeNull();
    expect(activeMention("ask @[Mary](4) [[Road", true)).toMatchObject({ query: "Road" });
  });

  it("covers the trigger, so replacing it leaves no stray # behind", () => {
    const active = activeMention("see #task:ven");
    expect("see #task:ven".slice(0, "see #task:ven".length - (active?.length ?? 0))).toBe("see ");
  });

  it("ignores a type word that names nothing", () => {
    expect(activeMention("see #nonsense:x")).toBeNull();
  });
});

describe("what gets written into the comment", () => {
  it("writes the kind's own name, so the renderer reads back what it wrote", () => {
    expect(entityMentionSyntax(SearchEntityType.wiki, "Fete", 4)).toBe("#wiki[Fete](4)");
    expect(entityMentionSyntax(SearchEntityType.calendar_event, "Q1", 7)).toBe(
      "#calendar-event[Q1](7)"
    );
  });

  it("writes a tool plug-in's kind as /go spells it, and reads it back", () => {
    const kind = "counter_group.tsjvtcm0s7gv2x";
    expect(entityMentionSyntax(kind, "Q1", 7)).toBe("#counter-group.tsjvtcm0s7gv2x[Q1](7)");
    expect(typeForTrigger(typeTrigger(kind))).toBe(kind);
    expect(typeForTrigger("calendar-event")).toBe(SearchEntityType.calendar_event);
    expect(typeForTrigger("counter-group")).toBeUndefined();
    for (const word of ["counter.TSJV", "counter.a.b", "counter.", "1counter.abc"]) {
      expect(typeForTrigger(word)).toBeUndefined();
    }
  });

  it("finds every reference in a thread, a tool plug-in's included", () => {
    expect(
      collectCommentReferences([
        "#task[Ship](3) #counter-group.tsjvtcm0s7gv2x[Q1](7)",
        "#counter.tsjvtcm0s7gv2x[Laps](8) #counter.TSJV[No](9) #sandwich[No](1)",
      ]).refs
    ).toEqual(["counter.tsjvtcm0s7gv2x:8", "counter_group.tsjvtcm0s7gv2x:7", "task:3"]);
  });

  it("leaves out of a label the characters the syntax is built from", () => {
    expect(entityMentionSyntax(SearchEntityType.project, "Q[1] (draft)", 9)).toBe(
      "#project[Q1 draft](9)"
    );
    expect(userMentionSyntax("Ada (she/her)", 4)).toBe("@[Ada she/her](4)");
  });
});

describe("where # is offered", () => {
  it("is a standard document and nothing else", () => {
    expect(supportsEntityMentions(FileType.lexical)).toBe(true);
    for (const type of Object.values(FileType)) {
      if (type === FileType.lexical) continue;
      expect(supportsEntityMentions(type)).toBe(false);
    }
  });

  it("is off while the file type is still unknown", () => {
    expect(supportsEntityMentions(null)).toBe(false);
    expect(supportsEntityMentions(undefined)).toBe(false);
  });
});

describe("[[ ]] in a comment", () => {
  it("opens the picker and can make what it does not find", () => {
    const active = activeMention("see [[Road");
    expect(active?.canCreate).toBe(true);
    expect(active?.query).toBe("Road");
    expect(active?.user).toBe(false);
  });

  it("offers as soon as the brackets are typed", () => {
    expect(activeMention("see [[")?.query).toBe("");
  });

  it("covers both brackets, so replacing it leaves none behind", () => {
    const text = "see [[Road";
    const active = activeMention(text);
    expect(text.slice(0, text.length - (active?.length ?? 0))).toBe("see ");
  });

  it("takes a name with spaces in it, which is what a title usually is", () => {
    expect(activeMention("see [[Q1 roadmap")?.query).toBe("Q1 roadmap");
  });

  it("is finished once the brackets are closed", () => {
    expect(activeMention("see [[Roadmap]]")).toBeNull();
  });

  it("does not fire on a single bracket", () => {
    expect(activeMention("an [array")).toBeNull();
  });

  it("leaves # and @ alone, which cannot create", () => {
    expect(activeMention("see #task:ven")?.canCreate).toBe(false);
    expect(activeMention("hi @al")?.canCreate).toBe(false);
  });
});
