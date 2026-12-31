import { $isListItemNode, ListExtension, ListItemNode } from "@lexical/list";
import { HeadingNode, QuoteNode, RichTextExtension } from "@lexical/rich-text";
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
  type DOMConversion,
  type DOMExportOutput,
  defineExtension,
  type ElementNode,
  INSERT_PARAGRAPH_COMMAND,
  isHTMLElement,
  type Klass,
  type LexicalEditor,
  type LexicalNode,
  type NodeKey,
  type NodeMutation,
  ParagraphNode,
  type RangeSelection,
} from "lexical";

import { TitleExtension } from "@/ui/editor/extensions/title-extension";
import { TEXT_BLOCKS } from "@/ui/editor/nodes/text-blocks";

/**
 * A paragraph's spacing, as Word and Google Docs keep it: its line spacing, a
 * multiple of a single line, and the space before and after it and its
 * indents from each margin, in the editor's pixels, as its font sizes are. A
 * paragraph that sets none of them keeps the look of its text style. Its left
 * indent is on top of the steps Lexical indents it by.
 */
export interface Spacing {
  lineSpacing?: number;
  spaceBefore?: number;
  spaceAfter?: number;
  indentLeft?: number;
  indentRight?: number;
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
  indentLeft: [0, 1000],
  indentRight: [0, 1000],
};

/** How far one of Lexical's steps indents a block: the theme's
 *  `--lexical-indent-base-value`. */
const INDENT_STEP = 40;

/** How far in from the left margin a block starts, in the editor's pixels. */
export const $leftIndent = (block: ElementNode): number =>
  block.getIndent() * INDENT_STEP + ($getSpacing(block).indentLeft ?? 0);

/** Start a block this far in from the left margin, or the right. A list
 *  item's steps are the list's it is in, so its indent is on top of them. */
export function $setIndent(block: ElementNode, side: "left" | "right", px: number): void {
  if (side === "right") {
    $setSpacing(block, { indentRight: px || undefined });
    return;
  }
  const steps = $isListItemNode(block) ? block.getIndent() * INDENT_STEP : 0;
  if (!steps && block.getIndent()) block.setIndent(0);
  $setSpacing(block, { indentLeft: Math.max(0, px - steps) || undefined });
}

export const allowedSpacing = (key: SpacingKey, value: unknown): value is number => {
  const [low, high] = SPACING_LIMITS[key];
  return typeof value === "number" && value >= low && value <= high;
};

/** Each kept as node state, a key of its own, so it saves in the document's
 *  JSON and two people spacing one paragraph each keep what they set. */
const STATES = (Object.keys(SPACING_LIMITS) as SpacingKey[]).map(
  (key) =>
    [
      key,
      createState(key, {
        parse: (value): number | undefined => (allowedSpacing(key, value) ? value : undefined),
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
export function drawSpacingOn(dom: HTMLElement, spacing: Spacing) {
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
  // A list item's own margin is where its marker goes, and moves with it.
  const margin = (side: "Left" | "Right") =>
    dom.tagName === "LI" ? parseFloat(getComputedStyle(dom)[`margin${side}`]) || 0 : 0;
  if (spacing.indentLeft !== undefined)
    css["margin-left"] = `${margin("Left") + spacing.indentLeft}px`;
  if (spacing.indentRight !== undefined) {
    css["margin-right"] = `${margin("Right") + spacing.indentRight}px`;
    // For what is placed from the column's edge in it (`editor-theme.css`).
    css["--indent-right"] = `${spacing.indentRight}px`;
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

/** Word and Docs keep a paragraph's space in points: the editor's 16px text
 *  is their 11pt, as the Word export writes it. */
export const PT_PER_PX = 11 / 16;

/** A CSS length in the editor's pixels; Word writes a zero as `0in`. */
function cssPx(value: string): number | undefined {
  if (value === "0") return 0;
  if (value.endsWith("px")) return parseFloat(value);
  if (value.endsWith("pt")) return parseFloat(value) / PT_PER_PX;
  if (value.endsWith("in")) return (parseFloat(value) * 72) / PT_PER_PX;
  return undefined;
}

/** A multiple of a single line, from a CSS line height: Word writes a percent
 *  of its single line (`115%`) and `normal` for single, while Docs and a
 *  browser write a multiple of the text's size (Docs' 1.15 is 1.38). */
function lineMultiple(value: string): number | undefined {
  if (value === "normal") return 1;
  if (value.endsWith("%")) return parseFloat(value) / 100;
  return value === "" ? undefined : Number(value) / SINGLE_LINE;
}

/** The spacing a pasted block's own style sets, each kept only where a
 *  paragraph may hold it. */
function spacingFromCss(style: CSSStyleDeclaration, tag: string): Spacing {
  const read: Record<SpacingKey, number | undefined> = {
    lineSpacing: lineMultiple(style.lineHeight.trim()),
    spaceBefore: cssPx(style.marginTop.trim()),
    spaceAfter: cssPx(style.marginBottom.trim()),
    // Word and Docs both set a list item's markers out with its margin.
    indentLeft: tag === "li" ? undefined : cssPx(style.marginLeft.trim()) || undefined,
    indentRight: tag === "li" ? undefined : cssPx(style.marginRight.trim()) || undefined,
  };
  return Object.fromEntries(
    Object.entries(read)
      .map(([key, value]) => [
        key,
        value === undefined ? value : Number(value.toFixed(key === "lineSpacing" ? 2 : 0)),
      ])
      .filter(([key, value]) => allowedSpacing(key as SpacingKey, value))
  );
}

/** A pasted block: its own conversion, keeping the spacing Word or Docs set
 *  on it. Each of these tags is converted at priority 0, so this one is
 *  taken in its place. */
const importing =
  (klass: Klass<ElementNode>, tag: string) =>
  (element: HTMLElement): DOMConversion | null => {
    const own = klass.importDOM?.()?.[tag]?.(element);
    if (!own) return null;
    return {
      priority: 1,
      conversion: (dom) => {
        const output = own.conversion(dom);
        const spacing = spacingFromCss(dom.style, tag);
        const node = output?.node;
        if (node && !Array.isArray(node) && Object.keys(spacing).length) $setSpacing(node, spacing);
        return output;
      },
    };
  };

/** A block copied out: its own element, its spacing in the style Word, Docs
 *  and this editor read back. */
function exporting(editor: LexicalEditor, node: LexicalNode): DOMExportOutput {
  const output = node.exportDOM(editor);
  const { lineSpacing, spaceBefore, spaceAfter, indentLeft, indentRight } = $getSpacing(node);
  const style = isHTMLElement(output.element) ? output.element.style : null;
  const points = (px: number) => `${Number((px * PT_PER_PX).toFixed(2))}pt`;
  if (style && lineSpacing !== undefined) {
    style.lineHeight = String(Number((lineSpacing * SINGLE_LINE).toFixed(3)));
  }
  if (style && spaceBefore !== undefined) style.marginTop = points(spaceBefore);
  if (style && spaceAfter !== undefined) style.marginBottom = points(spaceAfter);
  if (style && indentLeft !== undefined) style.marginLeft = points(indentLeft);
  if (style && indentRight !== undefined) style.marginRight = points(indentRight);
  return output;
}

const HEADINGS = ["h1", "h2", "h3", "h4", "h5", "h6"] as const;

const onMutation = (editor: LexicalEditor) => (mutations: Map<NodeKey, NodeMutation>) =>
  editor.getEditorState().read(() => {
    for (const [key, mutation] of mutations) {
      const block = mutation === "destroyed" ? null : $getNodeByKey(key);
      const dom = editor.getElementByKey(key);
      if (block && dom) drawSpacingOn(dom, $getSpacing(block));
    }
  });

/** Draw the spacing of `editor`'s blocks, each of `kinds`: the page's, or a
 *  shape's text, which has an editor of its own. */
export const drawSpacing = (
  editor: LexicalEditor,
  kinds: readonly Klass<LexicalNode>[] = TEXT_BLOCKS
) =>
  mergeRegister(
    ...kinds.map((klass) =>
      editor.registerMutationListener(klass, onMutation(editor), { skipInitialization: false })
    )
  );

/**
 * Paragraph spacing: kept on each text block, drawn on it, and carried to
 * the paragraph Enter starts, as a word processor carries a paragraph's
 * format. It runs after the commands that turn Enter into something else
 * (leaving a list or a callout) and in place of the rich-text default, which
 * starts the paragraph without it; a suggested break carries it too. Pasted
 * from Word or Docs, a block keeps the spacing they set on it, and copied out
 * it carries its own.
 */
export const ParagraphSpacingExtension = defineExtension({
  name: "@initiative/paragraph-spacing",
  // What registers the blocks it keeps spacing on.
  dependencies: [RichTextExtension, ListExtension, TitleExtension],
  html: {
    export: new Map(TEXT_BLOCKS.map((klass) => [klass, exporting])),
    import: {
      p: importing(ParagraphNode, "p"),
      blockquote: importing(QuoteNode, "blockquote"),
      li: importing(ListItemNode, "li"),
      ...Object.fromEntries(HEADINGS.map((tag) => [tag, importing(HeadingNode, tag)])),
    },
  },
  register: (editor) =>
    mergeRegister(
      drawSpacing(editor),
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
