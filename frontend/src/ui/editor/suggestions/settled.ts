/**
 * A document's saved JSON as it stands: every suggestion in it left out, and
 * every mark of a comment on its words.
 *
 * What the server saves as a body's content, which search, exports, AI,
 * plug-ins and everything else outside the live editor read, so none of
 * them ever meets either. Works on the JSON alone, as they do.
 */

import { SPACING_LIMITS } from "@/ui/editor/extensions/paragraph-spacing-extension";

import {
  type BlockLook,
  buildRuns,
  isListLook,
  type LookType,
  lookBefore,
  movesInLists,
  parseRestyle,
  type Row,
} from "./block-look";
import { parseSuggestion, styleBefore } from "./suggestion";

export interface SerializedNode {
  type: string;
  children?: SerializedNode[];
  /** What it holds beside its children: a footnote's words. */
  $slots?: Record<string, SerializedNode>;
  text?: string;
  format?: number | string;
  style?: string;
  $?: Record<string, unknown>;
  /** A block's: a heading's level, its indent, and a list's and its items'. */
  tag?: string;
  indent?: number;
  listType?: string;
  start?: number;
  value?: number;
  checked?: boolean;
}

export const suggestionIn = (node: SerializedNode) => parseSuggestion(node.$?.suggestion);

const restyleIn = (node: SerializedNode) => parseRestyle(node.$?.restyled);

/** Whether anything under `node` is suggested, or commented on. */
export const holdsSuggestions = (node: SerializedNode): boolean =>
  suggestionIn(node) !== null ||
  node.$?.restyled !== undefined ||
  node.$?.comments !== undefined ||
  [...(node.children ?? []), ...Object.values(node.$slots ?? {})].some(holdsSuggestions);

/** `node` with `state` in place of its own. */
function withState(node: SerializedNode, state: Record<string, unknown>): SerializedNode {
  const { $: _, ...rest } = node;
  const held = Object.entries(state).filter(([, value]) => value !== undefined);
  return held.length > 0 ? { ...rest, $: Object.fromEntries(held) } : rest;
}

/** `node` without the marks named. */
const without = (node: SerializedNode, ...marks: string[]): SerializedNode =>
  node.$ === undefined
    ? node
    : withState(node, {
        ...node.$,
        ...Object.fromEntries(marks.map((mark) => [mark, undefined])),
      });

/** Whether two runs of words read alike but for their words, as the editor
 *  merges them. */
const mergeable = (a: SerializedNode, b: SerializedNode) =>
  a.type === "text" &&
  b.type === "text" &&
  JSON.stringify({ ...a, text: "" }) === JSON.stringify({ ...b, text: "" });

/** How a block looks, as `$lookOf` reads the editor's. */
function lookIn(node: SerializedNode, list: SerializedNode | null, depth: number): BlockLook {
  const type = list
    ? list.listType
    : node.type === "heading"
      ? node.tag
      : node.type === "listitem"
        ? "bullet"
        : node.type;
  return {
    ...(node.$ as Partial<BlockLook> | undefined),
    type: type as LookType,
    align: node.format as BlockLook["align"],
    indent: list ? depth : node.indent,
    ...(list && { ...(list.$ as Partial<BlockLook>), start: list.start, checked: node.checked }),
  };
}

const HEADING = /^h[1-6]$/;

/** `node` looking as `look`. */
function dressed(node: SerializedNode, look: BlockLook): SerializedNode {
  const { tag: _, value, checked: __, ...rest } = without(node, "restyled");
  const spacing = Object.keys(SPACING_LIMITS) as (keyof typeof SPACING_LIMITS)[];
  const heading = HEADING.test(look.type);
  return withState(
    {
      ...rest,
      type: isListLook(look) ? "listitem" : heading ? "heading" : look.type,
      format: look.align ?? "",
      indent: look.indent ?? 0,
      ...(heading && { tag: look.type }),
      ...(isListLook(look) && { value }),
      ...(look.type === "check" && look.checked !== undefined && { checked: look.checked }),
    },
    { ...rest.$, ...Object.fromEntries(spacing.map((key) => [key, look[key]])) }
  );
}

/** A list with its items' numbers in order, as the editor keeps them. */
function listOf(row: Row<SerializedNode>, items: SerializedNode[]): SerializedNode {
  const { type, start = 1, numberFormat, bullet } = row.look;
  const from = row.list ?? { type: "list", direction: null, format: "", indent: 0, version: 1 };
  let value = start;
  return withState(
    {
      ...from,
      listType: type,
      start,
      tag: type === "number" ? "ol" : "ul",
      children: items.map((item) => ({
        ...item,
        value: item.children?.[0]?.type === "list" ? value : value++,
      })),
    } as SerializedNode,
    { ...row.list?.$, numberFormat, bullet }
  );
}

const nestOf = (list: SerializedNode) =>
  ({
    type: "listitem",
    children: [list],
    direction: null,
    format: "",
    indent: 0,
    version: 1,
  }) as SerializedNode;

/** The blocks in `node`: itself, or the items of the list it is. */
function rowsIn(
  node: SerializedNode,
  list: SerializedNode | null = null,
  top: SerializedNode | null = null,
  depth = 0
): Row<SerializedNode>[] {
  if (node.type === "list") {
    return (node.children ?? []).flatMap((child) => {
      const nested = child.children?.[0];
      return nested?.type === "list"
        ? rowsIn(nested, null, top ?? node, depth + 1)
        : rowsIn(child, node, top ?? node, depth);
    });
  }
  const now = lookIn(node, list, depth);
  const restyle = restyleIn(node);
  const look = restyle ? lookBefore(now, restyle.was) : now;
  return [{ node, look, list, top, moves: movesInLists(now, look) }];
}

const moves = (node: SerializedNode) => rowsIn(node).some((row) => row.moves);

/** Which of a parent's children stand as something else only together, by
 *  index: a block suggested as broken off with the one before it, and blocks
 *  and lists beside each other that a suggestion moved something between. */
export function unitsIn(children: SerializedNode[]): number[][] {
  const units: number[][] = [];
  children.forEach((node, index) => {
    if (index > 0 && suggestionIn(node)?.kind === "split") units[units.length - 1].push(index);
    else units.push([index]);
  });
  const joined: number[][] = [];
  let run: number[][] = [];
  const end = () => {
    joined.push(...(run.flat().some((index) => moves(children[index])) ? [run.flat()] : run));
    run = [];
  };
  for (const unit of units) {
    if (unit.some((index) => children[index].type === "list" || moves(children[index]))) {
      run.push(unit);
      continue;
    }
    end();
    joined.push(unit);
  }
  end();
  return joined;
}

/** `blocks` looking as they did, those in lists put back in theirs. */
function looksPutBack(blocks: SerializedNode[]): SerializedNode[] {
  const plain = (node: SerializedNode, list: SerializedNode | null = null): SerializedNode => {
    if (node.type === "list" || (list && node.children?.[0]?.type === "list")) {
      const of = node.type === "list" ? node : null;
      return { ...node, children: node.children?.map((child) => plain(child, of)) };
    }
    const restyle = restyleIn(node);
    if (restyle === null) return without(node, "restyled");
    return dressed(node, lookBefore(lookIn(node, list, node.indent ?? 0), restyle.was));
  };
  return unitsIn(blocks).flatMap((unit) => {
    const nodes = unit.map((index) => blocks[index]);
    if (!nodes.some(moves)) return nodes.map((node) => plain(node));
    return buildRuns(
      nodes.flatMap((node) => rowsIn(node)),
      {
        block: ({ node, look }) => dressed(node, look),
        list: listOf,
        nest: nestOf,
      }
    );
  });
}

function settleChildren(children: SerializedNode[], inList = false): SerializedNode[] {
  const kept: SerializedNode[] = [];
  for (const child of children) {
    const suggestion = suggestionIn(child);
    if (suggestion?.kind === "insert") continue;
    const node = { ...without(child, "suggestion", "comments") };
    if (suggestion?.was !== undefined) node.format = suggestion.was;
    if (suggestion?.wasStyle) node.style = styleBefore(node.style ?? "", suggestion.wasStyle);
    if (node.children) {
      node.children = settleChildren(
        node.children,
        node.type === "list" || node.type === "listitem"
      );
    }
    if (node.$slots) {
      node.$slots = Object.fromEntries(
        Object.entries(node.$slots).map(([name, held]) => [name, settled(held)])
      );
    }
    const previous = kept[kept.length - 1];
    if (suggestion?.kind === "split" && previous?.children && node.children) {
      // A paragraph that was never broken off.
      kept[kept.length - 1] = {
        ...previous,
        children: settleChildren([...previous.children, ...node.children], inList),
      };
    } else if (previous && mergeable(previous, node)) {
      kept[kept.length - 1] = { ...previous, text: `${previous.text}${node.text}` };
    } else {
      kept.push(node);
    }
  }
  // A list's items go back together, from the blocks beside the list.
  return inList || !kept.some(holdsSuggestions) ? kept : looksPutBack(kept);
}

/** `node` as it stands: insertions left out, deletions kept as words, formats
 *  and paragraphs' looks as they were, and paragraph breaks where they were.
 *  One that holds no suggestion comes back as it is. */
export function settled<T extends SerializedNode>(node: T): T {
  if (!holdsSuggestions(node)) return node;
  const [only] = settleChildren([node]);
  return only as T;
}
