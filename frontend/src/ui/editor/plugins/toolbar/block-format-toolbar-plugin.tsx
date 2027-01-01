import { $isListNode, ListNode } from "@lexical/list";
import { $isHeadingNode } from "@lexical/rich-text";
import { $findMatchingParent, $getNearestNodeOfType } from "@lexical/utils";
import { $isRangeSelection, $isRootOrShadowRoot, type BaseSelection } from "lexical";

import { useToolbarContext } from "@/ui/editor/context/toolbar-context";
import { useUpdateToolbarHandler } from "@/ui/editor/editor-hooks/use-update-toolbar";
import { useBlockTypeToBlockName } from "@/ui/editor/plugins/toolbar/block-format/block-format-data";
import {
  BLOCK_FORMAT_ORDER,
  useBlockFormatActions,
} from "@/ui/editor/plugins/toolbar/toolbar-actions";
import { TextStyleSelect } from "@/ui/text-style-select";

/** Reports the block type the caret is in, so the toolbar reflects the body. */
export function useTrackBlockType() {
  const blockTypeToBlockName = useBlockTypeToBlockName();
  const { activeEditor, setBlockType } = useToolbarContext();

  function $updateToolbar(selection: BaseSelection) {
    if (!$isRangeSelection(selection)) return;

    const anchorNode = selection.anchor.getNode();
    let element =
      anchorNode.getKey() === "root"
        ? anchorNode
        : $findMatchingParent(anchorNode, (e) => {
            const parent = e.getParent();
            return parent !== null && $isRootOrShadowRoot(parent);
          });

    if (element === null) {
      element = anchorNode.getTopLevelElementOrThrow();
    }

    const elementDOM = activeEditor.getElementByKey(element.getKey());
    if (elementDOM === null) return;

    if ($isListNode(element)) {
      const parentList = $getNearestNodeOfType<ListNode>(anchorNode, ListNode);
      setBlockType(parentList ? parentList.getListType() : element.getListType());
      return;
    }

    const type = $isHeadingNode(element) ? element.getTag() : element.getType();
    if (type in blockTypeToBlockName) setBlockType(type);
  }

  useUpdateToolbarHandler($updateToolbar);
}

/** The text style picker: whether the caret's block is Normal text, a Title,
 *  a Subtitle, a heading, a quote or code. */
export function BlockFormatDropDown() {
  const { blockType } = useToolbarContext();
  const actions = useBlockFormatActions(BLOCK_FORMAT_ORDER);

  useTrackBlockType();

  return (
    <TextStyleSelect
      value={blockType}
      styles={BLOCK_FORMAT_ORDER}
      onPick={(style) => actions.find((action) => action.id === style)?.run()}
    />
  );
}
