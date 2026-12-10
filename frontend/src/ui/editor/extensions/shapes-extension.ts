import { $wrapNodeInElement } from "@lexical/utils";
import {
  $createNodeSelection,
  $createParagraphNode,
  $insertNodes,
  $isRootOrShadowRoot,
  $setSelection,
  COMMAND_PRIORITY_EDITOR,
  createCommand,
  defineExtension,
  type LexicalCommand,
} from "lexical";

import { $createShapeNode, ShapeNode, type ShapePayload } from "@/ui/editor/nodes/shape-node";

/** Put a shape in where the caret is, and select it. */
export const INSERT_SHAPE_COMMAND: LexicalCommand<ShapePayload> =
  createCommand("INSERT_SHAPE_COMMAND");

export const ShapesExtension = defineExtension({
  name: "@initiative/shapes",
  nodes: [ShapeNode],
  register: (editor) =>
    editor.registerCommand(
      INSERT_SHAPE_COMMAND,
      (payload) => {
        const node = $createShapeNode(payload);
        $insertNodes([node]);
        if ($isRootOrShadowRoot(node.getParentOrThrow())) {
          $wrapNodeInElement(node, $createParagraphNode);
        }
        const selection = $createNodeSelection();
        selection.add(node.getKey());
        $setSelection(selection);
        return true;
      },
      COMMAND_PRIORITY_EDITOR
    ),
});
