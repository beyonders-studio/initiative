/**
 * How a paragraph looks, for a suggestion to change and to put back: its text
 * style, alignment, indent and spacing, and the list it is an item of.
 *
 * A suggested change is kept on the block as `restyled`, with what each thing
 * it changed was, apart from the suggestion of the break before the block, as
 * Word keeps the two apart. Putting back a list moves blocks into lists and
 * out of them. `buildRuns` works that out for the editor's nodes and for a
 * document's saved JSON alike (`settled.ts`).
 */

import { $createCodeNode, $isCodeNode } from "@lexical/code";
import {
  $createListItemNode,
  $createListNode,
  $isListItemNode,
  $isListNode,
  type ListNode,
} from "@lexical/list";
import {
  $createHeadingNode,
  $createQuoteNode,
  $isHeadingNode,
  $isQuoteNode,
  type HeadingTagType,
} from "@lexical/rich-text";
import { $dfs } from "@lexical/utils";
import {
  $copyNode,
  $createParagraphNode,
  $getNodeByKey,
  $getState,
  $isElementNode,
  $setState,
  createState,
  type ElementFormatType,
  type ElementNode,
  type LexicalNode,
  type NodeKey,
} from "lexical";

import {
  $getSpacing,
  $setSpacing,
  allowedSpacing,
  SPACING_LIMITS,
  type Spacing,
} from "@/ui/editor/extensions/paragraph-spacing-extension";
import {
  $bullet,
  $numberFormat,
  $setBullet,
  $setNumberFormat,
  type Bullet,
  NUMBER_FORMATS,
  type NumberFormat,
  parseBullet,
} from "@/ui/editor/nodes/list-markers";
import { TEXT_BLOCKS } from "@/ui/editor/nodes/text-blocks";
import { $createSubtitleNode, $createTitleNode } from "@/ui/editor/nodes/title-node";

const LIST_TYPES = ["bullet", "number", "check"] as const;
const LOOK_TYPES = [
  "paragraph",
  "title",
  "subtitle",
  "h1",
  "h2",
  "h3",
  "h4",
  "h5",
  "h6",
  "quote",
  ...LIST_TYPES,
] as const;
/** A text style, or a kind of list. Code is never suggested, only put back. */
export type LookType = (typeof LOOK_TYPES)[number] | "code";

const ALIGNMENTS = ["left", "start", "center", "right", "end", "justify"] as const;

/** What a block sets of its look; what it leaves out is its style's. */
export interface BlockLook extends Spacing {
  type: LookType;
  align?: ElementFormatType;
  /** Lexical's steps: for a list item, how deep in the list it is. */
  indent?: number;
  /** Its list's. */
  start?: number;
  numberFormat?: NumberFormat;
  bullet?: Bullet;
  checked?: boolean;
  /** A code block's. */
  language?: string;
}

/** What a change of look changed, each as it was, null for not set. What it
 *  leaves alone is not in it, so an edit made outright later outlives it. */
export type LookChanges = { [K in keyof BlockLook]?: BlockLook[K] | null };

const SPACING_KEYS = Object.keys(SPACING_LIMITS) as (keyof Spacing)[];
/** The ones a suggestion holds, in the order its card lists them. */
export const LOOK_KEYS = [
  "type",
  "align",
  "indent",
  ...SPACING_KEYS,
  "numberFormat",
  "bullet",
  "start",
] as const;
export type LookKey = (typeof LOOK_KEYS)[number];

export const isListLook = ({ type }: Pick<BlockLook, "type">) =>
  LIST_TYPES.some((each) => each === type);

const equal = (a: unknown, b: unknown) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);

/** What `was` had that `now` has otherwise. */
export const lookChanges = (was: BlockLook, now: BlockLook): LookChanges => {
  const changed = LOOK_KEYS.filter((key) => !equal(was[key], now[key]));
  if (changed.length === 0) return {};
  // A tick goes with its checklist.
  const kept = was.type !== now.type && was.checked ? { checked: true } : {};
  return { ...Object.fromEntries(changed.map((key) => [key, was[key] ?? null])), ...kept };
};

/** `look` with what `changes` holds put back. */
export const lookBefore = (look: BlockLook, changes: LookChanges): BlockLook =>
  Object.fromEntries(
    Object.entries({ ...look, ...changes }).filter(([, value]) => value !== null)
  ) as unknown as BlockLook;

/** Whether going from one look to the other moves the block into a list, out
 *  of one, or to another place in one. */
export const movesInLists = (a: BlockLook, b: BlockLook) =>
  isListLook(a) !== isListLook(b) ||
  (isListLook(a) &&
    (["type", "indent", "numberFormat", "bullet", "start"] as const).some(
      (key) => !equal(a[key], b[key])
    ));

/** A block's suggested change of look. */
export interface Restyle {
  id: string;
  by: number;
  at: string;
  was: LookChanges;
}

const whole = (value: unknown, most: number) =>
  typeof value === "number" && Number.isInteger(value) && value >= 0 && value <= most;

/** Each as JSON may hold it: anything else is left out. */
const READ: Record<LookKey | "checked", (value: unknown) => boolean> = {
  type: (value) => LOOK_TYPES.some((type) => type === value),
  align: (value) => ALIGNMENTS.some((align) => align === value),
  indent: (value) => whole(value, 64),
  lineSpacing: (value) => allowedSpacing("lineSpacing", value),
  spaceBefore: (value) => allowedSpacing("spaceBefore", value),
  spaceAfter: (value) => allowedSpacing("spaceAfter", value),
  indentLeft: (value) => allowedSpacing("indentLeft", value),
  indentRight: (value) => allowedSpacing("indentRight", value),
  numberFormat: (value) => NUMBER_FORMATS.some((format) => format === value),
  bullet: (value) => parseBullet(value) !== undefined,
  start: (value) => whole(value, Number.MAX_SAFE_INTEGER),
  checked: (value) => value === true,
};

/** A change of look as JSON holds it, or null for anything that is not one. */
export function parseRestyle(value: unknown): Restyle | null {
  if (value === null || typeof value !== "object") return null;
  const { id, by, at, was } = value as Record<string, unknown>;
  if (
    typeof id !== "string" ||
    typeof by !== "number" ||
    typeof at !== "string" ||
    was === null ||
    typeof was !== "object"
  ) {
    return null;
  }
  const held = was as Record<string, unknown>;
  const read = (Object.keys(READ) as (keyof typeof READ)[]).filter(
    (key) => (held[key] === null && key !== "type") || READ[key](held[key])
  );
  return { id, by, at, was: Object.fromEntries(read.map((key) => [key, held[key]])) };
}

const restyledState = createState("restyled", { parse: parseRestyle, isEqual: equal });

export const $restyleOf = (node: LexicalNode): Restyle | null => $getState(node, restyledState);

export const $setRestyle = (node: LexicalNode, restyle: Restyle | null) => {
  if (!equal($restyleOf(node), restyle)) $setState(node, restyledState, restyle);
};

/** Every block of text, in the document's order. A change of look keeps
 *  their number and their order, whatever becomes of their nodes. */
export const $textBlocks = (): ElementNode[] =>
  $dfs().flatMap(({ node }) =>
    $isCodeNode(node) ||
    (TEXT_BLOCKS.some((klass) => node instanceof klass) &&
      // An item that only holds the list nested in it.
      !($isListItemNode(node) && $isListNode(node.getFirstChild())))
      ? [node as ElementNode]
      : []
  );

function $typeOf(block: ElementNode): LookType {
  if ($isListItemNode(block)) {
    const list = block.getParent();
    return $isListNode(list) ? list.getListType() : "bullet";
  }
  if ($isHeadingNode(block)) return block.getTag();
  if ($isQuoteNode(block)) return "quote";
  const type = block.getType();
  return type === "title" || type === "subtitle" || type === "code" ? type : "paragraph";
}

/** A look without what says nothing: the first of a list that starts at 1. */
const looking = (look: { [K in keyof BlockLook]: BlockLook[K] | null | "" }): BlockLook =>
  Object.fromEntries(
    Object.entries(look).filter(
      ([key, value]) =>
        value !== undefined &&
        value !== null &&
        value !== "" &&
        value !== false &&
        !(key === "indent" && value === 0) &&
        !(key === "start" && value === 1)
    )
  ) as unknown as BlockLook;

export function $lookOf(block: ElementNode): BlockLook {
  const align = block.getFormatType();
  const parent = $isListItemNode(block) ? block.getParent() : null;
  const list = $isListNode(parent) ? parent : null;
  return looking({
    type: $typeOf(block),
    // Where text runs left to right, left is where it is unaligned.
    align: align === "left" && block.getDirection() !== "rtl" ? "" : align,
    indent: block.getIndent(),
    ...$getSpacing(block),
    ...(list && {
      start: list.getStart(),
      numberFormat: $numberFormat(list),
      bullet: $bullet(list),
      checked: $isListItemNode(block) ? block.getChecked() : undefined,
    }),
    language: $isCodeNode(block) ? (block.getLanguage() ?? undefined) : undefined,
  });
}

/** A block among the siblings a change moves in and out of lists. */
export interface Row<T> {
  node: T;
  /** The look it is to have. */
  look: BlockLook;
  /** The list it is in, and the outermost one that is in. */
  list: T | null;
  top: T | null;
  /** It is going into a list, out of one, or elsewhere in one. */
  moves: boolean;
}

/** What makes the nodes {@link buildRuns} asks for. */
export interface Making<T> {
  /** A row's block, looking as its row says. */
  block: (row: Row<T>) => T;
  /** A list of `items`, otherwise as `row`'s list was. */
  list: (row: Row<T>, items: T[]) => T;
  /** An item holding a nested list. */
  nest: (list: T) => T;
}

/** The rows as blocks and lists again: neighbouring items of a kind make one
 *  list, nested as deep as each is, except two lists nothing moved between. */
export function buildRuns<T>(rows: readonly Row<T>[], make: Making<T>, depth = 0): T[] {
  const built: T[] = [];
  let run: Row<T>[] = [];
  const deep = (row: Row<T>) => (row.look.indent ?? 0) > depth;
  const end = () => {
    const [first] = run;
    if (first === undefined) return;
    const items: T[] = [];
    for (let from = 0; from < run.length; ) {
      let to = from;
      while (to < run.length && deep(run[to])) to++;
      if (to > from) items.push(...buildRuns(run.slice(from, to), make, depth + 1).map(make.nest));
      else items.push(make.block(run[to++]));
      from = to;
    }
    built.push(make.list(run.find((row) => !deep(row)) ?? first, items));
    run = [];
  };
  for (const row of rows) {
    if (!isListLook(row.look)) {
      end();
      built.push(make.block(row));
      continue;
    }
    const last = run[run.length - 1];
    const level = run.filter((each) => !deep(each)).pop();
    const joins =
      last !== undefined &&
      (last.top === row.top || last.moves || row.moves) &&
      (deep(row) ||
        level === undefined ||
        (["type", "numberFormat", "bullet"] as const).every((key) =>
          equal(level.look[key], row.look[key])
        ));
    if (!joins) end();
    run.push(row);
  }
  end();
  return built;
}

function $createBlock({ type, language }: BlockLook): ElementNode {
  switch (type) {
    case "bullet":
    case "number":
    case "check":
      return $createListItemNode();
    case "paragraph":
      return $createParagraphNode();
    case "title":
      return $createTitleNode();
    case "subtitle":
      return $createSubtitleNode();
    case "quote":
      return $createQuoteNode();
    case "code":
      return $createCodeNode(language);
    default:
      return $createHeadingNode(type satisfies HeadingTagType);
  }
}

/** `block` looking as `look`: itself, or where that takes another kind of
 *  node, one of those with its words. `$carry` takes its marks along. */
function $dress(block: ElementNode, look: BlockLook, $carry: Carry): ElementNode {
  const now = $typeOf(block);
  const item = isListLook(look);
  const same = item ? $isListItemNode(block) : now === look.type;
  const dressed = same ? block : $createBlock(look);
  if (!same) {
    dressed.setTextFormat(block.getTextFormat()).setTextStyle(block.getTextStyle());
    dressed.setDirection(block.getDirection());
    $carry(block, dressed);
    dressed.append(...block.getChildren());
  }
  dressed.setFormat(look.align ?? "");
  $setSpacing(dressed, Object.fromEntries(SPACING_KEYS.map((key) => [key, look[key]])));
  // An item is as deep as its lists are.
  if (!item) dressed.setIndent(look.indent ?? 0);
  else if ($isListItemNode(dressed) && look.type === "check" && look.checked) {
    dressed.setChecked(true);
  }
  return dressed;
}

type Carry = (from: ElementNode, to: ElementNode) => void;

/** Puts back what each block in `changes`, by its key, had. */
export function $putBackLooks(changes: ReadonlyMap<NodeKey, LookChanges>, $carry: Carry): void {
  const moving = new Map<NodeKey, BlockLook>();
  for (const [key, change] of changes) {
    const block = $getNodeByKey(key);
    if (!$isElementNode(block)) continue;
    const now = $lookOf(block);
    const before = lookBefore(now, change);
    if (movesInLists(now, before)) moving.set(key, before);
    else {
      const dressed = $dress(block, before, $carry);
      if (!dressed.is(block)) block.replace(dressed, true);
    }
  }
  const done = new Set<NodeKey>();
  for (const key of moving.keys()) {
    if (done.has(key)) continue;
    let first: LexicalNode = $getNodeByKey(key) as ElementNode;
    for (
      let parent = first.getParent();
      $isListNode(parent) || $isListItemNode(parent);
      parent = parent.getParent()
    ) {
      first = parent;
    }
    const inRun = (node: LexicalNode | null): node is ElementNode =>
      $isListNode(node) || (node !== null && moving.has(node.getKey()));
    while (inRun(first.getPreviousSibling())) first = first.getPreviousSibling() as ElementNode;
    const gone: ElementNode[] = [];
    for (let node: LexicalNode | null = first; inRun(node); node = node.getNextSibling()) {
      gone.push(node);
    }
    const row = (node: ElementNode, list: ListNode | null, top: ListNode | null) => {
      done.add(node.getKey());
      const look = moving.get(node.getKey());
      return { node, list, top, look: look ?? $lookOf(node), moves: look !== undefined };
    };
    const rowsOf = (list: ListNode, top: ListNode): Row<ElementNode>[] =>
      list.getChildren().flatMap((child) => {
        if (!$isElementNode(child)) return [];
        const nested = child.getFirstChild();
        return $isListNode(nested) ? rowsOf(nested, top) : [row(child, list, top)];
      });
    const rows = gone.flatMap((node) =>
      $isListNode(node) ? rowsOf(node, node) : [row(node, null, null)]
    );
    const place = $createParagraphNode();
    first.insertBefore(place);
    for (const node of buildRuns(rows, {
      block: ({ node: block, look }) => $dress(block, look, $carry),
      list: ({ list: from, look }, items) => {
        const type = look.type as (typeof LIST_TYPES)[number];
        const list = $isListNode(from) ? $copyNode(from) : $createListNode(type);
        list.setListType(type).setStart(look.start ?? 1);
        if (look.numberFormat || $numberFormat(list)) $setNumberFormat(list, look.numberFormat);
        if (look.bullet || $bullet(list)) $setBullet(list, look.bullet);
        return list.append(...items);
      },
      nest: (list) => $createListItemNode().append(list),
    })) {
      place.insertBefore(node);
      const at = gone.findIndex((each) => each.is(node));
      if (at >= 0) gone.splice(at, 1);
    }
    for (const node of gone) node.remove();
    place.remove();
  }
}
