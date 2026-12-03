import { defineExtension } from "lexical";

import { SubtitleNode, TitleNode } from "@/ui/editor/nodes/title-node";

/** The Title and Subtitle text styles, beside the rich-text extension's
 *  headings. */
export const TitleExtension = defineExtension({
  name: "@initiative/title",
  nodes: [TitleNode, SubtitleNode],
});
