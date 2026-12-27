import { describe, expect, it } from "vitest";

import { buildRevision } from "@/__tests__/factories";
import type { RevisionRead } from "@/api/generated/initiativeAPI.schemas";

import {
  changesIn,
  groupVersions,
  heldAt,
  isTag,
  namedVersions,
  setAt,
  stepsBetween,
} from "./versions";

const TASK = { kind: "task", id: 7 };

/** Minutes after nine on the first of November. */
const at = (minutes: number) => new Date(Date.UTC(2026, 10, 1, 9, minutes)).toISOString();

/** Revisions as the server answers them: newest first. */
const newestFirst = (...revisions: RevisionRead[]) => [...revisions].reverse();

const tagEdge = (tagId: number, action: "created" | "deleted", minutes: number) =>
  buildRevision({
    occurred_at: at(minutes),
    source: "tag_values",
    action,
    changes: null,
    source_row: { entity_type: "task", entity_id: TASK.id, tag_id: tagId, value_boolean: true },
  });

describe("groupVersions", () => {
  it("runs revisions no more than 30 minutes apart into one version", () => {
    const revisions = newestFirst(
      buildRevision({ occurred_at: at(0) }),
      buildRevision({ occurred_at: at(20) }),
      // Forty minutes from the first, but twenty from the one before.
      buildRevision({ occurred_at: at(40) }),
      buildRevision({ occurred_at: at(80) })
    );
    const versions = groupVersions(revisions);
    expect(versions.map((version) => version.revisions.map((revision) => revision.id))).toEqual([
      [4],
      [3, 2, 1],
    ]);
    expect(versions[1].at).toBe(at(40));
  });

  it("names everyone in a version once, its plug-ins, and a sweep", () => {
    const [version] = groupVersions(
      newestFirst(
        buildRevision({ occurred_at: at(0), editors: [1] }),
        buildRevision({ occurred_at: at(1), editors: [], install_id: 9 }),
        buildRevision({ occurred_at: at(2), editors: [] }),
        buildRevision({ occurred_at: at(3), editors: [2] }),
        buildRevision({ occurred_at: at(4), editors: [1] })
      )
    );
    expect(version.editors).toEqual([1, 2]);
    expect(version.installs).toEqual([9]);
    expect(version.swept).toBe(true);
  });

  it("ends a version at a named revision, and shows only named ones when asked", () => {
    const versions = groupVersions(
      newestFirst(
        buildRevision({ occurred_at: at(0) }),
        buildRevision({ occurred_at: at(5), name: "Sent to the printer" }),
        buildRevision({ occurred_at: at(10) })
      )
    );
    expect(versions.map((version) => [version.id, version.name])).toEqual([
      [3, null],
      [2, "Sent to the printer"],
    ]);
    expect(namedVersions(versions).map((version) => version.id)).toEqual([2]);
  });
});

describe("stepsBetween", () => {
  const save = (id: number, minutes: number, editors: number[]) =>
    buildRevision({
      id,
      occurred_at: at(minutes),
      editors,
      source: "files",
      action: "edited",
      changes: null,
      source_row: null,
    });

  it("makes a step of each version's saves between two points, theirs together", () => {
    const versions = groupVersions(
      newestFirst(
        save(1, 0, [5]),
        save(2, 10, [5]),
        // A rename is no save of the body.
        buildRevision({ id: 3, occurred_at: at(15), editors: [9] }),
        save(4, 50, [6]),
        save(5, 55, [7]),
        save(6, 120, [5])
      )
    );
    // From the first save, up to the version an hour in: the rest of the
    // first version, then the one two people saved.
    expect(stepsBetween(versions, 1, 5)).toEqual([
      { revision: 2, who: { editors: [5], installs: [], swept: false } },
      { revision: 5, who: { editors: [7, 6], installs: [], swept: false } },
    ]);
  });
});

describe("heldAt", () => {
  it("holds each column at its old value from the oldest change after the version", () => {
    const revisions = newestFirst(
      buildRevision({ occurred_at: at(0), changes: { title: ["Draft", "First"] } }),
      buildRevision({ occurred_at: at(60), changes: { title: ["First", "Second"] } }),
      buildRevision({
        occurred_at: at(61),
        changes: { title: ["Second", "Third"], priority: ["low", "high"] },
      }),
      // Moved and put back: nothing to restore.
      buildRevision({ occurred_at: at(62), changes: { due_date: [null, at(500)] } }),
      buildRevision({ occurred_at: at(63), changes: { due_date: [at(500), null] } })
    );
    const [, first] = groupVersions(revisions);
    expect(heldAt(revisions, first, TASK).fields).toEqual({ title: "First", priority: "low" });
  });

  it("puts back the tags and people that came and went since", () => {
    const revisions = newestFirst(
      buildRevision({ occurred_at: at(0) }),
      tagEdge(1, "created", 60),
      // Setting the tags rewrites every edge: one taken off and put back is no change.
      tagEdge(2, "deleted", 61),
      tagEdge(2, "created", 61),
      tagEdge(3, "deleted", 62),
      buildRevision({
        occurred_at: at(63),
        source: "task_assignees",
        action: "created",
        changes: null,
        source_row: { task_id: TASK.id, user_id: 5 },
      })
    );
    const oldest = groupVersions(revisions).at(-1);
    if (!oldest) throw new Error("no versions");
    const held = heldAt(revisions, oldest, TASK);
    expect(setAt([1, 2], held.filed, isTag)?.sort()).toEqual([2, 3]);
    expect(setAt([5, 6], held.filed, (end) => end.source === "task_assignees")).toEqual([6]);
    // Nothing of the item's own moved since.
    expect(held.fields).toEqual({});
  });

  it("holds and lists a tag's value when its row was written again", () => {
    const stage = (action: "created" | "deleted", text: string, minutes: number) =>
      buildRevision({
        occurred_at: at(minutes),
        source: "tag_values",
        action,
        changes: null,
        source_row: { entity_type: "task", entity_id: TASK.id, tag_id: 4, value_text: text },
      });
    const revisions = newestFirst(
      buildRevision({ occurred_at: at(0) }),
      stage("deleted", "Draft", 60),
      stage("created", "Done", 60)
    );
    const oldest = groupVersions(revisions).at(-1);
    if (!oldest) throw new Error("no versions");
    const held = heldAt(revisions, oldest, TASK);
    expect(held.filed).toEqual([]);
    expect([...held.tags]).toEqual([[4, "Draft"]]);
    // Listed as the value's change, not as the tag taken off and put back.
    const changes = changesIn(revisions, TASK);
    expect(changes.filed.size).toBe(0);
    expect([...changes.tags]).toEqual([[4, { from: "Draft", to: "Done" }]]);
  });

  it("holds each property at what its value was, none for one set since", () => {
    const value = (property: number, text: string | null) => ({
      entity_type: "task",
      entity_id: TASK.id,
      property_id: property,
      value_text: text,
      value_number: null,
    });
    const revisions = newestFirst(
      buildRevision({ occurred_at: at(0) }),
      buildRevision({
        occurred_at: at(60),
        source: "property_values",
        action: "created",
        changes: null,
        source_row: value(1, "new"),
      }),
      buildRevision({
        occurred_at: at(61),
        source: "property_values",
        action: "updated",
        changes: { value_text: ["before", "after"] },
        source_row: value(2, "after"),
      })
    );
    const oldest = groupVersions(revisions).at(-1);
    if (!oldest) throw new Error("no versions");
    expect([...heldAt(revisions, oldest, TASK).properties]).toEqual([
      [1, null],
      [2, "before"],
    ]);
  });
});

describe("changesIn", () => {
  it("reads a signing as the signature the server reads back", () => {
    const row = (signed: object) => ({
      entity_type: "task",
      entity_id: TASK.id,
      tag_id: 9,
      value_text: null,
      value_datetime: null,
      value_user_id: null,
      ...signed,
    });
    const signedAt = at(60);
    const changes = changesIn(
      newestFirst(
        buildRevision({
          source: "tag_values",
          action: "deleted",
          changes: null,
          source_row: row({}),
        }),
        buildRevision({
          source: "tag_values",
          action: "created",
          changes: null,
          source_row: row({ value_text: "Grace", value_datetime: signedAt, value_user_id: 3 }),
        })
      ),
      TASK
    );
    expect([...changes.tags]).toEqual([
      [9, { from: null, to: { user: { id: 3 }, name: "Grace", signed_at: signedAt } }],
    ]);
  });

  it("reads a link's other end, whichever side the item is on", () => {
    const changes = changesIn(
      [
        buildRevision({
          source: "relationships",
          action: "created",
          changes: null,
          source_row: {
            source_type: "file",
            source_id: 3,
            target_type: "task",
            target_id: TASK.id,
            relationship_type: "attached",
          },
        }),
      ],
      TASK
    );
    expect([...changes.filed.values()]).toEqual([
      expect.objectContaining({ kind: "file", id: 3, relation: "attached", was: false, is: true }),
    ]);
  });

  it("doesn't call a link made another kind a new one", () => {
    const changes = changesIn(
      [
        buildRevision({
          source: "relationships",
          action: "updated",
          changes: { relationship_type: "depends_on" },
          source_row: {
            source_type: "task",
            source_id: TASK.id,
            target_type: "task",
            target_id: 3,
            relationship_type: "starts_after_start",
            removed_at: null,
          },
        }),
      ],
      TASK
    );
    expect(changes.filed.size).toBe(0);
    expect(changes.other).toBe(true);
  });

  it("says the body was edited, and keeps the upload a version added", () => {
    const changes = changesIn(
      [
        buildRevision({ source: "files", action: "edited", changes: null, source_row: null }),
        buildRevision({
          source: "file_versions",
          action: "created",
          changes: null,
          source_row: { id: 41, file_id: 7, version_number: 3, original_filename: "plan.pdf" },
        }),
      ],
      { kind: "file", id: 7 }
    );
    expect(changes.edited).toBe(true);
    expect(changes.fields.size).toBe(0);
    expect(changes.uploads).toEqual([{ id: 41, number: 3, filename: "plan.pdf", added: true }]);
  });
});
