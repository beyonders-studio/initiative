import { calculateZoomLevel } from "@lexical/utils";
import type { LexicalEditor } from "lexical";
import { useEffect, useState } from "react";

import {
  $getHeaderFooterSetup,
  type HeaderFooterPart,
  type HeaderFooterSetup,
  type HeaderFooterType,
} from "@/ui/editor/extensions/header-footer-extension";
import { PX_PER_TWIP } from "@/ui/lib/length";

/**
 * Lays a document out on separate pages, as it prints. The document stays one
 * run of blocks: what starts a page is pushed down to it, and a paragraph
 * that crosses the end of one has its lines moved past the space between
 * them. All of it is attributes and CSS on what the editor drew
 * (`editor-theme.css`), worked out on each screen and never saved.
 */

/** A piece of the document as it runs without pages, in px from its top: a
 *  block, a list item or a table's row. */
export interface Piece {
  top: number;
  bottom: number;
  /** Where each line starts, the first at `top`, for one that can part
   *  between them. */
  lines?: () => number[];
  /** Not left alone at the end of a page, as a heading is not. */
  keepNext?: boolean;
  /** What follows it starts a page. */
  breaksPage?: boolean;
  /** How tall the header rows are that its table repeats above it where it
   *  starts a page. */
  header?: number;
}

/** Where a piece goes: the page it starts on, how far down it is pushed to
 *  start that page (under its table's header, where that repeats), and its
 *  parts moved to later ones, each from `line` by `by`. */
interface Place {
  page: number;
  push: number;
  header?: number;
  cuts: { line: number; by: number }[];
}

/** A table's header rows as they repeat at the top of a page: a copy to show,
 *  how tall it is, and how far left of where the table shows it starts, where
 *  the table is scrolled sideways. */
interface RepeatedHeader {
  copy: HTMLElement;
  height: number;
  scrolled: number;
}

/** The text's area on a page, in px from the top of the first one's. */
export interface PageArea {
  top: number;
  height: number;
  /** Where a table goes on from the page before, whose lines a browser may
   *  draw on between the two: from the end of its last row there, across it,
   *  and the line it closes and opens with. */
  table?: { top: number; left: number; width: number; line: string; header?: RepeatedHeader };
  /** How much of it a tall header and footer take. */
  above?: number;
  below?: number;
}

/** The room a tall header and footer take from the text, past the margins. */
interface Taken {
  above: number;
  below: number;
}

/** What a page has for its text, and how far the next page's starts below it:
 *  past both margins and the desk between the sheets. */
export interface PageRoom {
  height: number;
  between: number;
  /** What its headers and footers take: the first page's, and the others'. */
  taken?: readonly [Taken, Taken];
}

/** Less than this over the end of a page is rounding. */
const SLACK = 0.5;

/** As a word processor and the PDF part a paragraph: at least two lines on
 *  each side. */
const LEAST_LINES = 2;

/** Put `pieces` on pages with `height` px of text each and `between` px from
 *  the end of one's to the start of the next's. One that cannot part and is
 *  taller than a page makes its page taller. */
export function placeOnPages(
  pieces: readonly Piece[],
  { height, between, taken }: PageRoom
): { places: Place[]; pages: PageArea[] } {
  const [first, others] = taken ?? [];
  const area = (top: number, of?: Taken): PageArea => ({
    top,
    height: height - (of ? of.above + of.below : 0),
    ...of,
  });
  const pages: PageArea[] = [area(0, first)];
  let shift = 0;
  let page = pages[0];
  let empty = true;
  let breaks = false;
  const end = () => page.top + page.height;
  const turn = () => {
    page = area(end() + (page.below ?? 0) + between + (others?.above ?? 0), others);
    pages.push(page);
  };
  /** How far the least of a piece that can stand on a page reaches. */
  const reach = (index: number): number => {
    const piece = pieces[index];
    const next = pieces[index + 1];
    if (piece.keepNext && next && !next.breaksPage) return reach(index + 1);
    if (piece.bottom + shift <= end() || !piece.lines) return piece.bottom;
    const lines = piece.lines();
    return lines.length < 2 * LEAST_LINES ? piece.bottom : lines[LEAST_LINES];
  };

  const places = pieces.map((piece, index): Place => {
    const place: Place = { page: pages.length - 1, push: 0, cuts: [] };
    const least = reach(index) + shift;
    // What a heading is kept with may not fit on any page beside it.
    const over =
      least - (piece.top + shift) <= area(0, others).height
        ? least
        : Math.min(least, piece.bottom + shift);
    if (!empty && (breaks || over > end() + SLACK)) {
      turn();
      empty = true;
      place.page = pages.length - 1;
      const header = piece.header ?? 0;
      // One that leaves its row no room on a page does not repeat.
      if (header + piece.bottom - piece.top <= page.height) place.header = header;
      place.push = page.top + (place.header ?? 0) - (piece.top + shift);
      shift += place.push;
    }
    breaks = false;
    if (piece.breaksPage) {
      breaks = true;
      return place;
    }
    empty = false;
    if (piece.bottom + shift <= end() + SLACK) return place;
    const lines = piece.lines?.() ?? [piece.top];
    let first = 0;
    for (let line = 0; line < lines.length; line++) {
      const bottom = lines[line + 1] ?? piece.bottom;
      if (bottom + shift <= end() + SLACK) continue;
      if (line === first) {
        page.height = bottom + shift - page.top;
        continue;
      }
      const alone = lines.length - line < LEAST_LINES && line - first > LEAST_LINES;
      if (alone) line--;
      turn();
      const by = page.top - (lines[line] + shift);
      place.cuts.push({ line, by });
      shift += by;
      first = line;
      // The line itself may be taller than the page it was moved to.
      line--;
    }
    return place;
  });
  return { places, pages };
}

/** What was last drawn on an element, to read past it and to undo it. */
interface Drawn {
  push: number;
  /** Each part moved, in px from the element's top as drawn. */
  cuts: { start: number; end: number; by: number }[];
}
const drawn = new WeakMap<HTMLElement, Drawn>();

/** Where an element's lines start, from its top as it runs without pages,
 *  until it is written in or resized (`usePages`). */
const lineTops = new WeakMap<HTMLElement, number[]>();

interface Block extends Piece {
  element: HTMLElement;
  /** What moves when it is pushed: itself, or the list or table it opens. */
  pushes: HTMLElement;
  row?: HTMLTableRowElement;
  /** The rows its table repeats above it where it starts a page. */
  headerRows?: HTMLTableRowElement[];
  /** How far inside `pushes` it starts. */
  inner: number;
  /** Where its own box ends, above a picture it holds that runs on. */
  end: number;
  /** How far down it a picture an earlier one holds runs beside it. */
  beside: number;
}

const HEADING = /^H[1-6]$/;

/** The rows of a table a page can end between, those a merged cell spans
 *  taken together. */
function rowGroups(table: HTMLTableElement): HTMLTableRowElement[][] {
  const groups: HTMLTableRowElement[][] = [];
  let through = -1;
  [...table.rows].forEach((row, index) => {
    if (index > through) groups.push([row]);
    else groups[groups.length - 1].push(row);
    for (const cell of row.cells) through = Math.max(through, index + (cell.rowSpan || 1) - 1);
  });
  return groups;
}

/** A list's items that hold words, in order; the others only hold a list. */
const itemsOf = (list: Element): HTMLElement[] =>
  [...list.children].flatMap((item) => {
    const nested = item.querySelector(":scope > ul, :scope > ol");
    return nested ? itemsOf(nested) : [item as HTMLElement];
  });

/** Where an element's lines are, as drawn: each one's top and bottom. */
function drawnLines(element: HTMLElement, y: (at: number) => number): [number, number][] {
  const range = document.createRange();
  const boxes = [...element.childNodes]
    // Out of the line: beside, behind or in front of the text.
    .filter((child) => !(child instanceof HTMLElement && child.querySelector("[data-wrap]")))
    .filter((child) => !(child instanceof HTMLElement && child.dataset.wrap))
    .flatMap((child) => {
      range.selectNode(child);
      return [...range.getClientRects()];
    })
    .filter((box) => box.height > 0)
    .map((box): [number, number] => [y(box.top), y(box.bottom)])
    .sort((a, b) => a[0] - b[0]);
  const lines: [number, number][] = [];
  for (const [top, bottom] of boxes) {
    const last = lines[lines.length - 1];
    if (last && top < (last[0] + last[1]) / 2) last[1] = Math.max(last[1], bottom);
    else lines.push([top, bottom]);
  }
  return lines;
}

/** How tall a table's row is without the space between pages, which a row
 *  that starts one shares, half each, with the row above it. */
export function rowHeight(row: HTMLElement): number {
  const pushed = (each: Element | null) =>
    each instanceof HTMLElement ? (drawn.get(each)?.push ?? 0) / 2 : 0;
  return row.offsetHeight - Math.round(pushed(row) + pushed(row.nextElementSibling));
}

/** Read the document as it would run without pages. */
function readBlocks(root: HTMLElement): Block[] {
  const zoom = calculateZoomLevel(root, true);
  const from = root.getBoundingClientRect().top;
  const y = (at: number) => (at - from) / zoom;
  const blocks: Block[] = [];
  // How far what is drawn has been moved down so far.
  let moved = 0;
  // The bottom of the last picture text wraps around.
  let beside = 0;

  // The blocks holding a picture or a shape at an edge, whose lines run
  // beside it.
  const holders = new Map<Element, HTMLElement[]>();
  for (const each of root.querySelectorAll<HTMLElement>(
    ':scope > * > :is([data-wrap="left"], [data-wrap="right"])'
  )) {
    if (!each.parentElement || getComputedStyle(each).float === "none") continue;
    holders.set(each.parentElement, [...(holders.get(each.parentElement) ?? []), each]);
  }

  const add = (
    element: HTMLElement,
    pushes: HTMLElement,
    { parts, ...more }: Pick<Block, "row" | "keepNext" | "breaksPage"> & { parts?: boolean } = {}
  ) => {
    const box = (more.row ?? element).getBoundingClientRect();
    const was = drawn.get(element);
    const top = y(box.top);
    const push = (pushes === element ? 0 : (drawn.get(pushes)?.push ?? 0)) + (was?.push ?? 0);
    moved += push;
    // A row's pushing border is half in the row above it.
    const start = top - moved + (more.row ? (was?.push ?? 0) / 2 : 0);
    const before = moved;
    const bottomDrawn = y(box.bottom);
    const cuts = (was?.cuts ?? []).filter(({ end }) => top + end < bottomDrawn - 1);
    for (const cut of cuts) moved += cut.by;
    const floats = holders.get(element) ?? [];
    const own = Math.max(0, ...floats.map((each) => y(each.getBoundingClientRect().bottom)));
    const block: Block = {
      element,
      pushes,
      top: start,
      inner: pushes === element ? 0 : top - y(pushes.getBoundingClientRect().top),
      bottom: Math.max(bottomDrawn, own) - moved,
      end: bottomDrawn - moved,
      beside: Math.max(0, beside - start),
      ...more,
    };
    if (parts && !floats.length) {
      block.lines = () => {
        const kept = lineTops.get(element);
        if (kept) return kept.map((line) => line + block.top);
        const read = drawnLines(element, y).map(([a, b]) => {
          const by = cuts.reduce((sum, cut) => sum + (a >= top + cut.end - 2 ? cut.by : 0), before);
          return [a - by, b - by];
        });
        // Each line takes half the space between its words and the next's.
        const lines = read.map(([a], index) => (index ? (read[index - 1][1] + a) / 2 : block.top));
        lineTops.set(
          element,
          lines.map((line) => line - block.top)
        );
        return lines;
      };
    }
    blocks.push(block);
    if (own) beside = own - before;
  };

  for (const child of root.children) {
    if (!(child instanceof HTMLElement) || child.dataset.headerFooter) continue;
    const table = child.tagName === "TABLE" ? child : child.firstElementChild;
    if (child.tagName === "UL" || child.tagName === "OL") {
      for (const [index, item] of itemsOf(child).entries()) {
        // A checklist's item draws its box where the lines would be moved.
        add(item, index ? item : child, { parts: item.role !== "checkbox" });
      }
    } else if (table instanceof HTMLTableElement && table.rows.length) {
      const first = blocks.length;
      const groups = rowGroups(table);
      // One since merged into the rows above it no longer starts a page.
      for (const row of groups.flatMap(([, ...rest]) => rest)) {
        if (drawn.has(row)) drawOn(row, { push: 0, cuts: [] }, 0, 0);
      }
      const isHeader = (row: HTMLTableRowElement) =>
        [...row.cells].every((cell) => cell.tagName === "TH");
      for (const [index, [row]] of groups.entries()) {
        add(row, index ? row : child, { row, keepNext: isHeader(row) });
      }
      // A row ends where the next starts, whatever its cells span.
      const last = blocks.length - 1;
      for (let index = first; index < last; index++) {
        blocks[index].bottom = blocks[index].end = blocks[index + 1].top;
      }
      // The space under the table is no part of its last row.
      blocks[last].bottom = y(table.getBoundingClientRect().bottom) - moved;
      blocks[last].end = y(child.getBoundingClientRect().bottom) - moved;
      const body = groups.findIndex((group) => !group.every(isHeader));
      if (body > 0) {
        const headerRows = groups.slice(0, body).flat();
        const header = blocks[first + body].top - blocks[first].top;
        for (const block of blocks.slice(first + body))
          Object.assign(block, { header, headerRows });
      }
    } else {
      add(child, child, {
        keepNext: HEADING.test(child.tagName),
        breaksPage: child.classList.contains("EditorTheme__pageBreak"),
        parts: child.tagName === "P",
      });
    }
  }
  return blocks;
}

const PUSH = "data-page-push";
const CUT = "data-page-cut";

/** The same to the nearest pixel or so: a zoomed page measures in fractions. */
const near = (a: number, b: number) => Math.abs(a - b) < 1;
const same = (a: Drawn | undefined, b: Drawn): boolean =>
  near(a?.push ?? 0, b.push) &&
  (a?.cuts.length ?? 0) === b.cuts.length &&
  b.cuts.every(
    ({ start, end, by }, index) =>
      near(a?.cuts[index].start ?? 0, start) &&
      near(a?.cuts[index].end ?? 0, end) &&
      near(a?.cuts[index].by ?? 0, by)
  );

/** Draw a push, as a margin (or a row's border) of `margin` px, and the
 *  parts moved. The outline that moves them starts under a picture running
 *  `beside` the element. */
function drawOn(element: HTMLElement, next: Drawn, margin: number, beside: number) {
  if (next.push) {
    element.setAttribute(PUSH, "");
    element.style.setProperty("--page-push", `${margin}px`);
  } else {
    element.removeAttribute(PUSH);
    element.style.removeProperty("--page-push");
  }
  if (next.cuts.length) {
    // One outline over every space between pages, joined down its left edge.
    const spaces = next.cuts.map(({ start, end }) => [Math.max(0, start - beside), end - beside]);
    const outline = spaces.map(([a, b]) => `0 ${a}px,100% ${a}px,100% ${b}px,0 ${b}px`).join();
    element.setAttribute(CUT, "");
    element.style.setProperty("--page-cut", `polygon(0 0,${outline})`);
    element.style.setProperty("--page-cut-end", `${spaces[spaces.length - 1][1]}px`);
  } else {
    element.removeAttribute(CUT);
    element.style.removeProperty("--page-cut");
    element.style.removeProperty("--page-cut-end");
  }
  if (next.push || next.cuts.length) drawn.set(element, next);
  else drawn.delete(element);
}

/** Take the pages off a document, to run it on as one. */
function clearPages(root: HTMLElement) {
  for (const element of root.querySelectorAll<HTMLElement>(`[${PUSH}],[${CUT}]`)) {
    drawOn(element, { push: 0, cuts: [] }, 0, 0);
  }
}

/** Lay the document in `root` out on pages once, telling whether anything
 *  moved. */
function layOnce(root: HTMLElement, room: PageRoom) {
  const blocks = readBlocks(root);
  const { places, pages } = placeOnPages(blocks, room);
  let changed = false;
  let shift = 0;
  let bottom = 0;
  const copies = new Map<HTMLTableRowElement[], HTMLElement>();
  blocks.forEach((block, index) => {
    const { page, push, cuts, header } = places[index];
    const { element, pushes, row, top } = block;
    // From the end of what is above it, whose margin and its own go into it.
    if (row && pushes === row && push) {
      const line = lineUnder(blocks[index - 1].row ?? row);
      const { scrolled, ...span } = tableSpan(row, root);
      const table: PageArea["table"] = { top: bottom, line, ...span };
      if (header && block.headerRows) {
        const copy = copies.get(block.headerRows) ?? copyRows(block.headerRows, root);
        copies.set(block.headerRows, copy);
        table.header = { copy, height: header, scrolled };
      }
      pages[page].table = table;
    }
    const margin = row && pushes === row ? push + 1 : top + shift + push - bottom - block.inner;
    shift += push;
    const at = top + shift;
    const lines = cuts.length ? (block.lines?.() ?? []) : [];
    const own: Drawn = {
      push: pushes === element ? push : 0,
      cuts: cuts.map(({ line, by }) => {
        const next = lines[line + 1] ?? block.bottom;
        // From inside the first line moved, which clears the one before it.
        const start = (lines[line] + next) / 2 + shift - at;
        const end = lines[line] + shift + by - at;
        shift += by;
        return { start, end, by };
      }),
    };
    bottom = block.end + shift;
    if (!same(drawn.get(element), own)) {
      changed = true;
      drawOn(element, own, margin, block.beside);
    }
    if (pushes !== element) {
      const outer: Drawn = { push, cuts: [] };
      if (!same(drawn.get(pushes), outer)) {
        changed = true;
        drawOn(pushes, outer, margin, 0);
      }
    }
  });
  return { changed, pages };
}

/** Moving one thing can change how what follows it lies (a picture beside
 *  other lines, say), so it is laid out until nothing moves. */
const MOST_PASSES = 5;

export function layOnPages(root: HTMLElement, room: PageRoom) {
  let laid = layOnce(root, room);
  for (let pass = 1; laid.changed && pass < MOST_PASSES; pass++) laid = layOnce(root, room);
  return laid.pages;
}

/** The line a table closes a page with, and opens the next: the one under its
 *  last row there. The grid's own `inset` draws as solid in a table. */
function lineUnder(row: HTMLTableRowElement): string {
  const { borderBottomWidth, borderBottomStyle, borderBottomColor } = getComputedStyle(
    row.cells[0]
  );
  return `${borderBottomWidth} ${borderBottomStyle.replace("inset", "solid")} ${borderBottomColor}`;
}

/** Where a table that goes on to another page shows, across the page: as much
 *  of it as does, where it scrolls sideways. */
function tableSpan(row: HTMLTableRowElement, root: HTMLElement) {
  const table = row.closest("table") ?? row;
  const zoom = calculateZoomLevel(root, true);
  const from = root.getBoundingClientRect().left;
  const box = table.getBoundingClientRect();
  const frame = table.parentElement ?? root;
  const shown = frame === root ? box : frame.getBoundingClientRect();
  const left = Math.max(box.left, shown.left);
  return {
    scrolled: (left - box.left) / zoom,
    left: (left - from) / zoom,
    width: (Math.min(box.right, shown.right) - left) / zoom,
  };
}

/** A copy of a table's header rows, its columns as wide as the table's. */
function copyRows(rows: HTMLTableRowElement[], root: HTMLElement): HTMLElement {
  const zoom = calculateZoomLevel(root, true);
  const table = rows[0].closest("table") as HTMLTableElement;
  const width = (element: Element) => `${element.getBoundingClientRect().width / zoom}px`;
  const copy = table.cloneNode() as HTMLElement;
  copy.removeAttribute(PUSH);
  Object.assign(copy.style, { margin: "0", tableLayout: "auto", width: width(table) });
  const body = copy.appendChild(document.createElement("tbody"));
  for (const row of rows) {
    const copied = body.appendChild(row.cloneNode(true) as HTMLTableRowElement);
    [...copied.cells].forEach((cell, index) => {
      Object.assign(cell.style, { minWidth: "0", width: width(row.cells[index]) });
    });
  }
  return copy;
}

/** How far from the edge of the page a header starts and a footer ends: half
 *  an inch, as Word's do. */
export const HEADER_DISTANCE = 720 * PX_PER_TWIP;

type PartKey = `${HeaderFooterPart}-${HeaderFooterType}`;

/** A document as laid out: its pages, and its headers and footers, copied to
 *  show on them. */
export interface Laid {
  pages: PageArea[];
  parts: Partial<Record<PartKey, HTMLElement>>;
  setup: HeaderFooterSetup;
}

const NOT_LAID: Laid = {
  pages: [],
  parts: {},
  setup: { firstPage: false, evenPages: false, start: 1 },
};

const partsOf = (root: HTMLElement) => {
  const parts: Laid["parts"] = {};
  for (const part of root.querySelectorAll<HTMLElement>(":scope > [data-header-footer]")) {
    parts[`${part.dataset.headerFooter}-${part.dataset.pages}` as PartKey] ??= part;
  }
  return parts;
};

/** The most of the text's height a header or a footer takes. */
export const mostTaken = (height: number) => height / 3;

/** What the headers and footers take from the text. Pages after the first all
 *  leave room for the taller of theirs, and the first page's footer has at
 *  least that, as the PDF lays them out. */
function takenBy(
  parts: Laid["parts"],
  { firstPage, evenPages }: HeaderFooterSetup,
  { height, margins }: { height: number; margins: { top: number; bottom: number } }
): PageRoom["taken"] {
  const past = (part: HeaderFooterPart, pages: HeaderFooterType) => {
    const over =
      HEADER_DISTANCE +
      (parts[`${part}-${pages}`]?.offsetHeight ?? 0) -
      margins[part === "header" ? "top" : "bottom"];
    return parts[`${part}-${pages}`] ? Math.min(Math.max(0, over), mostTaken(height)) : 0;
  };
  const each = (part: HeaderFooterPart) =>
    Math.max(past(part, "default"), evenPages ? past(part, "even") : 0);
  const others = { above: each("header"), below: each("footer") };
  if (!firstPage) return [others, others];
  return [
    { above: past("header", "first"), below: Math.max(past("footer", "first"), others.below) },
    others,
  ];
}

/** Which of `pages` is at `y`, in px from the top of the first one's text. */
export const pageAt = (pages: readonly PageArea[], y: number): number =>
  Math.max(0, pages.filter(({ top, above = 0 }) => top - above <= y).length - 1);

/** Tell each page number in the text which page it is on, telling whether any
 *  changed. */
function numberFields(root: HTMLElement, pages: readonly PageArea[], start: number): boolean {
  const zoom = calculateZoomLevel(root, true);
  const from = root.getBoundingClientRect().top;
  let changed = false;
  for (const field of root.querySelectorAll<HTMLElement>('[data-field="PAGE"]')) {
    if (field.closest("[data-header-footer]")) continue;
    const page = pageAt(pages, (field.getBoundingClientRect().top - from) / zoom);
    const number = JSON.stringify(String(start + page));
    if (field.style.getPropertyValue("--field-page") === number) continue;
    field.style.setProperty("--field-page", number);
    changed = true;
  }
  return changed;
}

/** A header or footer as it shows on each of its pages. */
const copyPart = (part: HTMLElement): HTMLElement => {
  const copy = document.createElement("div");
  copy.append(...part.cloneNode(true).childNodes);
  return copy;
};

/** Pages as text, to tell whether any changed. */
const written = (laid: Laid) =>
  JSON.stringify(laid, (_, value) => (value instanceof Element ? value.outerHTML : value));

const forgetLines = (block: Element) => {
  lineTops.delete(block as HTMLElement);
  for (const item of block.querySelectorAll("li")) lineTops.delete(item);
};

/** The pages the document in `editor` takes, kept laid out on them as it is
 *  written, resized and loaded; none while it is not shown on them. */
export function usePages(
  editor: LexicalEditor,
  { height, between, margins }: PageRoom & { margins: { top: number; bottom: number } },
  onPage: boolean
): Laid {
  const [laid, setLaid] = useState(NOT_LAID);
  const { top, bottom } = margins;
  useEffect(() => {
    if (!onPage || typeof ResizeObserver === "undefined") return;
    return editor.registerRootListener((root) => {
      if (!root) return;
      let frame = 0;
      const lay = () => {
        const setup = editor.getEditorState().read($getHeaderFooterSetup);
        const parts = partsOf(root);
        const taken = takenBy(parts, setup, { height, margins: { top, bottom } });
        const room = { height, between, taken };
        let pages = layOnPages(root, room);
        // A longer number can move the words after it.
        if (numberFields(root, pages, setup.start)) pages = layOnPages(root, room);
        const copies = Object.entries(parts).map(([key, part]) => [key, copyPart(part)]);
        const next: Laid = { pages, parts: Object.fromEntries(copies), setup };
        setLaid((was) => (written(was) === written(next) ? was : next));
      };
      // What was written is laid out before it is painted; what grew by
      // itself, as a picture that loads does, in the next frame.
      const layNext = () => {
        cancelAnimationFrame(frame);
        frame = requestAnimationFrame(lay);
      };
      const sizes = new ResizeObserver((entries) => {
        for (const { target } of entries) forgetLines(target);
        layNext();
      });
      // A wide table scrolled sideways takes its repeated header along.
      root.addEventListener("scroll", layNext, { capture: true, passive: true });
      const watch = (nodes: Iterable<Node>, on: boolean) => {
        for (const node of nodes) {
          if (node instanceof Element) {
            if (on) sizes.observe(node, { box: "border-box" });
            else sizes.unobserve(node);
          }
        }
      };
      watch(root.children, true);
      const blocks = new MutationObserver((records) => {
        for (const { addedNodes, removedNodes } of records) {
          watch(removedNodes, false);
          watch(addedNodes, true);
        }
      });
      blocks.observe(root, { childList: true });
      const unregister = editor.registerUpdateListener(({ dirtyElements, dirtyLeaves }) => {
        if (!dirtyElements.size && !dirtyLeaves.size) return;
        for (const key of dirtyElements.keys()) {
          const element = key === "root" ? null : editor.getElementByKey(key);
          if (element) lineTops.delete(element);
        }
        lay();
      });
      lay();
      return () => {
        cancelAnimationFrame(frame);
        root.removeEventListener("scroll", layNext, { capture: true });
        sizes.disconnect();
        blocks.disconnect();
        unregister();
        clearPages(root);
        for (const field of root.querySelectorAll<HTMLElement>("[data-field]")) {
          field.style.removeProperty("--field-page");
        }
      };
    });
  }, [editor, height, between, top, bottom, onPage]);
  return laid;
}
