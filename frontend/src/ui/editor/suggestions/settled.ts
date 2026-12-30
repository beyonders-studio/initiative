/**
 * A document's saved JSON as it stands: every suggestion in it left out, and
 * every mark of a comment on its words.
 *
 * What the server saves as a body's content, which search, exports, AI,
 * plug-ins and everything else outside the live editor read, so none of
 * them ever meets either. Works on the JSON alone, as they do.
 */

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
}

export const suggestionIn = (node: SerializedNode) => parseSuggestion(node.$?.suggestion);

/** Whether anything under `node` is suggested, or commented on. */
export const holdsSuggestions = (node: SerializedNode): boolean =>
  suggestionIn(node) !== null ||
  node.$?.comments !== undefined ||
  [...(node.children ?? []), ...Object.values(node.$slots ?? {})].some(holdsSuggestions);

/** `node` without its suggestion and its comments. */
function unmarked(node: SerializedNode): SerializedNode {
  const { $: state, ...rest } = node;
  if (state === undefined) return rest;
  const { suggestion: _, comments: __, ...others } = state;
  return Object.keys(others).length > 0 ? { ...rest, $: others } : rest;
}

/** Whether two runs of words read alike but for their words, as the editor
 *  merges them. */
const mergeable = (a: SerializedNode, b: SerializedNode) =>
  a.type === "text" &&
  b.type === "text" &&
  JSON.stringify({ ...a, text: "" }) === JSON.stringify({ ...b, text: "" });

function settleChildren(children: SerializedNode[]): SerializedNode[] {
  const kept: SerializedNode[] = [];
  for (const child of children) {
    const suggestion = suggestionIn(child);
    if (suggestion?.kind === "insert") continue;
    const node = unmarked(child);
    if (suggestion?.was !== undefined) node.format = suggestion.was;
    if (suggestion?.wasStyle) node.style = styleBefore(node.style ?? "", suggestion.wasStyle);
    if (node.children) node.children = settleChildren(node.children);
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
        children: settleChildren([...previous.children, ...node.children]),
      };
    } else if (previous && mergeable(previous, node)) {
      kept[kept.length - 1] = { ...previous, text: `${previous.text}${node.text}` };
    } else {
      kept.push(node);
    }
  }
  return kept;
}

/** `node` as it stands: insertions left out, deletions kept as words, formats
 *  as they were, and paragraph breaks where they were. One that holds no
 *  suggestion comes back as it is. */
export function settled<T extends SerializedNode>(node: T): T {
  if (!holdsSuggestions(node)) return node;
  const [only] = settleChildren([node]);
  return only as T;
}
