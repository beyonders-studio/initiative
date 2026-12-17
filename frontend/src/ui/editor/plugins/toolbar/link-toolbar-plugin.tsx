import { $isLinkNode } from "@lexical/link";
import {
  $isRangeSelection,
  type BaseSelection,
  COMMAND_PRIORITY_NORMAL,
  KEY_MODIFIER_COMMAND,
} from "lexical";
import { LinkIcon } from "lucide-react";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { useToolbarContext } from "@/ui/editor/context/toolbar-context";
import { useUpdateToolbarHandler } from "@/ui/editor/editor-hooks/use-update-toolbar";
import { useToggleLink, withShortcut } from "@/ui/editor/plugins/toolbar/toolbar-actions";
import { getSelectedNode } from "@/ui/editor/utils/get-selected-node";
import { Toggle } from "@/ui/toggle";

/** Ctrl+K, which links the selection or unlinks it, where `on`. */
export function useLinkShortcut(setIsLinkEditMode: (value: boolean) => void, on = true) {
  const { activeEditor } = useToolbarContext();
  const toggleLink = useToggleLink(setIsLinkEditMode);

  useEffect(() => {
    if (!on) return;
    return activeEditor.registerCommand(
      KEY_MODIFIER_COMMAND,
      (payload: KeyboardEvent) => {
        const { code, ctrlKey, metaKey } = payload;
        if (code !== "KeyK" || !(ctrlKey || metaKey)) return false;
        payload.preventDefault();
        toggleLink();
        return true;
      },
      COMMAND_PRIORITY_NORMAL
    );
  }, [activeEditor, toggleLink, on]);
}

export function LinkToolbarPlugin({
  setIsLinkEditMode,
}: {
  setIsLinkEditMode: (isEditMode: boolean) => void;
}) {
  const { t } = useTranslation("editor");
  const [isLink, setIsLink] = useState(false);
  const toggleLink = useToggleLink(setIsLinkEditMode);
  useLinkShortcut(setIsLinkEditMode);

  const $updateToolbar = (selection: BaseSelection) => {
    if ($isRangeSelection(selection)) {
      const node = getSelectedNode(selection);
      setIsLink($isLinkNode(node.getParent()) || $isLinkNode(node));
    }
  };

  useUpdateToolbarHandler($updateToolbar);

  return (
    <Toggle
      size="sm"
      pressed={isLink}
      aria-label={t("insertLink")}
      title={withShortcut(t("insertLink"), "K")}
      onClick={toggleLink}
    >
      <LinkIcon className="h-4 w-4" />
    </Toggle>
  );
}
