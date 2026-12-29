import { $isListNode } from "@lexical/list";
import {
  $convertFromMarkdownString,
  type ElementTransformer,
  ORDERED_LIST,
  type Transformer,
} from "@lexical/markdown";
import {
  $createParagraphNode,
  $createTextNode,
  $getRoot,
  $isParagraphNode,
  type ElementNode,
  type LexicalNode,
} from "lexical";

import { $readFootnotes } from "@/ui/editor/transformers/markdown-footnotes";

/** The lists an import has read as `1)`. */
const parenLists = new WeakSet<LexicalNode>();

const $isNumberedList = (node: LexicalNode | null) =>
  $isListNode(node) && node.getListType() === "number";

/** A numbered list written `1.`, or `1)`. As in CommonMark, one written the
 *  other way from the list above it is a list of its own: exports write two in
 *  a row so. */
const numberedList = (regExp: RegExp, paren: boolean): ElementTransformer => ({
  ...ORDERED_LIST,
  regExp,
  replace: (line, children, match, isImport) => {
    const container = line.getParent();
    if (!isImport || match[1] || !container) {
      return ORDERED_LIST.replace(line, children, match, isImport);
    }
    let above = line.getPreviousSibling();
    while ($isParagraphNode(above) && !above.getTextContent().trim()) {
      above = above.getPreviousSibling();
    }
    // An item joins the list above it unless a block stands between them.
    const between =
      above && $isNumberedList(above) && parenLists.has(above) !== paren
        ? $createParagraphNode().append($createTextNode("-"))
        : null;
    if (between) line.insertBefore(between);
    const replaced = ORDERED_LIST.replace(line, children, match, isImport);
    between?.remove();
    const list = container.getLastChild();
    if (paren && list) parenLists.add(list);
    return replaced;
  },
});

export const NUMBERED_LISTS: Transformer[] = [
  numberedList(ORDERED_LIST.regExp, false),
  numberedList(/^(\s*)(\d{1,})\)\s/, true),
];

/** Read Markdown into `container`, the document unless given. Two numbered
 *  lists in a row keep an empty line between them, or the editor joins them. */
export function $importMarkdown(
  markdown: string,
  transformers: Transformer[],
  container: ElementNode = $getRoot()
): void {
  $readFootnotes(markdown, transformers, (body) => {
    $convertFromMarkdownString(body, transformers, container);
    return container.getChildren();
  });
  for (const node of container.getChildren()) {
    if ($isNumberedList(node) && $isNumberedList(node.getPreviousSibling())) {
      node.insertBefore($createParagraphNode());
    }
  }
}
