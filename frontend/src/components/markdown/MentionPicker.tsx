import { $isCodeNode } from "@lexical/code";
import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { createDOMRange } from "@lexical/selection";
import { mergeRegister } from "@lexical/utils";
import {
  $createTextNode,
  $getNodeByKey,
  $getSelection,
  $insertNodes,
  $isRangeSelection,
  $isTextNode,
  BLUR_COMMAND,
  COMMAND_PRIORITY_LOW,
  type NodeKey,
} from "lexical";
import { type Ref, type RefObject, useEffect, useImperativeHandle, useState } from "react";

import { type ActiveMention, activeMention } from "@/lib/mentions";

import { MentionMenu, type MentionMenuHandle, type Typing, under } from "./MentionMenu";
import { $createMentionNode } from "./mentionNode";

export interface MentionPickerHandle extends MentionMenuHandle {
  /** Write a bare trigger where the caret is, which opens it. */
  ask: (trigger: string) => void;
}

/** Where a mention is being typed. */
interface Place {
  key: NodeKey;
  start: number;
  end: number;
}

/** The mention the caret is at the end of. */
const $typing = (): { active: ActiveMention; place: Place } | null => {
  const selection = $getSelection();
  if (!$isRangeSelection(selection) || !selection.isCollapsed()) return null;
  const node = selection.anchor.getNode();
  if (!$isTextNode(node) || node.hasFormat("code") || $isCodeNode(node.getParent())) return null;
  const end = selection.anchor.offset;
  const before = node.getPreviousSibling();
  const last = $isTextNode(before) ? before.getTextContent().slice(-1) : "";
  const active = activeMention(last + node.getTextContent().slice(0, end));
  if (!active || active.length > end) return null;
  return { active, place: { key: node.getKey(), start: end - active.length, end } };
};

/**
 * The picker over a mention being typed in the editor it is in. While it is
 * open it owns the keyboard. `box` is what it is placed against.
 */
export const MentionPicker = ({
  initiativeId,
  subject,
  box,
  ref,
}: {
  initiativeId: number;
  subject?: string | null;
  box: RefObject<HTMLElement | null>;
  ref: Ref<MentionPickerHandle>;
}) => {
  const [editor] = useLexicalComposerContext();
  const [typing, setTyping] = useState<Typing<Place> | null>(null);

  useEffect(
    () =>
      mergeRegister(
        editor.registerUpdateListener(({ editorState }) => {
          const root = editor.getRootElement();
          const found =
            editor.isEditable() && root?.contains(document.activeElement)
              ? editorState.read($typing)
              : null;
          if (!found) {
            setTyping(null);
            return;
          }
          const anchor = editorState.read(() => {
            const node = $getNodeByKey(found.place.key);
            const range =
              node && createDOMRange(editor, node, found.place.start, node, found.place.end);
            return range && box.current ? under(range.getBoundingClientRect(), box.current) : null;
          });
          setTyping({ ...found, anchor });
        }),
        editor.registerCommand(
          BLUR_COMMAND,
          () => {
            setTyping(null);
            return false;
          },
          COMMAND_PRIORITY_LOW
        )
      ),
    [editor, box]
  );

  useImperativeHandle(
    ref,
    () => ({
      open: typing !== null,
      close: () => setTyping(null),
      ask: (trigger) =>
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
              // It only counts at a word boundary.
              selection.insertText(/[^\s([{]$/.test(before) ? ` ${trigger}` : trigger);
            }),
          { defaultSelection: "rootEnd" }
        ),
    }),
    [editor, typing]
  );

  /** Put a mention in `place`, and the caret after it. */
  const put = ({ key, start, end }: Place, written: string) => {
    editor.update(() => {
      const node = $getNodeByKey(key);
      if ($isTextNode(node)) node.select(start, Math.min(end, node.getTextContentSize()));
      const after = $isTextNode(node) ? node.getTextContent().slice(end) : "";
      const spaced = /^\s/.test(after);
      $insertNodes([$createMentionNode(written), ...(spaced ? [] : [$createTextNode(" ")])]);
    });
    editor.focus();
  };

  return (
    <MentionMenu
      typing={typing}
      onClose={() => setTyping(null)}
      put={put}
      focus={() => editor.focus()}
      initiativeId={initiativeId}
      subject={subject}
    />
  );
};
