/**
 * A body's history: which saved body a version of the item shows, and what
 * changed in it since the version before, for each kind of body.
 *
 * A body (a document's words, a spreadsheet's cells, a whiteboard's drawing)
 * is not a column, so a revision of one carries no values: the server keeps
 * each save as an `edited` revision and answers the body as it was at one of
 * them. Comparing two of them is the browser's, done here.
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

/** One block of a document as Show changes draws it. */
export type DocumentBlock = { type: string; mark?: Mark; pieces: Piece[] };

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

/** Each sheet's marked cells, by the sheet's id and the cell's key. */
export type CellMarks = Record<string, Record<string, Mark>>;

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
      const [from, to] = [was[key], is[key]];
      const mark: Mark | null = isBlank(from)
        ? isBlank(to)
          ? null
          : "added"
        : isBlank(to)
          ? "removed"
          : from === to
            ? null
            : "changed";
      if (mark) sheetMarks[key] = mark;
    }
    if (Object.keys(sheetMarks).length) marks[sheet] = sheetMarks;
  }
  return marks;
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

/** The colour each mark draws a whiteboard's element in. */
export const MARK_COLORS: Readonly<Record<Mark, string>> = {
  added: "#16a34a",
  changed: "#d97706",
  removed: "#dc2626",
};

/**
 * A whiteboard (`current`) drawn with what changed since `previous` marked:
 * an element that came or changed in its mark's colour, and one that went
 * back where it was, faint, in the colour of going.
 */
export const markedScene = (previous: unknown, current: unknown): Record<string, unknown> => {
  const marks = elementMarks(previous, current);
  const paint = (element: Element, mark: Mark) => ({
    ...element,
    strokeColor: MARK_COLORS[mark],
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
