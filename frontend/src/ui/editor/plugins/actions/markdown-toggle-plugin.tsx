import { $createCodeNode, $isCodeNode } from "@lexical/code";
import { $generateNodesFromMarkdownString, type Transformer } from "@lexical/markdown";
import { diffArrays } from "diff";
import {
  $createParagraphNode,
  $createTextNode,
  $getRoot,
  $getSelection,
  $getState,
  $isElementNode,
  $isParagraphNode,
  $isTextNode,
  $parseSerializedNode,
  $setState,
  createState,
  type LexicalEditor,
  type LexicalNode,
  type SerializedLexicalNode,
} from "lexical";

import { $bodyBlocks, HeaderFooterNode } from "@/ui/editor/extensions/header-footer-extension";
import { $readFootnotes, $writeMarkdown } from "@/ui/editor/transformers/markdown-footnotes";

// Both directions use Lexical's CommonMark default for
// `shouldPreserveNewLines` (false), here and in `$writeMarkdown`. This is the
// only configuration that round-trips:
//   Lexical Para A + Para B  →  "A\n\nB"  →  Lexical Para A + Para B
//   Lexical LineBreakNode    →  "\\\n"     →  Lexical LineBreakNode
// With shouldPreserveNewLines=true on export, paragraphs collapse to a
// single `\n` — indistinguishable from a soft break — and the round trip
// loses paragraph structure. The cost of `false` is that LineBreakNode
// serializes as the CommonMark hard-break (`\\\n`, a literal backslash
// before the newline) rather than a bare `\n`. A bare `\n` for soft
// breaks isn't viable here: on re-import CommonMark treats it as
// whitespace and the break is lost entirely.

/** A block of the body, and the Markdown it was written as. */
interface WrittenBlock {
  markdown: string;
  block: SerializedLexicalNode;
}

/**
 * The body a Markdown source was written from. Markdown has no words for a
 * widget's settings, a cell's fill or a picture's size, so a block whose
 * Markdown nobody changed goes back as it was. It is kept on the source's code
 * block, so it is saved and shared with it, whoever switches back and when.
 */
const writtenFrom = createState("writtenFrom", {
  parse: (value) => (Array.isArray(value) ? (value as WrittenBlock[]) : undefined),
});

/** Whether the body is its own Markdown source, as the toggle below leaves it. */
export const $isMarkdownSource = (): boolean => {
  const [first, ...others] = $bodyBlocks();
  return (
    $isCodeNode(first) &&
    first.getLanguage() === "markdown" &&
    (others.length === 0 || $getState(first, writtenFrom) !== undefined)
  );
};

/** An empty line, which Markdown reads as a paragraph of empty text. */
const $isBlank = (node: LexicalNode): boolean =>
  $isParagraphNode(node) &&
  node.getChildren().every((child) => $isTextNode(child) && !child.getTextContent().trim());

/** One block's own Markdown. It takes the block out of where it was. */
const $markdownOf = (block: LexicalNode, transformers: Transformer[]): string =>
  $writeMarkdown(transformers, $createParagraphNode().append(block));

/**
 * The blocks a Markdown source reads as, with each block of `written` whose
 * Markdown still reads as it did put back as it was. One that Markdown shows
 * nothing of is kept too, since nobody reading the source could see it.
 */
function $readSource(
  source: string,
  written: readonly WrittenBlock[],
  transformers: Transformer[]
): LexicalNode[] {
  const $read = (markdown: string) => {
    const holder = $createParagraphNode();
    $readFootnotes(markdown, transformers, (body) =>
      holder.append(...$generateNodesFromMarkdownString(body, transformers)).getChildren()
    );
    return holder.getChildren().filter((block) => !$isBlank(block));
  };
  const $write = (blocks: LexicalNode[]) => blocks.map((block) => $markdownOf(block, transformers));
  const read = $read(source);
  // Compared as Markdown writes them once read, so a block that does not come
  // back word for word is still told to be unchanged.
  const shown = written.map(({ markdown }) => $write($read(markdown)));

  // Where each of the blocks shown is now, or undefined for one changed.
  const at: (number | undefined)[] = [];
  let next = 0;
  for (const { value, added, removed } of diffArrays(shown.flat(), $write(read))) {
    if (removed) at.push(...value.map(() => undefined));
    else if (added) next += value.length;
    else for (const _ of value) at.push(next++);
  }

  const body: LexicalNode[] = [];
  const unseen: LexicalNode[] = [];
  let placed = 0;
  let from = 0;
  let changed = false;
  for (const [index, { block }] of written.entries()) {
    const places = at.slice(from, from + shown[index].length);
    from += places.length;
    const [first] = places;
    if (places.length === 0) {
      const node = $parseSerializedNode(block);
      // After a change, it follows what that change reads as.
      if (!changed) body.push(node);
      else if (!$isBlank(node)) unseen.push(node);
    } else if (first !== undefined && places.every((place, i) => place === first + i)) {
      body.push(...read.slice(placed, first), ...unseen.splice(0), $parseSerializedNode(block));
      placed = first + places.length;
      changed = false;
    } else changed = true;
  }
  return [...body, ...read.slice(placed), ...unseen];
}

/** Swaps the body for its Markdown source in a code block, or back. */
export function toggleMarkdownSource(editor: LexicalEditor, transformers: Transformer[]) {
  const blocks = editor
    .read(() => editor.getEditorState().toJSON().root.children)
    .filter(({ type }) => type !== HeaderFooterNode.getType());
  editor.update(() => {
    const [source] = $bodyBlocks();
    if (source && $isMarkdownSource()) {
      const body = $readSource(
        source.getTextContent(),
        $getState(source, writtenFrom) ?? [],
        transformers
      );
      for (const block of body.length > 0 ? body : [$createParagraphNode()]) {
        source.insertBefore(block);
      }
      source.remove();
      const [first] = $bodyBlocks();
      if ($getSelection() !== null && $isElementNode(first)) first.selectStart();
      return;
    }
    // Its headers and footers, which Markdown has none of, stay as they are.
    const children = $bodyBlocks();
    const markdown = $writeMarkdown(transformers, $createParagraphNode().append(...children));
    const codeNode = $createCodeNode("markdown");
    codeNode.append($createTextNode(markdown));
    // An empty body is not worth keeping: what is written takes its place.
    if (!children.every($isBlank)) {
      $setState(
        codeNode,
        writtenFrom,
        children.map((child, index) => ({
          markdown: $markdownOf(child, transformers),
          block: blocks[index],
        }))
      );
    }
    for (const child of children) child.remove();
    $getRoot().append(codeNode);
    if (markdown.length === 0 || $getSelection() !== null) {
      codeNode.selectStart();
    }
  });
}
