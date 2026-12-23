import { $findMatchingParent, $insertNodeToNearestRoot, mergeRegister } from "@lexical/utils";
import {
  $createParagraphNode,
  $getNodeByKey,
  $getSelection,
  $isParagraphNode,
  $isRangeSelection,
  COMMAND_PRIORITY_EDITOR,
  COMMAND_PRIORITY_LOW,
  defineExtension,
  KEY_ARROW_DOWN_COMMAND,
  KEY_ARROW_LEFT_COMMAND,
  KEY_ARROW_RIGHT_COMMAND,
  KEY_ARROW_UP_COMMAND,
  type LexicalNode,
} from "lexical";

import {
  $createLayoutContainerNode,
  $isLayoutContainerNode,
  LayoutContainerNode,
} from "@/ui/editor/nodes/layout-container-node";
import {
  $createLayoutItemNode,
  $isLayoutItemNode,
  LayoutItemNode,
} from "@/ui/editor/nodes/layout-item-node";
import { INSERT_LAYOUT_COMMAND, UPDATE_LAYOUT_COMMAND } from "@/ui/editor/plugins/layout-plugin";

function getItemsCountFromTemplate(template: string): number {
  return template.trim().split(/\s+/).length;
}

const $isBlank = (node: LexicalNode) => $isParagraphNode(node) && node.isEmpty();

/** Take the text out of its columns, one column's after another's. */
export function $removeColumns(container: LayoutContainerNode) {
  const blocks = container
    .getChildren()
    .filter($isLayoutItemNode)
    .flatMap((item) => item.getChildren());
  const written = blocks.filter((block) => !$isBlank(block));
  for (const block of written.length > 0 ? written : blocks.slice(0, 1)) {
    container.insertBefore(block);
  }
  container.remove();
}

const $onEscape = (before: boolean) => {
  const selection = $getSelection();
  if ($isRangeSelection(selection) && selection.isCollapsed() && selection.anchor.offset === 0) {
    const container = $findMatchingParent(selection.anchor.getNode(), $isLayoutContainerNode);

    if ($isLayoutContainerNode(container)) {
      const parent = container.getParent();
      const child = parent && (before ? parent.getFirstChild() : parent?.getLastChild());
      const descendant = before
        ? container.getFirstDescendant()?.getKey()
        : container.getLastDescendant()?.getKey();

      if (parent !== null && child === container && selection.anchor.key === descendant) {
        if (before) {
          container.insertBefore($createParagraphNode());
        } else {
          container.insertAfter($createParagraphNode());
        }
      }
    }
  }

  return false;
};

export const LayoutExtension = defineExtension({
  name: "@initiative/layout",
  nodes: [LayoutContainerNode, LayoutItemNode],
  register: (editor) =>
    mergeRegister(
      editor.registerCommand(KEY_ARROW_DOWN_COMMAND, () => $onEscape(false), COMMAND_PRIORITY_LOW),
      editor.registerCommand(KEY_ARROW_RIGHT_COMMAND, () => $onEscape(false), COMMAND_PRIORITY_LOW),
      editor.registerCommand(KEY_ARROW_UP_COMMAND, () => $onEscape(true), COMMAND_PRIORITY_LOW),
      editor.registerCommand(KEY_ARROW_LEFT_COMMAND, () => $onEscape(true), COMMAND_PRIORITY_LOW),
      editor.registerCommand(
        INSERT_LAYOUT_COMMAND,
        (template) => {
          editor.update(() => {
            const container = $createLayoutContainerNode(template);
            const itemsCount = getItemsCountFromTemplate(template);

            for (let i = 0; i < itemsCount; i++) {
              container.append($createLayoutItemNode().append($createParagraphNode()));
            }

            $insertNodeToNearestRoot(container);
            container.selectStart();
          });
          return true;
        },
        COMMAND_PRIORITY_EDITOR
      ),
      editor.registerCommand(
        UPDATE_LAYOUT_COMMAND,
        ({ template, nodeKey }) => {
          editor.update(() => {
            const container = $getNodeByKey(nodeKey);

            if (!$isLayoutContainerNode(container)) {
              return;
            }

            const itemsCount = getItemsCountFromTemplate(template);
            const prevItemsCount = getItemsCountFromTemplate(container.getTemplateColumns());

            if (itemsCount > prevItemsCount) {
              for (let i = prevItemsCount; i < itemsCount; i++) {
                container.append($createLayoutItemNode().append($createParagraphNode()));
              }
            } else if (itemsCount < prevItemsCount) {
              // What the columns taken away hold goes in the last one kept.
              const [last, ...dropped] = container
                .getChildren()
                .slice(itemsCount - 1)
                .filter($isLayoutItemNode);
              for (const item of dropped) {
                last.append(...item.getChildren().filter((child) => !$isBlank(child)));
                item.remove();
              }
            }

            container.setTemplateColumns(template);
          });
          return true;
        },
        COMMAND_PRIORITY_EDITOR
      ),
      editor.registerNodeTransform(LayoutItemNode, (node) => {
        const parent = node.getParent();
        if (!$isLayoutContainerNode(parent)) {
          const children = node.getChildren();
          for (const child of children) {
            node.insertBefore(child);
          }
          node.remove();
        }
      }),
      editor.registerNodeTransform(LayoutContainerNode, (node) => {
        const children = node.getChildren();
        if (!children.every($isLayoutItemNode)) {
          for (const child of children) {
            node.insertBefore(child);
          }
          node.remove();
        }
      })
    ),
});
