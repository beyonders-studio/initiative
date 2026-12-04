import { $isListNode, ListNode } from "@lexical/list";
import { $isHeadingNode } from "@lexical/rich-text";
import { $findMatchingParent, $getNearestNodeOfType } from "@lexical/utils";
import { $isRangeSelection, $isRootOrShadowRoot, type BaseSelection } from "lexical";
import { useTranslation } from "react-i18next";

import { useToolbarContext } from "@/ui/editor/context/toolbar-context";
import { useUpdateToolbarHandler } from "@/ui/editor/editor-hooks/use-update-toolbar";
import { useBlockTypeToBlockName } from "@/ui/editor/plugins/toolbar/block-format/block-format-data";
import {
  BLOCK_FORMAT_ORDER,
  TOOLBAR_SELECT,
  useBlockFormatActions,
} from "@/ui/editor/plugins/toolbar/toolbar-actions";
import { Select, SelectContent, SelectItem, SelectTrigger } from "@/ui/select";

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
 *  a Subtitle, a heading, a quote or code. In a list it reads as Normal text,
 *  the list's own button being the one pressed. */
export function BlockFormatDropDown() {
  const { t } = useTranslation("editor");
  const names = useBlockTypeToBlockName();
  const { blockType } = useToolbarContext();
  const actions = useBlockFormatActions(BLOCK_FORMAT_ORDER);
  const style = actions.some((action) => action.id === blockType) ? blockType : "";

  useTrackBlockType();

  return (
    <Select value={style} onValueChange={(id) => actions.find((action) => action.id === id)?.run()}>
      <SelectTrigger className={`${TOOLBAR_SELECT} w-32`} aria-label={t("textStyle")}>
        <span className="truncate">{names[style || "paragraph"].label}</span>
      </SelectTrigger>
      <SelectContent>
        {actions.map((action) => (
          <SelectItem key={action.id} value={action.id}>
            <div className="flex items-center gap-2 font-normal">
              {action.icon}
              {action.label}
            </div>
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}
