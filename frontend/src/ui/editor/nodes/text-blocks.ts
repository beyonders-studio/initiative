import { ListItemNode } from "@lexical/list";
import { HeadingNode, QuoteNode } from "@lexical/rich-text";
import { ParagraphNode } from "lexical";

import { SubtitleNode, TitleNode } from "@/ui/editor/nodes/title-node";

/** The blocks that hold a line of text: a paragraph in any text style, and a
 *  list item. A suggested paragraph break goes before one, and a paragraph's
 *  spacing is kept on one. */
export const TEXT_BLOCKS = [
  ParagraphNode,
  HeadingNode,
  TitleNode,
  SubtitleNode,
  QuoteNode,
  ListItemNode,
];
