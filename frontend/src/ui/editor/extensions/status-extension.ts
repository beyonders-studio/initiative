import {
  $insertNodes,
  COMMAND_PRIORITY_EDITOR,
  createCommand,
  defineExtension,
  type LexicalCommand,
} from "lexical";

import { $createStatusNode, type StatusColor, StatusNode } from "@/ui/editor/nodes/status-node";

/** Insert a status at the caret. One with no word opens to be written at once. */
export const INSERT_STATUS_COMMAND: LexicalCommand<
  { text: string; color: StatusColor } | undefined
> = createCommand("INSERT_STATUS_COMMAND");

export const StatusExtension = defineExtension({
  name: "@initiative/status",
  nodes: [StatusNode],
  register: (editor) =>
    editor.registerCommand(
      INSERT_STATUS_COMMAND,
      (status) => {
        $insertNodes([$createStatusNode(status?.text, status?.color)]);
        return true;
      },
      COMMAND_PRIORITY_EDITOR
    ),
});
