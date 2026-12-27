import { effect } from "@lexical/extension";
import {
  CHECK_LIST,
  ELEMENT_TRANSFORMERS,
  MULTILINE_ELEMENT_TRANSFORMERS,
  registerMarkdownShortcuts,
  TEXT_FORMAT_TRANSFORMERS,
  TEXT_MATCH_TRANSFORMERS,
  type Transformer,
} from "@lexical/markdown";
import { defineExtension, safeCast } from "lexical";

import { SuggestionsExtension } from "@/ui/editor/suggestions/suggestions-extension";
import { createCalloutTransformer } from "@/ui/editor/transformers/markdown-callout-transformer";
import { createColumnsTransformer } from "@/ui/editor/transformers/markdown-columns-transformer";
import { EMOJI } from "@/ui/editor/transformers/markdown-emoji-transformer";
import {
  EXCALIDRAW_EXPORT,
  EXCALIDRAW_IMPORT,
} from "@/ui/editor/transformers/markdown-excalidraw-transformer";
import { FOOTNOTE } from "@/ui/editor/transformers/markdown-footnotes";
import { HR } from "@/ui/editor/transformers/markdown-hr-transformer";
import { IMAGE } from "@/ui/editor/transformers/markdown-image-transformer";
import { NUMBERED_LISTS } from "@/ui/editor/transformers/markdown-list-transformer";
import { STATUS } from "@/ui/editor/transformers/markdown-status-transformer";
import { createTableTransformer } from "@/ui/editor/transformers/markdown-table-transformer";
import { TITLE } from "@/ui/editor/transformers/markdown-title-transformer";
import { TWEET } from "@/ui/editor/transformers/markdown-tweet-transformer";

/** The transformers a document's Markdown is read and written with: the
 *  host's, then the core's. */
export function markdownTransformers(host: readonly Transformer[]): Transformer[] {
  const transformers: Transformer[] = [
    // Ahead of the Markdown their syntax would otherwise be read as.
    ...host,
    // Ahead of the quote it would otherwise be read as.
    createCalloutTransformer(() => transformers),
    createColumnsTransformer(() => transformers),
    // Ahead of the code block a drawing's fence would otherwise be read as.
    EXCALIDRAW_IMPORT,
    EXCALIDRAW_EXPORT,
    createTableTransformer([
      ...host.filter((transformer) => transformer.type === "text-match"),
      FOOTNOTE,
    ]),
    HR,
    IMAGE,
    EMOJI,
    FOOTNOTE,
    TWEET,
    CHECK_LIST,
    ...NUMBERED_LISTS,
    STATUS,
    TITLE,
    ...ELEMENT_TRANSFORMERS,
    ...MULTILINE_ELEMENT_TRANSFORMERS,
    ...TEXT_FORMAT_TRANSFORMERS,
    ...TEXT_MATCH_TRANSFORMERS,
  ];
  return transformers;
}

/**
 * Markdown shortcuts, through the transformers the host adds to the core's.
 * Its output is the whole list, for whatever else reads or writes the
 * document as Markdown.
 */
export const MarkdownShortcutsExtension = defineExtension({
  name: "@initiative/markdown-shortcuts",
  dependencies: [SuggestionsExtension],
  config: safeCast<{ transformers: Transformer[] }>({ transformers: [] }),
  mergeConfig: (config, overrides) => ({
    transformers: [...config.transformers, ...(overrides.transformers ?? [])],
  }),
  build: (_editor, { transformers }) => markdownTransformers(transformers),
  // A shortcut turns typed words into structure, which is edited, never
  // suggested: none fires while suggesting.
  register: (editor, _config, state) => {
    const { mode } = state.getDependency(SuggestionsExtension).output;
    return effect(() =>
      mode.value === "suggesting" ? undefined : registerMarkdownShortcuts(editor, state.getOutput())
    );
  },
});
