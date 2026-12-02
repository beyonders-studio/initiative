/**
 * A body's history: which saved body a version of the item shows, what
 * changed in it between two versions, and which step between them made each
 * change, for each kind of body.
 *
 * A body (a document's words, a spreadsheet's cells, a whiteboard's drawing)
 * is not a column, so a revision of one carries no values: the server keeps
 * each save as an `edited` revision and answers the body as it was at one of
 * them. Comparing them is the browser's, done here.
 *
 * A comparison runs through the body after each version between the two
 * (`Bodies`, oldest first: the body compared with, then the body after each
 * step). What changed is told by the first and the last; which step made a
 * change, by the first step after which it holds as it does at the end.
 */

import { diffArrays, diffWords } from "diff";

import type { RevisionRead } from "@/api/generated/initiativeAPI.schemas";

/** How two versions of a body compare: a document by its blocks and their
 *  words, a spreadsheet by its cells, a whiteboard by its elements. */
export type BodyKind = "document" | "sheet" | "whiteboard";

/** What the server records a body save as. */
export const BODY_SAVED = "edited";

/** Whether a revision is a save of the item's body. */
export const isBodySave = (revision: Pick<RevisionRead, "action">): boolean =>
  revision.action === BODY_SAVED;

/**
 * Which body a version shows: the body at one of its saves; the body as the
 * item holds it now, where nothing kept a save of it (it has not changed since
 * history began); none, where it was saved only after the version, so what it
 * held then was never kept; or `load` while older history has to be read
 * before it can be told.
 */
export type BodyAt = { revision: number } | "current" | "unkept" | "load";

/**
 * The body as it was at a version (`versionId`, its newest revision), from
 * the revisions read so far (newest first): its last save at or before the
 * version. `more` says older revisions are still to be read.
 */
export const bodyAt = (
  revisions: readonly RevisionRead[],
  versionId: number,
  more: boolean
): BodyAt => {
  const saves = revisions.filter(isBodySave);
  const at = saves.find((revision) => revision.id <= versionId);
  if (at) return { revision: at.id };
  if (more) return "load";
  return saves.length ? "unkept" : "current";
};

/** Whether the body was saved after the version: what a restore puts back. */
export const bodySavedSince = (revisions: readonly RevisionRead[], versionId: number): boolean =>
  revisions.some((revision) => isBodySave(revision) && revision.id > versionId);

/** The words of a rich text node, a block to a line. */
export const textOf = (node: unknown): string => {
  if (typeof node !== "object" || node === null) return "";
  const { text, children } = node as { text?: unknown; children?: unknown };
  if (typeof text === "string") return text;
  if (!Array.isArray(children)) return "";
  const inline = children.some((child) => typeof child?.text === "string");
  return children.map(textOf).join(inline ? "" : "\n");
};

/** What came, went or changed between two versions. */
export type Mark = "added" | "removed" | "changed";

/** A run of a block's words, marked where it came or went. */
export type Piece = { text: string; mark?: Exclude<Mark, "changed"> };

/** One block of a document as Show changes draws it: `step` is the step
 *  that made it as it ends, or took it out, for a block that changed. */
export type DocumentBlock = { type: string; mark?: Mark; pieces: Piece[]; step?: number };

/** A body after each step of a comparison, oldest first: the first is the
 *  body compared with, the last the one compared. */
export type Bodies = readonly unknown[];

/** The last step after which `changed` says the body moved, scanning back
 *  from the end; the last step where none does. */
const lastStep = (bodies: Bodies, changed: (step: number) => boolean): number => {
  for (let step = bodies.length - 1; step > 0; step--) if (changed(step)) return step;
  return bodies.length - 1;
};

type Block = { type: string; text: string };

/** A document's blocks, each as its type and words. */
const blocksOf = (content: unknown): Block[] => {
  const children = (content as { root?: { children?: unknown } } | null)?.root?.children;
  return Array.isArray(children)
    ? children.map((block) => ({
        type: typeof block?.type === "string" ? block.type : "paragraph",
        text: textOf(block),
      }))
    : [];
};

const whole = (block: Block, mark: Exclude<Mark, "changed">): DocumentBlock => ({
  type: block.type,
  mark,
  pieces: [{ text: block.text, mark }],
});

/**
 * A document (`current`) against the one before it (`previous`), block by
 * block: a block that stayed is drawn as it is, one that came or went whole,
 * and one that changed in place word by word.
 */
export const documentChanges = (previous: unknown, current: unknown): DocumentBlock[] => {
  const parts = diffArrays(blocksOf(previous), blocksOf(current), {
    comparator: (a, b) => a.type === b.type && a.text === b.text,
  });
  const blocks: DocumentBlock[] = [];
  for (let index = 0; index < parts.length; index++) {
    const part = parts[index];
    const next = parts[index + 1];
    if (part.removed && next?.added) {
      // Blocks taken out where others went in changed in place, pair by pair.
      const count = Math.max(part.value.length, next.value.length);
      for (let at = 0; at < count; at++) {
        const before = part.value[at];
        const after = next.value[at];
        if (before && after) {
          blocks.push({
            type: after.type,
            mark: "changed",
            pieces: diffWords(before.text, after.text).map((piece) =>
              piece.added || piece.removed
                ? { text: piece.value, mark: piece.added ? "added" : "removed" }
                : { text: piece.value }
            ),
          });
        } else if (before) blocks.push(whole(before, "removed"));
        else if (after) blocks.push(whole(after, "added"));
      }
      index++;
      continue;
    }
    for (const block of part.value) {
      blocks.push(
        part.added || part.removed
          ? whole(block, part.added ? "added" : "removed")
          : { type: block.type, pieces: [{ text: block.text }] }
      );
    }
  }
  return blocks;
};

/** A block's type and words, as one comparable key. */
const blockKey = (type: string, text: string) => `${type}\u0000${text}`;

/**
 * `blocks` (a document's changes over `bodies`) with each changed block put
 * down to its step: a block that came or changed to the step after which it
 * reads as it ends, one that went to the step that took it out. Blocks with
 * the same words are counted, so each is put down to a step of its own.
 */
export const documentSteps = (blocks: DocumentBlock[], bodies: Bodies): DocumentBlock[] => {
  const counts = bodies.map((body) => {
    const held = new Map<string, number>();
    for (const block of blocksOf(body)) {
      const key = blockKey(block.type, block.text);
      held.set(key, (held.get(key) ?? 0) + 1);
    }
    return held;
  });
  // The steps where a block's count went up (or down), once per block,
  // handed out latest first (or earliest first).
  const queues = new Map<string, number[]>();
  const next = (key: string, went: boolean): number => {
    const queueKey = `${went ? "-" : "+"}${key}`;
    let queue = queues.get(queueKey);
    if (!queue) {
      queue = [];
      for (let step = 1; step < bodies.length; step++) {
        const moved = (counts[step].get(key) ?? 0) - (counts[step - 1].get(key) ?? 0);
        for (let each = 0; each < Math.abs(moved); each++) if (moved < 0 === went) queue.push(step);
      }
      if (!went) queue.reverse();
      queues.set(queueKey, queue);
    }
    return queue.shift() ?? bodies.length - 1;
  };
  return blocks.map((block) => {
    if (!block.mark) return block;
    const went = block.mark === "removed";
    const words = block.pieces.filter((piece) => went || piece.mark !== "removed");
    return {
      ...block,
      step: next(blockKey(block.type, words.map((piece) => piece.text).join("")), went),
    };
  });
};

/** What a cell's value moving from `from` to `to` is, or null for none. */
const cellMark = (from: unknown, to: unknown): Mark | null => {
  if (isBlank(from)) return isBlank(to) ? null : "added";
  if (isBlank(to)) return "removed";
  return from === to ? null : "changed";
};

/** Each sheet's marked cells, by the sheet's id and the cell's key. */
export type CellMarks = Record<string, Record<string, Mark>>;

/** The colour each changed cell is tinted, by the sheet's id and the cell's
 *  key: a version of a workbook as its history draws it. */
export type CellTints = Record<string, Record<string, string>>;

const cellsOf = (content: unknown): Map<string, Readonly<Record<string, unknown>>> => {
  const sheets = (content as { sheets?: unknown } | null)?.sheets;
  return new Map(
    Array.isArray(sheets)
      ? sheets.flatMap((sheet) =>
          typeof sheet?.id === "string" ? [[sheet.id, sheet.cells ?? {}] as const] : []
        )
      : []
  );
};

const isBlank = (value: unknown): boolean => value == null || value === "";

/** A spreadsheet (`current`) against the one before it: each cell whose
 *  value came, went or changed. */
export const cellMarks = (previous: unknown, current: unknown): CellMarks => {
  const before = cellsOf(previous);
  const after = cellsOf(current);
  const marks: CellMarks = {};
  for (const sheet of new Set([...before.keys(), ...after.keys()])) {
    const was = before.get(sheet) ?? {};
    const is = after.get(sheet) ?? {};
    const sheetMarks: Record<string, Mark> = {};
    for (const key of new Set([...Object.keys(was), ...Object.keys(is)])) {
      const mark = cellMark(was[key], is[key]);
      if (mark) sheetMarks[key] = mark;
    }
    if (Object.keys(sheetMarks).length) marks[sheet] = sheetMarks;
  }
  return marks;
};

/** Each cell that changed over `bodies`, by the sheet's id and the cell's
 *  key, put down to the last step that changed it. */
export const cellSteps = (bodies: Bodies): Record<string, Record<string, number>> => {
  const cells = bodies.map(cellsOf);
  const valueAt = (step: number, sheet: string, key: string) => cells[step].get(sheet)?.[key];
  const steps: Record<string, Record<string, number>> = {};
  for (const [sheet, marked] of Object.entries(cellMarks(bodies[0], bodies.at(-1)))) {
    steps[sheet] = Object.fromEntries(
      Object.keys(marked).map((key) => [
        key,
        lastStep(
          bodies,
          (step) => cellMark(valueAt(step - 1, sheet, key), valueAt(step, sheet, key)) !== null
        ),
      ])
    );
  }
  return steps;
};

type Element = { id?: unknown; version?: unknown; isDeleted?: unknown } & Record<string, unknown>;

const elementsOf = (content: unknown): Element[] => {
  const elements = (content as { elements?: unknown } | null)?.elements;
  return Array.isArray(elements)
    ? elements.filter((element): element is Element => typeof element?.id === "string")
    : [];
};

const live = (elements: Element[]) =>
  new Map(elements.filter((element) => !element.isDeleted).map((element) => [element.id, element]));

/** A whiteboard (`current`) against the one before it: each element that
 *  came, went or changed, by its id, a change by its `version`. */
export const elementMarks = (previous: unknown, current: unknown): Map<string, Mark> => {
  const before = live(elementsOf(previous));
  const after = live(elementsOf(current));
  const marks = new Map<string, Mark>();
  for (const [id, element] of after) {
    const was = before.get(id);
    if (!was) marks.set(String(id), "added");
    else if (was.version !== element.version) marks.set(String(id), "changed");
  }
  for (const id of before.keys()) if (!after.has(id)) marks.set(String(id), "removed");
  return marks;
};

/** Each element that changed over `bodies`, by its id, put down to the last
 *  step that changed it. */
export const elementSteps = (bodies: Bodies): Map<string, number> => {
  const each = bodies.map((body, step) => (step ? elementMarks(bodies[step - 1], body) : null));
  return new Map(
    [...elementMarks(bodies[0], bodies.at(-1)).keys()].map((id) => [
      id,
      lastStep(bodies, (step) => Boolean(each[step]?.has(id))),
    ])
  );
};

/**
 * A whiteboard (`current`) drawn with what changed since `previous` marked:
 * an element that came or changed in the colour `ink` gives it, and one that
 * went back where it was, faint.
 */
export const markedScene = (
  previous: unknown,
  current: unknown,
  ink: (id: string) => string
): Record<string, unknown> => {
  const marks = elementMarks(previous, current);
  const paint = (element: Element, mark: Mark) => ({
    ...element,
    strokeColor: ink(String(element.id)),
    ...(mark === "removed" ? { opacity: 40 } : {}),
  });
  const elements = elementsOf(current).map((element) => {
    const mark = marks.get(String(element.id));
    return mark && !element.isDeleted ? paint(element, mark) : element;
  });
  const gone = [...live(elementsOf(previous)).values()]
    .filter((element) => marks.get(String(element.id)) === "removed")
    .map((element) => paint(element, "removed"));
  return { ...(current as Record<string, unknown>), elements: [...elements, ...gone] };
};
