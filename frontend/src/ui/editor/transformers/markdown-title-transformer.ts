import type { ElementTransformer } from "@lexical/markdown";
import type { LexicalNode } from "lexical";

import { $isTitleNode, TitleNode } from "@/ui/editor/nodes/title-node";

/**
 * A Title, which Markdown has no word for, written as the heading it reads
 * as. Nothing is read back as one, so no Markdown, and nothing typed, makes a
 * Title. A Subtitle needs no transformer: it is written as its words, a line
 * of their own.
 */
export const TITLE: ElementTransformer = {
  dependencies: [TitleNode],
  export: (node: LexicalNode, exportChildren) =>
    $isTitleNode(node) ? `# ${exportChildren(node)}` : null,
  regExp: /(?!)/,
  replace: () => false,
  type: "element",
};
