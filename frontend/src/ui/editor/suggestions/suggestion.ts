/**
 * Suggestions: changes an editor proposes in the text, kept in it, marked as
 * theirs, until an editor accepts or rejects them.
 *
 * A suggestion is state on what it marks rather than a node of its own, so
 * the text it marks stays the text it is: a run of words carries `suggestion`
 * (an insertion, a deletion or a change of format), and a block carries it for
 * the break before it (a new paragraph, or one taken away). Yjs carries node
 * state as it carries text, so a suggestion travels and is saved as any edit
 * is.
 *
 * The `$` functions here make, settle and list them. They run inside an
 * editor update, as Lexical's own do.
 */

import { getCSSFromStyleObject, getStyleObjectFromCSS } from "@lexical/selection";
import { $dfs, $findMatchingParent } from "@lexical/utils";
import {
  $createLineBreakNode,
  $createTextNode,
  $getEditor,
  $getNodeByKey,
  $getSelection,
  $getState,
  $isElementNode,
  $isLineBreakNode,
  $isRangeSelection,
  $isRootOrShadowRoot,
  $isTextNode,
  $setState,
  createState,
  type ElementNode,
  type LexicalNode,
  type NodeKey,
  type PointType,
  type RangeSelection,
  TEXT_TYPE_TO_FORMAT,
  type TextFormatType,
  type TextNode,
} from "lexical";

import { $insertParagraphWithSpacing } from "@/ui/editor/extensions/paragraph-spacing-extension";

/** What a suggestion does to what it marks. */
export type SuggestionKind =
  /** Words to add. */
  | "insert"
  /** Words to take away. */
  | "delete"
  /** Words to format otherwise: `was` and `wasStyle` are how they were. */
  | "format"
  /** A new paragraph: the break before this block. */
  | "split"
  /** No paragraph here: the break before this block, taken away. */
  | "join";

export interface Suggestion {
  /** Every mark of one suggestion shares it: a replacement's deletion and
   *  insertion, or the words and the break of a paragraph taken away. */
  id: string;
  kind: SuggestionKind;
  /** Who suggested it, by user id. */
  by: number;
  /** When, as an ISO time. */
  at: string;
  /** For a change of format, the format the words had. */
  was?: number;
  /** For a change of font, size, color or highlight, what each one changed
   *  was, empty for none. What it leaves alone is not in it, so a color set
   *  outright later outlives rejecting a font. */
  wasStyle?: Styles;
}

const KINDS: ReadonlySet<string> = new Set<SuggestionKind>([
  "insert",
  "delete",
  "format",
  "split",
  "join",
]);

/** A suggestion as JSON holds it, or null for anything that is not one. */
export function parseSuggestion(value: unknown): Suggestion | null {
  if (value === null || typeof value !== "object") return null;
  const { id, kind, by, at, was, wasStyle } = value as Record<string, unknown>;
  if (
    typeof id !== "string" ||
    typeof kind !== "string" ||
    !KINDS.has(kind) ||
    typeof by !== "number" ||
    typeof at !== "string"
  ) {
    return null;
  }
  const suggestion: Suggestion = { id, kind: kind as SuggestionKind, by, at };
  if (typeof was === "number") suggestion.was = was;
  if (wasStyle !== null && typeof wasStyle === "object") {
    const held = wasStyle as Record<string, unknown>;
    suggestion.wasStyle = Object.fromEntries(
      SUGGESTED_STYLES.flatMap((style) =>
        typeof held[style] === "string" ? [[style, held[style]]] : []
      )
    );
  }
  return suggestion;
}

const same = (a: Suggestion | null, b: Suggestion | null) =>
  a === b ||
  (a !== null &&
    b !== null &&
    a.id === b.id &&
    a.kind === b.kind &&
    a.by === b.by &&
    a.at === b.at &&
    a.was === b.was &&
    SUGGESTED_STYLES.every((style) => a.wasStyle?.[style] === b.wasStyle?.[style]));

/** The state a suggestion is kept in, on what it marks. Two runs of words
 *  merge only where it is the same, so a suggestion's words stay apart from
 *  the words around them. */
export const suggestionState = createState("suggestion", {
  parse: parseSuggestion,
  isEqual: same,
});

export const $suggestionOf = (node: LexicalNode): Suggestion | null =>
  $getState(node, suggestionState);

const $mark = (node: LexicalNode, suggestion: Suggestion | null) => {
  if (!same($suggestionOf(node), suggestion)) $setState(node, suggestionState, suggestion);
};

/** Takes the suggestion off a node, leaving it as it reads. */
export const $clearSuggestion = (node: LexicalNode) => $mark(node, null);

/** The formats a suggestion may change. */
export const SUGGESTED_FORMATS = [
  "bold",
  "italic",
  "underline",
  "strikethrough",
  "code",
  "subscript",
  "superscript",
] as const satisfies readonly TextFormatType[];
export type SuggestedFormat = (typeof SUGGESTED_FORMATS)[number];

/** What a run's style holds, by its CSS name. */
export const SUGGESTED_STYLES = ["font-family", "font-size", "color", "background-color"] as const;
export type SuggestedStyle = (typeof SUGGESTED_STYLES)[number];

/** Some of a run's styles, empty for one it has none of. */
export type Styles = Partial<Record<SuggestedStyle, string>>;

/** The ones in `was` that a run's style, `css`, now has otherwise. */
export function styleChanges(was: Styles, css: string) {
  const styles = getStyleObjectFromCSS(css);
  return SUGGESTED_STYLES.flatMap((style) => {
    const change = { style, was: was[style], now: styles[style] ?? "" };
    return change.was === undefined || change.was === change.now
      ? []
      : [{ ...change, was: change.was }];
  });
}

/** A run's style with the ones in `was` put back. */
export const styleBefore = (css: string, was: Styles): string =>
  getCSSFromStyleObject(
    Object.fromEntries(
      Object.entries({ ...getStyleObjectFromCSS(css), ...was }).filter(([, value]) => value !== "")
    )
  );

/** A suggestion starting now. */
const fresh = (kind: SuggestionKind, by: number): Suggestion => ({
  id: crypto.randomUUID(),
  kind,
  by,
  at: new Date().toISOString(),
});

/** Another mark of the same suggestion. */
const asKind = ({ id, by, at }: Suggestion, kind: SuggestionKind): Suggestion => ({
  id,
  kind,
  by,
  at,
});

/** Plain words: what a suggestion marks. A keyword, a code token or any other
 *  text a transform owns is left as it is. */
export const $isWords = (node: LexicalNode | null | undefined): node is TextNode =>
  $isTextNode(node) && node.getType() === "text";

const $isMarkable = (node: LexicalNode | null | undefined): boolean =>
  $isWords(node) || $isLineBreakNode(node);

/** A block of text a paragraph break can come before: a paragraph, a heading,
 *  a quote or a list item, not a list, a table or the root. */
export const $isTextBlock = (node: LexicalNode | null | undefined): node is ElementNode =>
  $isElementNode(node) &&
  !node.isInline() &&
  !$isRootOrShadowRoot(node) &&
  node.getChildren().every((child) => !$isElementNode(child) || child.isInline());

const $blockOf = (node: LexicalNode): ElementNode | null =>
  $isTextBlock(node)
    ? node
    : ($findMatchingParent(node, (parent) => $isTextBlock(parent)) as ElementNode | null);

/** Whether a point is somewhere words cannot be suggested: in code, whose
 *  highlighting rewrites its words as it likes. */
const $inCode = (point: PointType) =>
  $findMatchingParent(point.getNode(), (node) => node.getType() === "code") !== null;

/** Moves `block`'s children to the end of the block before it, and takes it
 *  away: a paragraph break undone. */
function $mergeIntoPrevious(block: ElementNode) {
  const previous = block.getPreviousSibling();
  if (!$isElementNode(previous)) return;
  previous.append(...block.getChildren());
  block.remove();
}

/** The edge of the selection on one side. */
const edge = (selection: RangeSelection, start: boolean) =>
  selection.isBackward() === start ? selection.focus : selection.anchor;

function $collapseTo(selection: RangeSelection, point: PointType) {
  const { key, offset, type } = point;
  selection.anchor.set(key, offset, type);
  selection.focus.set(key, offset, type);
}

/** The node just before or after a collapsed point, inside its block. */
function $besidePoint(point: PointType, before: boolean): LexicalNode | null {
  const node = point.getNode();
  if (point.type === "text") {
    const inside = before ? point.offset > 0 : point.offset < node.getTextContentSize();
    if (inside) return node;
    return $leafBeside(node, before);
  }
  const element = node as ElementNode;
  const child = element.getChildAtIndex(before ? point.offset - 1 : point.offset);
  if (child === null) return null;
  return $isElementNode(child)
    ? before
      ? child.getLastDescendant()
      : child.getFirstDescendant()
    : child;
}

/** The leaf beside `node`, in its block. */
function $leafBeside(node: LexicalNode, before: boolean): LexicalNode | null {
  let current: LexicalNode = node;
  for (;;) {
    const sibling = before ? current.getPreviousSibling() : current.getNextSibling();
    if (sibling !== null) {
      if (!$isElementNode(sibling)) return sibling;
      const leaf = before ? sibling.getLastDescendant() : sibling.getFirstDescendant();
      return leaf ?? sibling;
    }
    const parent = current.getParent();
    if (parent === null || !$isElementNode(parent) || !parent.isInline()) return null;
    current = parent;
  }
}

/**
 * Adds `text` as suggested at the caret, or in place of the selection,
 * which becomes its deletion. Each line after the first starts a suggested
 * paragraph. Typing on from your own suggestion extends it.
 */
export function $suggestText(text: string, by: number): void {
  const selection = $getSelection();
  if (!$isRangeSelection(selection) || text === "" || $inCode(selection.anchor)) return;
  let origin = selection.isCollapsed() ? null : $suggestRemoval(selection, by, "end");
  text
    .replace(/\r\n?/g, "\n")
    .split("\n")
    .forEach((line, index) => {
      if (index > 0) origin = $breakAtCaret(selection, by, origin);
      if (line) origin = $insertAtCaret(selection, line, by, origin);
    });
}

/** Inserts `text` at the collapsed caret as part of `origin`, or of your own
 *  insertion beside the caret, or of a new suggestion. */
function $insertAtCaret(
  selection: RangeSelection,
  text: string,
  by: number,
  origin: Suggestion | null
): Suggestion {
  const point = selection.anchor;
  const ownInsertion = (node: LexicalNode | null): node is TextNode => {
    const suggestion = $isWords(node) ? $suggestionOf(node) : null;
    return (
      suggestion?.kind === "insert" &&
      suggestion.by === by &&
      (origin === null || suggestion.id === origin.id)
    );
  };
  const before = $besidePoint(point, true);
  const after = $besidePoint(point, false);
  const continued = ownInsertion(before) ? before : ownInsertion(after) ? after : null;
  const suggestion = continued
    ? ($suggestionOf(continued) as Suggestion)
    : asKind(origin ?? fresh("insert", by), "insert");

  const format = selection.format;
  const style = selection.style;
  // Into your own words, where they read as these will.
  if (continued && continued.getFormat() === format && continued.getStyle() === style) {
    const offset =
      continued.is(point.getNode()) && point.type === "text"
        ? point.offset
        : continued === before
          ? continued.getTextContentSize()
          : 0;
    continued.spliceText(offset, 0, text, true);
    return suggestion;
  }
  const run = $createTextNode(text).setFormat(format).setStyle(style);
  $mark(run, suggestion);
  const node = point.getNode();
  if (point.type === "text" && $isTextNode(node)) {
    if (point.offset === 0) node.insertBefore(run);
    else if (point.offset >= node.getTextContentSize()) node.insertAfter(run);
    else node.splitText(point.offset)[0].insertAfter(run);
  } else if ($isElementNode(node) && !$isRootOrShadowRoot(node)) {
    const child = node.getChildAtIndex(point.offset);
    if (child) child.insertBefore(run);
    else node.append(run);
  } else {
    return suggestion;
  }
  run.select(text.length, text.length);
  return suggestion;
}

/** Starts a suggested paragraph at the collapsed caret. */
function $breakAtCaret(
  selection: RangeSelection,
  by: number,
  origin: Suggestion | null
): Suggestion | null {
  const block = $blockOf(selection.anchor.getNode());
  // An empty list item takes Enter as leaving the list, which is not a break.
  if (block === null || (block.getType() === "listitem" && block.isEmpty())) return origin;
  $insertParagraphWithSpacing(selection);
  // The break is before the block the caret is in now: the new one, or, where
  // the new one went in before it, its own.
  const after = $blockOf(selection.anchor.getNode());
  const suggestion = asKind(origin ?? fresh("split", by), "split");
  if (after !== null) $mark(after, suggestion);
  return suggestion;
}

/** Enter: a suggested new paragraph, in place of the selection if there is
 *  one. */
export function $suggestBreak(by: number): void {
  const selection = $getSelection();
  if (!$isRangeSelection(selection) || $inCode(selection.anchor)) return;
  const origin = selection.isCollapsed() ? null : $suggestRemoval(selection, by, "end");
  $breakAtCaret(selection, by, origin);
}

/** Shift+Enter: a suggested line break. */
export function $suggestLineBreak(by: number): void {
  const selection = $getSelection();
  if (!$isRangeSelection(selection) || $inCode(selection.anchor)) return;
  const origin = selection.isCollapsed() ? null : $suggestRemoval(selection, by, "end");
  const lineBreak = $createLineBreakNode();
  $mark(lineBreak, asKind(origin ?? fresh("insert", by), "insert"));
  selection.insertNodes([lineBreak]);
}

/**
 * Marks the selection as suggested for deletion and collapses the caret to
 * its start or end. Your own suggested words in it go outright, and your own
 * change of their format goes with them; words in somebody else's suggestion
 * stay as they are. A paragraph break inside it is
 * suggested away with it. Returns the suggestion it made.
 */
function $suggestRemoval(
  selection: RangeSelection,
  by: number,
  caret: "start" | "end",
  origin: Suggestion = fresh("delete", by)
): Suggestion {
  const suggestion = asKind(origin, "delete");
  const startBlock = $blockOf(edge(selection, true).getNode());
  const endBlock = $blockOf(edge(selection, false).getNode());
  const nodes = selection.extract();
  const blocks: ElementNode[] = [];
  const crossed = (block: ElementNode | null) => {
    if (block && !block.is(startBlock) && !blocks.some((seen) => seen.is(block))) {
      blocks.push(block);
    }
  };
  for (const node of nodes) {
    if ($isMarkable(node)) {
      const was = $suggestionOf(node);
      if (was === null) $mark(node, suggestion);
      else if (was.kind === "insert" && was.by === by) node.remove();
      else if (was.kind === "format" && was.by === by) {
        $mark(node, { ...suggestion, was: was.was, wasStyle: was.wasStyle });
      }
      crossed($blockOf(node));
    } else if ($isTextBlock(node)) {
      crossed(node);
    }
  }
  crossed(endBlock);
  for (const block of blocks) {
    if (!block.isAttached() || !$isTextBlock(block.getPreviousSibling())) continue;
    const was = $suggestionOf(block);
    if (was === null) $mark(block, asKind(suggestion, "join"));
    else if (was.kind === "split" && was.by === by) {
      $mark(block, null);
      $mergeIntoPrevious(block);
    }
  }
  const target = edge(selection, caret === "start");
  $collapseTo(selection, target);
  return suggestion;
}

/** Your own deletion just past the caret on the side a deletion grows
 *  towards, which the next one joins. */
function $ownDeletionBeside(point: PointType, isBackward: boolean, by: number) {
  const beside = $besidePoint(point, !isBackward);
  const suggestion = beside ? $suggestionOf(beside) : null;
  return suggestion?.kind === "delete" && suggestion.by === by ? suggestion : null;
}

/** Moves the selection's focus one character, inside text or across a
 *  block's edge, where the browser cannot measure it (no DOM). */
function $extendByCharacter(selection: RangeSelection, isBackward: boolean) {
  const focus = selection.focus;
  const node = focus.getNode();
  if (focus.type === "text" && $isTextNode(node)) {
    const text = node.getTextContent();
    const offset = focus.offset;
    if (isBackward ? offset > 0 : offset < text.length) {
      const pair = isBackward
        ? offset > 1 && /[\uDC00-\uDFFF]/.test(text[offset - 1])
        : /[\uD800-\uDBFF]/.test(text[offset]);
      focus.set(node.getKey(), offset + (isBackward ? -1 : 1) * (pair ? 2 : 1), "text");
      return;
    }
  }
  const leaf = $besidePoint(focus, isBackward);
  if ($isTextNode(leaf) && !leaf.is(node)) {
    const size = leaf.getTextContentSize();
    focus.set(leaf.getKey(), isBackward ? Math.max(size - 1, 0) : Math.min(1, size), "text");
    return;
  }
  if (leaf !== null && !$isTextNode(leaf)) {
    const parent = leaf.getParentOrThrow();
    focus.set(parent.getKey(), leaf.getIndexWithinParent() + (isBackward ? 0 : 1), "element");
    return;
  }
  // The edge of the block: across the break, to the next block's near end.
  const block = $blockOf(node);
  const neighbour = block
    ? isBackward
      ? block.getPreviousSibling()
      : block.getNextSibling()
    : null;
  if (!$isTextBlock(neighbour)) return;
  const end = isBackward ? neighbour.getLastDescendant() : neighbour.getFirstDescendant();
  if ($isTextNode(end)) focus.set(end.getKey(), isBackward ? end.getTextContentSize() : 0, "text");
  else focus.set(neighbour.getKey(), isBackward ? neighbour.getChildrenSize() : 0, "element");
}

/**
 * Backspace, Delete and their word and line forms: the selection, or the
 * character, word or line before or after the caret, suggested for deletion.
 * Deleting on from your own deletion grows it.
 */
export function $suggestDeletion(
  by: number,
  isBackward: boolean,
  granularity: "character" | "word" | "lineboundary"
): void {
  const selection = $getSelection();
  if (!$isRangeSelection(selection) || $inCode(selection.anchor)) return;
  if (!selection.isCollapsed()) {
    $suggestRemoval(selection, by, "start");
    return;
  }
  const own = $ownDeletionBeside(selection.anchor, isBackward, by);
  const measurable =
    $getEditor().getRootElement() !== null &&
    typeof Selection !== "undefined" &&
    typeof Selection.prototype.modify === "function";
  if (measurable) selection.modify("extend", isBackward, granularity);
  else if (granularity === "character") $extendByCharacter(selection, isBackward);
  if (selection.isCollapsed()) return;
  $suggestRemoval(selection, by, isBackward ? "start" : "end", own ?? undefined);
}

/**
 * What a keyboard composed (a word on Android, a character from an input
 * method), which the editor wrote as it was composed: marked as suggested once
 * it is done. It ends at the caret.
 */
export function $suggestComposed(text: string, by: number): void {
  const selection = $getSelection();
  if (!$isRangeSelection(selection) || !selection.isCollapsed()) return;
  const node = selection.anchor.getNode();
  const end = selection.anchor.offset;
  const start = end - text.length;
  if (!$isWords(node) || start < 0 || node.getTextContent().slice(start, end) !== text) return;
  const own = (candidate: LexicalNode | null) => {
    const suggestion = candidate ? $suggestionOf(candidate) : null;
    return suggestion?.kind === "insert" && suggestion.by === by ? suggestion : null;
  };
  if (own(node)) return;
  const parts = node.splitText(start, end);
  const composed = start === 0 ? parts[0] : parts[1];
  $mark(
    composed,
    own(composed.getPreviousSibling()) ?? own(composed.getNextSibling()) ?? fresh("insert", by)
  );
  composed.select(text.length, text.length);
}

/** Cut, and a drag away: the selection suggested for deletion. */
export function $suggestRemovingSelection(by: number): void {
  const selection = $getSelection();
  if ($isRangeSelection(selection) && !selection.isCollapsed() && !$inCode(selection.anchor)) {
    $suggestRemoval(selection, by, "start");
  }
}

/** Puts back the format and the style words had before `suggestion`. */
function $putBack(node: LexicalNode, { was, wasStyle }: Pick<Suggestion, "was" | "wasStyle">) {
  if (!$isTextNode(node)) return;
  if (was !== undefined) node.setFormat(was);
  if (wasStyle) node.setStyle(styleBefore(node.getStyle(), wasStyle));
}

/**
 * Makes a suggestion of what `edit` changes in how the selected words look:
 * their formats, font, size, color and highlight. Your own suggested words
 * take it outright. Returns false for a collapsed caret, where it changes
 * what is typed next, as it always does.
 */
export function $suggestFormatting(by: number, edit: (words: TextNode[]) => void): boolean {
  const selection = $getSelection();
  if (selection === null || selection.isCollapsed()) return false;
  // Cells picked in a table are taken whole.
  const nodes = $isRangeSelection(selection) ? selection.extract() : selection.getNodes();
  const texts = nodes.filter($isTextNode).map((node) => ({
    key: node.getKey(),
    was: node.getFormat(),
    css: node.getStyle(),
  }));
  // What a blank paragraph is typed in is changed too, and holds no words to
  // carry a suggestion: it stays as it is.
  const blocks = nodes.filter($isElementNode).map((node) => [node, node.getTextStyle()] as const);
  edit(nodes.filter($isWords));
  for (const [block, style] of blocks) {
    if (block.getLatest().getTextStyle() !== style) block.setTextStyle(style);
  }
  const suggestion = fresh("format", by);
  for (const { key, was: format, css } of texts) {
    const node = $getNodeByKey(key);
    if (!$isTextNode(node)) continue;
    const mark = $suggestionOf(node);
    // Words being suggested take the format as they are typed: your own, and
    // nobody else's. Somebody else's change of format stays theirs, to accept
    // or reject on its own; your own grows.
    if (mark?.kind === "insert" && mark.by === by) continue;
    if (!$isWords(node) || (mark !== null && (mark.kind !== "format" || mark.by !== by))) {
      if (node.getFormat() !== format) node.setFormat(format);
      if (node.getStyle() !== css) node.setStyle(css);
      continue;
    }
    const { was = format, wasStyle } = mark ?? {};
    const formatted = node.getFormat() !== was;
    const had = getStyleObjectFromCSS(css);
    const before = SUGGESTED_STYLES.map((style) => [style, had[style] ?? ""]);
    const changes = styleChanges({ ...Object.fromEntries(before), ...wasStyle }, node.getStyle());
    $mark(
      node,
      formatted || changes.length > 0
        ? {
            ...asKind(mark ?? suggestion, "format"),
            ...(formatted && { was }),
            ...(changes.length > 0 && {
              wasStyle: Object.fromEntries(changes.map((each) => [each.style, each.was])),
            }),
          }
        : null
    );
  }
  return true;
}

/** One of {@link SUGGESTED_FORMATS} over the selection, suggested: off where
 *  all of it has it, on otherwise. */
export const $suggestFormat = (by: number, format: TextFormatType): boolean =>
  $suggestFormatting(by, (words) => {
    const on = !words.every((node) => node.hasFormat(format));
    for (const node of words) if (node.hasFormat(format) !== on) node.toggleFormat(format);
  });

/**
 * Accepts or rejects one suggestion, or every one. Accepting keeps an
 * insertion's words and a format, takes a deletion's words away and joins a
 * join's paragraphs; rejecting does the opposite of each.
 */
export function $settle(accept: boolean, id?: string): void {
  const marks: Array<[LexicalNode, Suggestion]> = [];
  for (const { node } of $dfs()) {
    const suggestion = $suggestionOf(node);
    if (suggestion !== null && (id === undefined || suggestion.id === id)) {
      marks.push([node, suggestion]);
    }
  }
  const breaks: Array<[ElementNode, Suggestion]> = [];
  for (const [node, suggestion] of marks) {
    switch (suggestion.kind) {
      case "insert":
        if (accept) $mark(node, null);
        else node.remove();
        break;
      case "delete":
        if (accept) node.remove();
        else {
          $mark(node, null);
          $putBack(node, suggestion);
        }
        break;
      case "format":
        $mark(node, null);
        if (!accept) $putBack(node, suggestion);
        break;
      default:
        breaks.push([node as ElementNode, suggestion]);
    }
  }
  for (const [block, suggestion] of breaks) {
    if (!block.isAttached()) continue;
    $mark(block, null);
    if ((suggestion.kind === "join") === accept) $mergeIntoPrevious(block);
  }
}

/** One suggestion as its card shows it. */
export interface SuggestionSummary {
  id: string;
  by: number;
  at: string;
  /** The words it adds and the words it takes away, a line break as "\n". */
  inserted: string;
  deleted: string;
  /** The formats it turns on, and off. */
  formatsOn: SuggestedFormat[];
  formatsOff: SuggestedFormat[];
  /** The styles it sets, empty for one it takes off. */
  styles: Partial<Record<SuggestedStyle, string>>;
  /** Whether it adds a paragraph break, or takes one away. */
  splits: boolean;
  joins: boolean;
  /** Its first node, in the document's order: where its card sits. */
  key: NodeKey;
}

/** Every suggestion in the document, in the order they first appear. */
export function $listSuggestions(): SuggestionSummary[] {
  const found = new Map<string, SuggestionSummary>();
  for (const { node } of $dfs()) {
    const suggestion = $suggestionOf(node);
    if (suggestion === null) continue;
    let summary = found.get(suggestion.id);
    if (summary === undefined) {
      summary = {
        id: suggestion.id,
        by: suggestion.by,
        at: suggestion.at,
        inserted: "",
        deleted: "",
        formatsOn: [],
        formatsOff: [],
        styles: {},
        splits: false,
        joins: false,
        key: node.getKey(),
      };
      found.set(suggestion.id, summary);
    }
    const words = $isLineBreakNode(node) ? "\n" : $isTextNode(node) ? node.getTextContent() : "";
    if (suggestion.kind === "insert") summary.inserted += words;
    else if (suggestion.kind === "delete") summary.deleted += words;
    else if (suggestion.kind === "split") summary.splits = true;
    else if (suggestion.kind === "join") summary.joins = true;
    else if ($isTextNode(node)) {
      const { was = node.getFormat(), wasStyle = {} } = suggestion;
      for (const { style, now } of styleChanges(wasStyle, node.getStyle())) {
        summary.styles[style] = now;
      }
      for (const format of SUGGESTED_FORMATS) {
        const bit = TEXT_TYPE_TO_FORMAT[format];
        const now = (node.getFormat() & bit) !== 0;
        if (now === ((was & bit) !== 0)) continue;
        const list = now ? summary.formatsOn : summary.formatsOff;
        if (!list.includes(format)) list.push(format);
      }
    }
  }
  return [...found.values()];
}

/** The suggestion at the caret: the one marking the words it is in or
 *  beside, or the break of the block it is in. */
export function $suggestionAtSelection(): string | null {
  const selection = $getSelection();
  if (!$isRangeSelection(selection)) return null;
  const point = selection.anchor;
  const before = $besidePoint(point, true);
  const block = $blockOf(point.getNode());
  const here =
    $suggestionOf(point.getNode()) ??
    (before ? $suggestionOf(before) : null) ??
    (block ? $suggestionOf(block) : null);
  return here?.id ?? null;
}

/** Selects the words `marks` picks out, for a card to show where it is. */
export function $selectMarked(marks: (node: LexicalNode) => boolean): void {
  const marked = $dfs()
    .map(({ node }) => node)
    .filter(marks);
  const first = marked[0];
  const last = marked[marked.length - 1];
  if (first === undefined || last === undefined) return;
  if ($isTextNode(first) && $isTextNode(last)) {
    const selection = first.select(0, 0);
    selection.focus.set(last.getKey(), last.getTextContentSize(), "text");
  } else if ($isElementNode(first)) {
    first.selectStart();
  } else {
    first.selectPrevious();
  }
}
