import {
  HorizontalRuleExtension,
  HorizontalRuleNode,
  NodeSelectionDataSelectedExtension,
} from "@lexical/extension";
import { $insertNodeToNearestRoot, addClassNamesToElement } from "@lexical/utils";
import {
  $create,
  $createParagraphNode,
  $findMatchingParent,
  $getNearestRootOrShadowRoot,
  $getRoot,
  $getSelection,
  $getState,
  $isElementNode,
  $isParagraphNode,
  $isRangeSelection,
  $isRootNode,
  $isRootOrShadowRoot,
  $setState,
  $splitNode,
  configExtension,
  createState,
  type DOMConversion,
  type DOMExportOutput,
  defineExtension,
  type EditorConfig,
  type LexicalNode,
} from "lexical";

import { $headerFooterOf } from "@/ui/editor/extensions/header-footer-extension";
import { $isLayoutItemNode, type LayoutItemNode } from "@/ui/editor/nodes/layout-item-node";
import { TWIPS_PER_INCH } from "@/ui/lib/length";

/**
 * The page a document is laid out on: its paper, its margins and whether it
 * hyphenates, under Word's own names (`pgSz`, `pgMar`, `autoHyphenation`) and
 * in its unit, the twip, of which 1440 make an inch. Each is node state on
 * the root, so it saves in the document's JSON, is shared live, and an export
 * or an import reads it as it is. A document that sets none has no page: its
 * text runs the width it is given.
 */
export interface PageSize {
  /** As turned: a landscape page is wider than it is tall. */
  w: number;
  h: number;
  orient?: "landscape";
}

export interface PageMargins {
  top: number;
  right: number;
  bottom: number;
  left: number;
}

/** A line down or across a page that pictures and shapes snap to, under
 *  PresentationML's names for one (`guideLst`, `orient`, `pos`): how far it is
 *  from the page's left or top edge, on the page numbered `page` from 0. */
export interface PageGuide {
  orient: "horz" | "vert";
  pos: number;
  page: number;
}

export interface PageSetup {
  size?: PageSize;
  margins?: PageMargins;
  hyphenate: boolean;
  guides: PageGuide[];
}

/** The largest page Word lays out, and the smallest it is worth to. */
export const PAGE_LIMITS = [TWIPS_PER_INCH, 22 * TWIPS_PER_INCH] as const;

/** An inch on every side: Word's Normal, and what a page has until it is
 *  given others. */
export const NORMAL_MARGINS: PageMargins = { top: 1440, right: 1440, bottom: 1440, left: 1440 };

/** Word's margins, in its order. */
export const MARGIN_PRESETS = {
  normal: NORMAL_MARGINS,
  narrow: { top: 720, right: 720, bottom: 720, left: 720 },
  moderate: { top: 1440, right: 1080, bottom: 1440, left: 1080 },
  wide: { top: 1440, right: 2880, bottom: 1440, left: 2880 },
} as const satisfies Record<string, PageMargins>;

/** The papers offered, upright. */
export const PAPERS = {
  letter: { w: 12240, h: 15840 },
  legal: { w: 12240, h: 20160 },
  tabloid: { w: 15840, h: 24480 },
  a4: { w: 11906, h: 16838 },
  a3: { w: 16838, h: 23811 },
  a5: { w: 8391, h: 11906 },
} as const satisfies Record<string, PageSize>;

export type PaperName = keyof typeof PAPERS;

const SIDES = ["top", "right", "bottom", "left"] as const;

const whole = (value: unknown, [low, high]: readonly [number, number]): value is number =>
  Number.isInteger(value) && (value as number) >= low && (value as number) <= high;

const sameJson = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

const sizeState = createState("pgSz", {
  parse: (value): PageSize | undefined => {
    const { w, h, orient } = (value ?? {}) as Partial<PageSize>;
    if (!whole(w, PAGE_LIMITS) || !whole(h, PAGE_LIMITS)) return undefined;
    return orient === "landscape" ? { w, h, orient } : { w, h };
  },
  isEqual: sameJson,
});

const marginsState = createState("pgMar", {
  parse: (value): PageMargins | undefined => {
    const { top, right, bottom, left } = (value ?? {}) as Partial<PageMargins>;
    const each = [top, right, bottom, left];
    if (!each.every((side) => whole(side, [0, PAGE_LIMITS[1]]))) return undefined;
    return { top, right, bottom, left } as PageMargins;
  },
  isEqual: sameJson,
});

const hyphenationState = createState("autoHyphenation", {
  parse: (value): true | undefined => (value === true ? true : undefined),
});

/** Far more than anyone lays a document out by. */
const MOST_GUIDES = 100;

const guidesState = createState("guideLst", {
  parse: (value): PageGuide[] =>
    (Array.isArray(value) ? value : [])
      .flatMap((each) => {
        const { orient, pos, page } = (each ?? {}) as Partial<PageGuide>;
        return (orient === "horz" || orient === "vert") &&
          whole(pos, [0, PAGE_LIMITS[1]]) &&
          whole(page, [0, 9999])
          ? { orient, pos, page }
          : [];
      })
      .slice(0, MOST_GUIDES),
  isEqual: sameJson,
});

export const $setGuides = (guides: PageGuide[]) =>
  $setState($getRoot(), guidesState, guides.slice(0, MOST_GUIDES));

export function $getPageSetup(): PageSetup {
  const root = $getRoot();
  return {
    size: $getState(root, sizeState),
    margins: $getState(root, marginsState),
    hyphenate: $getState(root, hyphenationState) === true,
    guides: $getState(root, guidesState),
  };
}

/** Whether margins leave a page somewhere to write: half an inch each way. */
export const leavesRoom = (size: PageSize, margins: PageMargins): boolean =>
  size.w - margins.left - margins.right >= TWIPS_PER_INCH / 2 &&
  size.h - margins.top - margins.bottom >= TWIPS_PER_INCH / 2;

/** Change the page. It is written whole, as Word writes it: a document with
 *  none takes `paper`, the reader's usual one, upright, with margins of an
 *  inch. Margins too wide for a smaller paper go back to Word's Narrow. */
export function $setPage(change: Partial<Pick<PageSetup, "size" | "margins">>, paper: PageSize) {
  const root = $getRoot();
  const now = $getPageSetup();
  const size = change.size ?? now.size ?? paper;
  const margins = change.margins ?? now.margins ?? NORMAL_MARGINS;
  $setState(root, sizeState, size);
  $setState(root, marginsState, leavesRoom(size, margins) ? margins : MARGIN_PRESETS.narrow);
}

export const $setHyphenation = (hyphenate: boolean) =>
  $setState($getRoot(), hyphenationState, hyphenate || undefined);

/** A size turned upright or on its side. */
export const turned = ({ w, h }: PageSize, landscape: boolean): PageSize => {
  const [short, long] = [Math.min(w, h), Math.max(w, h)];
  return landscape ? { w: long, h: short, orient: "landscape" } : { w: short, h: long };
};

/** Which of the papers offered a size is, either way up. Word and a printer
 *  round a twip or two differently. */
export const paperOf = (size: PageSize): PaperName | undefined => {
  const upright = turned(size, false);
  return (Object.keys(PAPERS) as PaperName[]).find(
    (name) =>
      Math.abs(PAPERS[name].w - upright.w) <= 20 && Math.abs(PAPERS[name].h - upright.h) <= 20
  );
};

export const marginsNamed = (margins: PageMargins): keyof typeof MARGIN_PRESETS | undefined =>
  (Object.keys(MARGIN_PRESETS) as (keyof typeof MARGIN_PRESETS)[]).find((name) =>
    SIDES.every((side) => MARGIN_PRESETS[name][side] === margins[side])
  );

/**
 * Where the page ends and the next begins: a block of its own at the top
 * level, drawn as a dashed line across the page. A divider to what reads
 * dividers, such as Markdown, which has no page to break.
 */
export class PageBreakNode extends HorizontalRuleNode {
  $config() {
    return this.config("pagebreak", { extends: HorizontalRuleNode });
  }

  createDOM(config: EditorConfig): HTMLElement {
    const element = document.createElement("hr");
    addClassNamesToElement(element, config.theme.pageBreak);
    return element;
  }

  exportDOM(): DOMExportOutput {
    const element = document.createElement("hr");
    element.style.breakAfter = "page";
    return { element };
  }
}

/** Whether an element says the page breaks at it, as this editor and Word
 *  write one when they copy it. */
const breaksPage = ({ style }: HTMLElement): boolean =>
  style.breakAfter === "page" || style.pageBreakBefore === "always";

const importBreak = (element: HTMLElement): DOMConversion | null =>
  breaksPage(element)
    ? { priority: 2, conversion: () => ({ node: $create(PageBreakNode) }) }
    : null;

/** The top-level block a node is in, or is. */
const $outermost = (node: LexicalNode) =>
  $findMatchingParent(node, (each) => $isRootNode(each.getParent()));

/** What the caret's blocks are children of: the document, a cell, a column.
 *  The caret is in the document itself until it is put in a block. */
const $surrounding = (node: LexicalNode) =>
  $isRootOrShadowRoot(node) ? node : $getNearestRootOrShadowRoot(node);

/** Start a new page where the caret is. Only the page breaks: from inside a
 *  table, a column or a callout, the new page starts after it. */
export function $insertPageBreak() {
  const pageBreak = $create(PageBreakNode);
  const selection = $getSelection();
  const at = $isRangeSelection(selection) ? selection.focus.getNode() : null;
  // A header or footer is on every page rather than between two.
  if (at && $headerFooterOf(at)) return;
  if (!at || $isRootNode($surrounding(at))) {
    $insertNodeToNearestRoot(pageBreak);
    return;
  }
  $outermost(at)?.insertAfter(pageBreak);
  if (!pageBreak.getNextSibling()) pageBreak.insertAfter($createParagraphNode());
  pageBreak.selectNext();
}

/** The column the caret is in, where there is one after it. */
function $columnBeforeAnother(): [LayoutItemNode, LayoutItemNode] | null {
  const selection = $getSelection();
  const column = $isRangeSelection(selection) ? $surrounding(selection.focus.getNode()) : null;
  const next = column?.getNextSibling();
  return $isLayoutItemNode(column) && $isLayoutItemNode(next) ? [column, next] : null;
}

export const $canBreakColumn = (): boolean => $columnBeforeAnother() !== null;

/** Start the next column at the caret: what follows it in its column goes to
 *  the start of the next one. */
export function $insertColumnBreak() {
  const columns = $columnBeforeAnother();
  if (!columns) return;
  const [, next] = columns;
  const split = $createParagraphNode();
  $insertNodeToNearestRoot(split);
  const moved = split.getNextSiblings();
  split.remove();
  const [first] = next.getChildren();
  const blank = next.getChildrenSize() === 1 && $isParagraphNode(first) && first.isEmpty();
  next.splice(0, blank ? 1 : 0, moved);
  next.selectStart();
}

/** The page's setup, its breaks, and what copying and pasting a break
 *  reads as. */
export const PageSetupExtension = defineExtension({
  name: "@initiative/page-setup",
  nodes: [PageBreakNode],
  dependencies: [
    HorizontalRuleExtension,
    configExtension(NodeSelectionDataSelectedExtension, { nodes: [PageBreakNode] }),
  ],
  html: { import: { hr: importBreak, br: importBreak } },
  register: (editor) =>
    // Pasted or dropped inside another block, a break splits a paragraph and
    // goes after anything else.
    editor.registerNodeTransform(PageBreakNode, (pageBreak) => {
      const parent = pageBreak.getParent();
      const block = $outermost(pageBreak);
      if (!parent || !block || block.is(pageBreak)) return;
      if (!parent.is(block) || parent.isShadowRoot()) {
        block.insertAfter(pageBreak);
        return;
      }
      const [before, after] = $splitNode(parent, pageBreak.getIndexWithinParent());
      after.insertBefore(pageBreak);
      for (const part of [before, after]) if ($isElementNode(part) && part.isEmpty()) part.remove();
    }),
});
