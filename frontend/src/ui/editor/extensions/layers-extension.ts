/**
 * Selecting, moving, grouping and deleting the document's pictures and shapes
 * (`layers.ts`), and which tab of the panel beside the page is open for them.
 */

import { signal } from "@lexical/extension";
import { IS_APPLE, mergeRegister } from "@lexical/utils";
import {
  $getSelection,
  $isElementNode,
  $isNodeSelection,
  CLICK_COMMAND,
  COMMAND_PRIORITY_HIGH,
  COMMAND_PRIORITY_LOW,
  defineExtension,
  KEY_BACKSPACE_COMMAND,
  KEY_DELETE_COMMAND,
  KEY_DOWN_COMMAND,
  type LexicalNode,
  SELECTION_INSERT_CLIPBOARD_NODES_COMMAND,
} from "lexical";

import {
  $group,
  $isObjectNode,
  $isOneGroup,
  $nudge,
  $placeOf,
  $press,
  $selectedObjects,
  $ungroup,
} from "@/ui/editor/layers";
import { $getFormat, $setFormat, type Format } from "@/ui/editor/nodes/format-state";
import { SuggestionsExtension } from "@/ui/editor/suggestions/suggestions-extension";

/** The panel's tabs; `altText` is Format at its alt text. */
export type ObjectPanel = "layers" | "format" | "altText";

const NUDGES: Record<string, [number, number]> = {
  ArrowLeft: [-1, 0],
  ArrowRight: [1, 0],
  ArrowUp: [0, -1],
  ArrowDown: [0, 1],
};

/** Give the groups among `nodes` ids of their own, so what is pasted beside
 *  what it was copied from is not one group with it. */
function $regroup(nodes: readonly LexicalNode[], ids = new Map<string, string>()): void {
  for (const node of nodes) {
    if ($isElementNode(node)) $regroup(node.getChildren(), ids);
    const group = $isObjectNode(node) ? $getFormat(node).group : null;
    if (!group) continue;
    const id = ids.get(group.id) ?? `${group.id.slice(0, 16)}-${Date.now().toString(36)}`;
    ids.set(group.id, id);
    $setFormat(node, { group: { ...group, id } });
  }
}

export const LayersExtension = defineExtension({
  name: "@initiative/layers",
  dependencies: [SuggestionsExtension],
  build: () => ({
    panel: signal<ObjectPanel | null>(null),
    /** What a slider in the panel shows on what is selected, before it is let
     *  go and kept. */
    preview: signal<Partial<Format> | null>(null),
    /** Several line up with the page, not with each other. */
    toPage: signal(false),
  }),
  register: (editor, _config, state) => {
    const { mode } = state.getDependency(SuggestionsExtension).output;
    const $onDelete = (event: KeyboardEvent) => {
      const selection = $getSelection();
      const selected = $selectedObjects();
      if (!editor.isEditable() || !$isNodeSelection(selection) || !selected.length) return false;
      event.preventDefault();
      // What else is selected goes too; a locked one stays.
      for (const node of selection.getNodes()) {
        if (!$isObjectNode(node) || !$getFormat(node).locked) node.remove();
      }
      return true;
    };
    return mergeRegister(
      editor.registerCommand(
        CLICK_COMMAND,
        (event) => editor.isEditable() && $press(editor, event),
        COMMAND_PRIORITY_LOW
      ),
      editor.registerCommand(KEY_DELETE_COMMAND, $onDelete, COMMAND_PRIORITY_LOW),
      editor.registerCommand(KEY_BACKSPACE_COMMAND, $onDelete, COMMAND_PRIORITY_LOW),
      // Ctrl or ⌘ with an arrow moves what is behind or in front of the text,
      // and with G groups it, or with Shift too takes the group apart.
      editor.registerCommand(
        KEY_DOWN_COMMAND,
        (event) => {
          if (
            !(IS_APPLE ? event.metaKey : event.ctrlKey) ||
            event.altKey ||
            !editor.isEditable() ||
            mode.peek() !== "editing"
          ) {
            return false;
          }
          const selected = $selectedObjects(true).filter($placeOf);
          if (!selected.length) return false;
          const nudge = NUDGES[event.key];
          if (nudge) {
            const step = event.shiftKey ? 10 : 1;
            $nudge(selected, nudge[0] * step, nudge[1] * step);
          } else if (event.key.toLowerCase() === "g") {
            if (event.shiftKey) $ungroup(selected);
            else if (!$isOneGroup(selected)) $group(editor, selected);
          } else {
            return false;
          }
          event.preventDefault();
          return true;
        },
        COMMAND_PRIORITY_LOW
      ),
      editor.registerCommand(
        SELECTION_INSERT_CLIPBOARD_NODES_COMMAND,
        ({ nodes }) => {
          $regroup(nodes);
          return false;
        },
        COMMAND_PRIORITY_HIGH
      )
    );
  },
});
