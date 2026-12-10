import { ListExtension } from "@lexical/list";
import { RichTextExtension } from "@lexical/rich-text";
import { $isTableSelection } from "@lexical/table";
import { $findMatchingParent, mergeRegister } from "@lexical/utils";
import {
  $getNodeByKey,
  $getSelection,
  $getState,
  $isRangeSelection,
  $setState,
  COMMAND_PRIORITY_BEFORE_EDITOR,
  createState,
  defineExtension,
  type ElementNode,
  INSERT_PARAGRAPH_COMMAND,
  type LexicalEditor,
  type LexicalNode,
  type NodeKey,
  type NodeMutation,
  type RangeSelection,
} from "lexical";

import { TitleExtension } from "@/ui/editor/extensions/title-extension";
import { TEXT_BLOCKS } from "@/ui/editor/nodes/text-blocks";

/**
 * A paragraph's spacing, as Word and Google Docs keep it: its line spacing, a
 * multiple of a single line, and the space before and after it, in the
 * editor's pixels, as its font sizes are. A paragraph that sets none of them
 * keeps the look of its text style.
 */
export interface Spacing {
  lineSpacing?: number;
  spaceBefore?: number;
  spaceAfter?: number;
}

type SpacingKey = keyof Spacing;

/** A single line, as a multiple of the text's size: Google Docs pastes its
 *  1.15 spacing as a line height of 1.38. */
export const SINGLE_LINE = 1.2;

/** What each can be set to, within what a page can hold. */
export const SPACING_LIMITS: Record<SpacingKey, readonly [number, number]> = {
  lineSpacing: [0.5, 5],
  spaceBefore: [0, 400],
  spaceAfter: [0, 400],
};

/** Each kept as node state, a key of its own, so it saves in the document's
 *  JSON and two people spacing one paragraph each keep what they set. */
const STATES = (Object.keys(SPACING_LIMITS) as SpacingKey[]).map(
  (key) =>
    [
      key,
      createState(key, {
        parse: (value): number | undefined => {
          const [low, high] = SPACING_LIMITS[key];
          return typeof value === "number" && value >= low && value <= high ? value : undefined;
        },
      }),
    ] as const
);

/** The block a node's text is in, where spacing is kept. */
export const $textBlockOf = (node: LexicalNode): ElementNode | null =>
  $findMatchingParent(node, (candidate) =>
    TEXT_BLOCKS.some((klass) => candidate instanceof klass)
  ) as ElementNode | null;

export const $getSpacing = (block: LexicalNode): Spacing =>
  Object.fromEntries(
    STATES.map(([key, state]) => [key, $getState(block, state)]).filter(
      ([, value]) => value !== undefined
    )
  );

/** Change a block's spacing; a key given as `undefined` is cleared. */
export function $setSpacing(block: LexicalNode, patch: Spacing): void {
  for (const [key, state] of STATES) {
    if (key in patch) $setState(block, state, patch[key]);
  }
}

/** The blocks a spacing applies to: each the selection touches, the one it
 *  starts in first. */
export function $selectedTextBlocks(): ElementNode[] {
  const selection = $getSelection();
  if (!($isRangeSelection(selection) || $isTableSelection(selection))) return [];
  const blocks = new Map<NodeKey, ElementNode>();
  for (const node of [selection.anchor.getNode(), ...selection.getNodes()]) {
    const block = $textBlockOf(node);
    if (block) blocks.set(block.getKey(), block);
  }
  return [...blocks.values()];
}

/** Start a paragraph at the selection, as Enter does, in the spacing of the
 *  block it splits where it is the same kind: a heading ended goes on in
 *  Normal text, in Normal's spacing. */
export function $insertParagraphWithSpacing(selection: RangeSelection): void {
  const block = $textBlockOf(selection.anchor.getNode());
  const spacing = block ? $getSpacing(block) : {};
  const next = selection.insertParagraph();
  if (next && next.getType() === block?.getType()) $setSpacing(next, spacing);
}

/** The CSS properties last drawn on each block, so spacing taken off is
 *  undrawn. */
const drawn = new WeakMap<HTMLElement, string[]>();

/**
 * Draw a block's spacing. The space before and after it is inside it, as
 * padding in place of its style's margin, so it adds to the next block's
 * space as Word adds it, and a rule or bar the block draws spans it as
 * Word's paragraph borders do. A checklist's box follows its first line
 * down (`--first-line-shift`).
 */
function draw(dom: HTMLElement, spacing: Spacing) {
  for (const property of drawn.get(dom) ?? []) dom.style.removeProperty(property);
  if (!Object.keys(spacing).length) {
    drawn.delete(dom);
    return;
  }
  // Only a checklist item draws something beside its first line: its box.
  const boxed = dom.getAttribute("role") === "checkbox";
  const lineBefore = boxed ? parseFloat(getComputedStyle(dom).lineHeight) : 0;
  const css: Record<string, string> = {};
  if (spacing.lineSpacing !== undefined)
    css["line-height"] = `${spacing.lineSpacing * SINGLE_LINE}`;
  if (spacing.spaceBefore !== undefined) {
    css["margin-top"] = "0";
    css["padding-top"] = `${spacing.spaceBefore}px`;
  }
  if (spacing.spaceAfter !== undefined) {
    css["margin-bottom"] = "0";
    css["padding-bottom"] = `${spacing.spaceAfter}px`;
  }
  for (const [property, value] of Object.entries(css)) dom.style.setProperty(property, value);
  // A taller line sets its words lower in it, by half what it grew.
  const lineAfter = boxed ? parseFloat(getComputedStyle(dom).lineHeight) : 0;
  const grew =
    Number.isFinite(lineBefore) && Number.isFinite(lineAfter) ? lineAfter - lineBefore : 0;
  const shift = boxed ? (spacing.spaceBefore ?? 0) + grew / 2 : 0;
  if (shift) {
    dom.style.setProperty("--first-line-shift", `${shift}px`);
    css["--first-line-shift"] = "";
  }
  drawn.set(dom, Object.keys(css));
}

const onMutation = (editor: LexicalEditor) => (mutations: Map<NodeKey, NodeMutation>) =>
  editor.getEditorState().read(() => {
    for (const [key, mutation] of mutations) {
      const block = mutation === "destroyed" ? null : $getNodeByKey(key);
      const dom = editor.getElementByKey(key);
      if (block && dom) draw(dom, $getSpacing(block));
    }
  });

/**
 * Paragraph spacing: kept on each text block, drawn on it, and carried to
 * the paragraph Enter starts, as a word processor carries a paragraph's
 * format. It runs after the commands that turn Enter into something else
 * (leaving a list or a callout) and in place of the rich-text default, which
 * starts the paragraph without it; a suggested break carries it too.
 */
export const ParagraphSpacingExtension = defineExtension({
  name: "@initiative/paragraph-spacing",
  // What registers the blocks it keeps spacing on.
  dependencies: [RichTextExtension, ListExtension, TitleExtension],
  register: (editor) =>
    mergeRegister(
      ...TEXT_BLOCKS.map((klass) =>
        editor.registerMutationListener(klass, onMutation(editor), {
          skipInitialization: false,
        })
      ),
      editor.registerCommand(
        INSERT_PARAGRAPH_COMMAND,
        () => {
          const selection = $getSelection();
          if (!$isRangeSelection(selection)) return false;
          const block = $textBlockOf(selection.anchor.getNode());
          // Nothing to carry: the rich-text default starts it.
          if (!block || !Object.keys($getSpacing(block)).length) return false;
          $insertParagraphWithSpacing(selection);
          return true;
        },
        COMMAND_PRIORITY_BEFORE_EDITOR
      )
    ),
});
