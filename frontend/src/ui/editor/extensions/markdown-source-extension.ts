import { effect } from "@lexical/extension";
import { $isElementNode, defineExtension } from "lexical";

import { $bodyBlocks } from "@/ui/editor/extensions/header-footer-extension";
import { $isMarkdownSource } from "@/ui/editor/plugins/actions/markdown-toggle-plugin";
import { SuggestionsExtension } from "@/ui/editor/suggestions/suggestions-extension";
import { registerMarkdownSource } from "@/ui/markdown/source";

/** The keys that format text write Markdown while a document is its Markdown
 *  source, and Enter goes on with a list. What is typed there is edited, never
 *  suggested. */
export const MarkdownSourceExtension = defineExtension({
  name: "@initiative/markdown-source",
  dependencies: [SuggestionsExtension],
  register: (editor, _config, state) => {
    const { mode } = state.getDependency(SuggestionsExtension).output;
    return effect(() =>
      mode.value !== "editing"
        ? undefined
        : registerMarkdownSource(editor, () => {
            const [source] = $isMarkdownSource() ? $bodyBlocks() : [];
            return $isElementNode(source) ? source : null;
          })
    );
  },
});
