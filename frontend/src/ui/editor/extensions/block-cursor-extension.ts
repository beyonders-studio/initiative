import {
  $createRangeSelection,
  $needsBlockCursorBeside,
  $setSelection,
  CLICK_COMMAND,
  COMMAND_PRIORITY_LOW,
  defineExtension,
} from "lexical";

import { $bodyBlocks, $headersAndFooters } from "@/ui/editor/extensions/header-footer-extension";

/**
 * A click in the space between two blocks of the page that hold no caret of
 * their own (widgets, tables, embeds), or above or below one at the page's
 * edge, puts the caret there: Lexical's block cursor, the line the theme
 * draws, where typing opens a paragraph. The browser puts no caret there by
 * itself.
 */
export const BlockCursorExtension = defineExtension({
  name: "@initiative/block-cursor",
  register: (editor) =>
    editor.registerCommand<MouseEvent>(
      CLICK_COMMAND,
      (event) => {
        if (!editor.isEditable() || event.target !== editor.getRootElement()) return false;
        const blocks = $bodyBlocks();
        const rect = (index: number) =>
          editor.getElementByKey(blocks[index]?.getKey() ?? "")?.getBoundingClientRect();
        // The first block below the click, which the caret goes before.
        let index = blocks.findIndex((_, i) => (rect(i)?.top ?? 0) > event.clientY);
        if (index === -1) index = blocks.length;
        // Beside a block rather than between two: the browser's to place.
        if (index > 0 && (rect(index - 1)?.bottom ?? 0) > event.clientY) return false;
        // Beside text the caret goes in the text, as the browser puts it.
        const before = blocks[index - 1] ?? null;
        const after = blocks[index] ?? null;
        const closed = (block: typeof before) => block === null || $needsBlockCursorBeside(block);
        if (blocks.length === 0 || !closed(before) || !closed(after)) return false;
        const selection = $createRangeSelection();
        const at = index + $headersAndFooters().length;
        selection.anchor.set("root", at, "element");
        selection.focus.set("root", at, "element");
        $setSelection(selection);
        return true;
      },
      COMMAND_PRIORITY_LOW
    ),
});
