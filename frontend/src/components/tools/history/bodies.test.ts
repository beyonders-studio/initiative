import { describe, expect, it } from "vitest";

import { buildRevision } from "@/__tests__/factories";

import {
  bodyAt,
  bodySavedSince,
  cellMarks,
  cellSteps,
  documentChanges,
  documentSteps,
  elementMarks,
  elementSteps,
  markedScene,
} from "./bodies";

/** A body save, as the server records one. */
const saved = (id: number) =>
  buildRevision({ id, source: "files", action: "edited", changes: null, source_row: null });

/** A rename, which is no body save. */
const renamed = (id: number) => buildRevision({ id });

/** A document of these blocks, each a paragraph or a heading of its words. */
const doc = (...blocks: (string | [string, string])[]) => ({
  root: {
    type: "root",
    children: blocks.map((block) => {
      const [type, text] = Array.isArray(block) ? block : ["paragraph", block];
      return { type, children: [{ type: "text", text }] };
    }),
  },
});

describe("bodyAt", () => {
  // Newest first, as the server answers.
  const revisions = [renamed(9), saved(7), renamed(5), saved(3), renamed(2)];

  it("shows the body at a version's last save, or the last one before it", () => {
    expect(bodyAt(revisions, 7, false)).toEqual({ revision: 7 });
    expect(bodyAt(revisions, 9, false)).toEqual({ revision: 7 });
    expect(bodyAt(revisions, 5, false)).toEqual({ revision: 3 });
  });

  it("reads older history before saying no save of it was kept", () => {
    expect(bodyAt(revisions, 2, true)).toBe("load");
    expect(bodyAt(revisions, 2, false)).toBe("unkept");
  });

  it("shows the body as it is now where it was never saved since history began", () => {
    expect(bodyAt([renamed(4), renamed(2)], 2, false)).toBe("current");
  });

  it("knows whether the body was saved after a version", () => {
    expect(bodySavedSince(revisions, 5)).toBe(true);
    expect(bodySavedSince(revisions, 7)).toBe(false);
  });
});

describe("documentChanges", () => {
  it("marks blocks that came and went, and the words of one that changed", () => {
    const blocks = documentChanges(
      doc(["heading", "Plan"], "Buy milk today", "Walk the dog"),
      doc(["heading", "Plan"], "Buy oat milk today", "Call the vet")
    );

    const marked = (index: number) =>
      blocks[index].pieces.flatMap((piece) =>
        piece.mark ? [[piece.mark, piece.text.trim()]] : []
      );
    expect(blocks[0]).toEqual({ type: "heading", pieces: [{ text: "Plan" }] });
    expect(blocks[1].mark).toBe("changed");
    expect(marked(1)).toEqual([["added", "oat"]]);
    expect(blocks[2].mark).toBe("changed");
    expect(marked(2)).toEqual([
      ["removed", "Walk"],
      ["added", "Call"],
      ["removed", "dog"],
      ["added", "vet"],
    ]);
    // Read in order, a changed block still says its new words.
    expect(
      blocks[2].pieces
        .filter((piece) => piece.mark !== "removed")
        .map((piece) => piece.text)
        .join("")
    ).toBe("Call the vet");
  });

  it("marks a block added or removed whole where nothing replaced it", () => {
    expect(documentChanges(doc("One"), doc("One", "Two")).at(-1)).toEqual({
      type: "paragraph",
      mark: "added",
      pieces: [{ text: "Two", mark: "added" }],
    });
    expect(documentChanges(doc("One", "Two"), doc("Two"))[0]).toEqual({
      type: "paragraph",
      mark: "removed",
      pieces: [{ text: "One", mark: "removed" }],
    });
  });

  it("marks nothing in a document that did not change", () => {
    expect(documentChanges(doc("Same"), doc("Same")).some((block) => block.mark)).toBe(false);
  });

  it("tells apart blocks with the same words, putting a removed one down to its step", () => {
    const bodies = [
      doc("Intro", "Same", "Body", "Same"),
      // One person takes out the second "Same"; the next rewrites the intro.
      doc("Intro", "Same", "Body"),
      doc("Welcome", "Same", "Body"),
    ];
    const blocks = documentSteps(documentChanges(bodies[0], bodies[2]), bodies);
    expect(blocks.filter((block) => block.mark).map((block) => [block.mark, block.step])).toEqual([
      ["changed", 2],
      ["removed", 1],
    ]);
  });

  it("puts each changed block down to the step that made it as it ends", () => {
    const bodies = [
      doc("Intro", "Agenda", "Old notes"),
      // One person rewrites the intro and drops the notes; the next writes
      // the agenda.
      doc("Welcome", "Agenda"),
      doc("Welcome", "Agenda for Monday"),
    ];
    const blocks = documentSteps(documentChanges(bodies[0], bodies[2]), bodies);
    expect(blocks.map((block) => [block.mark, block.step])).toEqual([
      ["changed", 1],
      ["changed", 2],
      ["removed", 1],
    ]);
  });
});

describe("cellMarks", () => {
  const book = (cells: Record<string, unknown>) => ({ sheets: [{ id: "s1", cells }] });

  it("marks each cell whose value came, went or changed, by sheet", () => {
    expect(
      cellMarks(
        book({ "0:0": 1, "0:1": "a", "1:0": "x" }),
        // An emptied cell's value is blank, not new.
        book({ "0:0": 2, "1:0": "x", "2:2": "", "3:3": true })
      )
    ).toEqual({ s1: { "0:0": "changed", "0:1": "removed", "3:3": "added" } });
  });

  it("marks a whole new sheet's cells as added", () => {
    expect(cellMarks({ sheets: [] }, book({ "0:0": "new" }))).toEqual({ s1: { "0:0": "added" } });
  });

  it("puts each changed cell down to the last step that changed it", () => {
    const bodies = [
      book({ "0:0": 1 }),
      book({ "0:0": 2, "1:1": "a" }),
      book({ "0:0": 3, "1:1": "a" }),
    ];
    expect(cellSteps(bodies)).toEqual({ s1: { "0:0": 2, "1:1": 1 } });
  });
});

describe("whiteboard marks", () => {
  const scene = (...elements: Record<string, unknown>[]) => ({ elements, appState: {}, files: {} });

  it("marks elements by id, a change by its version, and draws what went faintly", () => {
    const before = scene(
      { id: "a", version: 1, strokeColor: "#000" },
      { id: "b", version: 1, strokeColor: "#000" },
      { id: "c", version: 1, strokeColor: "#000" }
    );
    const after = scene(
      { id: "a", version: 1, strokeColor: "#000" },
      { id: "b", version: 2, strokeColor: "#000" },
      { id: "c", version: 3, isDeleted: true },
      { id: "d", version: 1, strokeColor: "#000" }
    );

    expect(Object.fromEntries(elementMarks(before, after))).toEqual({
      b: "changed",
      c: "removed",
      d: "added",
    });
    const marked = markedScene(before, after, (id) => `ink of ${id}`).elements as Record<
      string,
      unknown
    >[];
    const byId = (id: string) => marked.filter((element) => element.id === id);
    expect(byId("a")[0].strokeColor).toBe("#000");
    expect(byId("b")[0].strokeColor).toBe("ink of b");
    expect(byId("d")[0].strokeColor).toBe("ink of d");
    // What went is drawn again where it was, from the version before.
    expect(byId("c").at(-1)).toMatchObject({ strokeColor: "ink of c", opacity: 40 });
  });

  it("puts each changed element down to the last step that changed it", () => {
    const one = scene({ id: "a", version: 1 }, { id: "b", version: 1 });
    const two = scene({ id: "a", version: 2 }, { id: "b", version: 1 });
    const three = scene({ id: "a", version: 2 }, { id: "b", version: 2 }, { id: "c", version: 1 });
    expect(Object.fromEntries(elementSteps([one, two, three]))).toEqual({ a: 1, b: 2, c: 2 });
  });
});
