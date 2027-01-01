import { $getSelection, $isRangeSelection, $isTextNode, type LexicalEditor } from "lexical";
import { AtSign, Brackets, Hash } from "lucide-react";
import { useTranslation } from "react-i18next";

import { ENTITY_TRIGGER, LINK_TRIGGER_OPEN, USER_TRIGGER } from "@/lib/mentions";

/** The editors whose picker was asked for from a button, until what it was
 *  asked with is gone. */
export const askedFor = new WeakSet<LexicalEditor>();

/** Write a bare trigger where the caret is in `editor`, which opens the picker
 *  there. */
export const askForMention = (editor: LexicalEditor, trigger: string) =>
  editor.focus(
    () =>
      editor.update(() => {
        const selection = $getSelection();
        if (!$isRangeSelection(selection)) return;
        const anchor = selection.isBackward() ? selection.focus : selection.anchor;
        const node = anchor.getNode();
        const before = $isTextNode(node)
          ? node.getTextContent().slice(0, anchor.offset) ||
            (node.getPreviousSibling()?.getTextContent() ?? "")
          : "";
        askedFor.add(editor);
        // It only counts at a word boundary.
        selection.insertText(/[^\s([{]$/.test(before) ? ` ${trigger}` : trigger);
      }),
    { defaultSelection: "rootEnd" }
  );

/** The pickers a menu offers: each with the trigger that opens it. */
export const useMentionPickers = () => {
  const { t } = useTranslation("comments");
  return [
    { id: "mention-user", trigger: USER_TRIGGER, label: t("insertUserMention"), Icon: AtSign },
    { id: "mention-entity", trigger: ENTITY_TRIGGER, label: t("insertEntityMention"), Icon: Hash },
    { id: "mention-tool", trigger: LINK_TRIGGER_OPEN, label: t("insertToolLink"), Icon: Brackets },
  ];
};
