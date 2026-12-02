/**
 * A sheet's rows (or columns) as ids in order.
 *
 * Every line has an id, and lines are ordered by a fractional key: a string
 * of base-62 digits compared character by character, so a new key fits
 * between any two others and an insert touches only the line it adds. A
 * sheet is as long as anybody scrolls, so most lines are never written: the
 * line with integer id ``k`` exists from the start, sorting by
 * {@link defaultKey}``(k)``, and only a line that was added, moved or
 * deleted has an entry of its own. A sheet nobody restructured therefore has
 * no entries at all, and its ids are its old positions.
 *
 * Ties (two people inserting at the same spot pick the same key) break by
 * id, so every peer orders lines the same way.
 */

export type LineAxis = "row" | "col";

/** A line's own entry: where it sorts, and whether it was deleted. A deleted
 *  line keeps its key, so a range that ended on it knows where it was. */
export interface LineEntry {
  key: string;
  deleted?: true;
}

const DIGITS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz";
const BASE = DIGITS.length;
const WIDTH = 4;
/** Integer ids stop here; no sheet comes near it (the grid has 100,000 rows). */
const IMPLICIT_LIMIT = BASE ** WIDTH;
const KEY_RE = /^[0-9A-Za-z]{1,64}$/;
const INTEGER_ID_RE = /^(0|[1-9]\d{0,7})$/;

/** The key the line with integer id ``k`` sorts by until it is moved. The
 *  leading ``1`` leaves room before line 0, and the trailing ``V`` room
 *  between two neighbours without a key ever ending in ``0``. */
export const defaultKey = (k: number): string => {
  let digits = "";
  let n = k;
  for (let i = 0; i < WIDTH; i++) {
    digits = DIGITS[n % BASE] + digits;
    n = Math.floor(n / BASE);
  }
  return `1${digits}V`;
};

const implicitId = (id: string): number | null => {
  if (!INTEGER_ID_RE.test(id)) return null;
  const k = Number(id);
  return k < IMPLICIT_LIMIT ? k : null;
};

/** A key strictly between ``a`` and ``b`` (``a < b``; ``""`` is before every
 *  key and ``null`` after every key). Where there is room the digit is picked
 *  at random, so two people inserting at the same spot rarely tie. */
const between = (a: string, b: string | null): string => {
  let n = 0;
  if (b !== null) while (n < b.length && (a[n] ?? "0") === b[n]) n++;
  if (n > 0 && b !== null) return b.slice(0, n) + between(a.slice(n), b.slice(n));
  const lo = a ? DIGITS.indexOf(a[0]) : 0;
  const hi = b ? DIGITS.indexOf(b[0]) : BASE;
  if (hi - lo > 1) return DIGITS[lo + 1 + Math.floor(Math.random() * (hi - lo - 1))];
  if (b && b.length > 1) return b[0];
  return DIGITS[lo] + between(a.slice(1), null);
};

/** ``count`` keys in order strictly between ``a`` and ``b``, split in halves
 *  so they stay short however many there are. */
const keysBetween = (a: string, b: string | null, count: number): string[] => {
  if (count <= 0) return [];
  const mid = between(a, b);
  const left = Math.floor((count - 1) / 2);
  return [...keysBetween(a, mid, left), mid, ...keysBetween(mid, b, count - 1 - left)];
};

const compare = (keyA: string, idA: string, keyB: string, idB: string): number =>
  keyA < keyB ? -1 : keyA > keyB ? 1 : idA < idB ? -1 : idA > idB ? 1 : 0;

/** Mint an id for a new line. Never all digits, so it can't be mistaken for
 *  a line that has always been there. */
export const newLineId = (): string => {
  const uuid = globalThis.crypto?.randomUUID?.();
  const random = uuid
    ? uuid.replace(/-/g, "").slice(0, 10)
    : Math.random().toString(36).slice(2, 12);
  return `n${random}`;
};

/** The entry stored under ``value``, or ``null`` when it isn't one: a value a
 *  client wrote outside these rules reads as absent. */
export const readLineEntry = (value: unknown): LineEntry | null => {
  if (!value || typeof value !== "object") return null;
  const { key, deleted } = value as { key?: unknown; deleted?: unknown };
  if (typeof key !== "string" || !KEY_RE.test(key) || key.endsWith("0")) return null;
  return deleted === true ? { key, deleted: true } : { key };
};

interface Placed {
  id: string;
  key: string;
  /** Its position among the live lines. */
  pos: number;
}

export class Axis {
  /** Lines with an entry that are live, in order. */
  private readonly placed: Placed[] = [];
  private readonly placedIndex = new Map<string, number>();
  /** Integer ids that have an entry (moved or deleted), ascending: they are
   *  no longer where their default key would put them. */
  private readonly held: number[] = [];
  private readonly heldSet = new Set<number>();
  /** Every entry, deleted ones included. */
  private readonly entries = new Map<string, LineEntry>();

  constructor(entries: Iterable<[string, unknown]> = []) {
    const live: { id: string; key: string }[] = [];
    for (const [id, value] of entries) {
      const entry = readLineEntry(value);
      if (!entry) continue;
      this.entries.set(id, entry);
      const k = implicitId(id);
      if (k !== null) this.held.push(k);
      if (!entry.deleted) live.push({ id, key: entry.key });
    }
    this.held.sort((a, b) => a - b);
    for (const k of this.held) this.heldSet.add(k);
    live.sort((a, b) => compare(a.key, a.id, b.key, b.id));
    live.forEach((line, i) => {
      this.placed.push({ ...line, pos: i + this.implicitBefore(line.key, line.id) });
      this.placedIndex.set(line.id, i);
    });
  }

  /** How many held integer ids are below ``bound``. */
  private heldBelow(bound: number): number {
    let lo = 0;
    let hi = this.held.length;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (this.held[mid] < bound) lo = mid + 1;
      else hi = mid;
    }
    return lo;
  }

  /** How many never-moved integer lines sort before ``(key, id)``. */
  private implicitBefore(key: string, id: string): number {
    let lo = 0;
    let hi = IMPLICIT_LIMIT;
    while (lo < hi) {
      const mid = Math.floor((lo + hi) / 2);
      if (compare(defaultKey(mid), String(mid), key, id) < 0) lo = mid + 1;
      else hi = mid;
    }
    return lo - this.heldBelow(lo);
  }

  /** How many placed lines sort before ``(key, id)``. */
  private placedBefore(key: string, id: string): number {
    let lo = 0;
    let hi = this.placed.length;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      const p = this.placed[mid];
      if (compare(p.key, p.id, key, id) < 0) lo = mid + 1;
      else hi = mid;
    }
    return lo;
  }

  /** The id of the line at ``pos``. Every position has one. */
  idAt(pos: number): string {
    let lo = 0;
    let hi = this.placed.length;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (this.placed[mid].pos <= pos) lo = mid + 1;
      else hi = mid;
    }
    // ``lo`` placed lines sit at or before ``pos``.
    const last = this.placed[lo - 1];
    if (last && last.pos === pos) return last.id;
    // The rest are never-moved lines: the ``rank``-th of them, skipping the
    // held ids. The smallest fixed point of ``k = rank + held(≤ k)`` is it.
    const rank = pos - lo;
    let k = rank;
    for (;;) {
      const next = rank + this.heldBelow(k + 1);
      if (next === k) return String(k);
      k = next;
    }
  }

  /** Where the line ``id`` is, or ``null`` when it was deleted (or never
   *  existed). */
  positionOf(id: string): number | null {
    const index = this.placedIndex.get(id);
    if (index !== undefined) return this.placed[index].pos;
    const k = implicitId(id);
    if (k === null || this.heldSet.has(k)) return null;
    return k - this.heldBelow(k) + this.placedBefore(defaultKey(k), id);
  }

  /** Where the line ``id`` is, or for a deleted one, the position of the
   *  first live line after where it was. ``null`` for an id never seen. */
  slotOf(id: string): number | null {
    const pos = this.positionOf(id);
    if (pos !== null) return pos;
    const entry = this.entries.get(id);
    if (!entry) return null;
    return this.placedBefore(entry.key, id) + this.implicitBefore(entry.key, id);
  }

  /** The lines from ``start`` to ``end``, in either order, as positions, and
   *  whether ``end`` now lies before ``start`` (a sort can swap them). Two
   *  lines still here span whatever lies between them now; an end that was
   *  deleted narrows the span to the lines still inside where it was. ``null``
   *  when nothing is left, or for an id never seen. */
  span(start: string, end: string): [number, number, boolean] | null {
    // A deleted line sits between the lines either side of where it was.
    const at = (id: string): number | null => {
      const slot = this.slotOf(id);
      return this.positionOf(id) ?? (slot === null ? null : slot - 0.5);
    };
    const a = at(start);
    const b = at(end);
    if (a === null || b === null) return null;
    const lo = Math.ceil(Math.min(a, b));
    const hi = Math.floor(Math.max(a, b));
    return lo <= hi ? [lo, hi, b < a] : null;
  }

  /** The key the line ``id`` sorts by now. */
  keyOf(id: string): string {
    const index = this.placedIndex.get(id);
    if (index !== undefined) return this.placed[index].key;
    const k = implicitId(id);
    return k === null ? "" : defaultKey(k);
  }

  /** Whether the line ``id`` has an entry of its own. */
  hasEntry(id: string): boolean {
    return this.entries.has(id);
  }

  /** Keys for ``count`` new lines inserted before the line now at ``pos``. */
  keysAt(pos: number, count: number): string[] {
    const before = pos > 0 ? this.keyOf(this.idAt(pos - 1)) : "";
    // Lines can share a key after concurrent inserts; the new ones then go
    // before the next key that is strictly later.
    let after = pos;
    while (this.keyOf(this.idAt(after)) <= before) after++;
    return keysBetween(before, this.keyOf(this.idAt(after)), count);
  }

  /** The highest position of any placed line, or -1. */
  get lastPlaced(): number {
    return this.placed.length > 0 ? this.placed[this.placed.length - 1].pos : -1;
  }
}

/** The entries that move the lines at ``positions`` (in their new order) into
 *  the slots those positions occupy now, as a sort does: the slots' keys are
 *  handed out again, so nothing outside them moves. ``null`` for an entry
 *  means the line is back on its default key and needs none. */
export const reorderEntries = (
  axis: Axis,
  positions: readonly number[]
): Map<string, LineEntry | null> => {
  const ids = positions.map((p) => axis.idAt(p));
  let keys = [...positions].sort((a, b) => a - b).map((p) => axis.keyOf(axis.idAt(p)));
  // Tied keys would leave the order to the ids; fresh ones keep the sort.
  if (keys.some((key, i) => i > 0 && key <= keys[i - 1])) {
    const first = Math.min(...positions);
    const last = Math.max(...positions);
    const before = first > 0 ? axis.keyOf(axis.idAt(first - 1)) : "";
    let after = last + 1;
    while (axis.keyOf(axis.idAt(after)) <= before) after++;
    keys = keysBetween(before, axis.keyOf(axis.idAt(after)), ids.length);
  }
  const out = new Map<string, LineEntry | null>();
  ids.forEach((id, i) => {
    const key = keys[i];
    if (key === axis.keyOf(id)) return;
    const k = implicitId(id);
    out.set(id, k !== null && key === defaultKey(k) ? null : { key });
  });
  return out;
};

/** Where positions on a sheet went after its lines changed: ``to`` follows a
 *  deleted line to the one that took its place, ``exactly`` says ``null``. */
export interface LineMover {
  to: (pos: { row: number; col: number }) => { row: number; col: number };
  exactly: (pos: { row: number; col: number }) => { row: number; col: number } | null;
}

/** Where the line at ``pos`` on ``from`` is on ``to``: the same line after
 *  others were added, moved or deleted, or for one that was deleted, the line
 *  that took its place. State that points at lines (a cursor, an open edit)
 *  follows them with it. */
export const followLine = (from: Axis, to: Axis, pos: number): number => {
  const id = from.idAt(pos);
  return to.positionOf(id) ?? to.slotOf(id) ?? pos;
};
