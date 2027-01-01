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
import {
  type Ref,
  type RefObject,
  Suspense,
  useEffect,
  useImperativeHandle,
  useState,
} from "react";

import type { SearchEntityType } from "@/api/generated/initiativeAPI.schemas";
import { type MentionChoice, MentionPopover } from "@/components/comments/MentionPopover";
import { CreateReferencedThingDialog } from "@/components/references/CreateReferencedThingDialog";
import {
  type ActiveMention,
  activeMention,
  entityMentionSyntax,
  userMentionSyntax,
} from "@/lib/mentions";

import { $createMentionNode } from "./mentionNode";

// Matches the popover's width (w-64), to keep it within the box.
const POPOVER_WIDTH = 256;

export interface MentionPickerHandle {
  /** Whether it is open, and has the keyboard. */
  open: boolean;
  close: () => void;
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
  const [typing, setTyping] = useState<{
    active: ActiveMention;
    place: Place;
    anchor: { top: number; left: number } | null;
  } | null>(null);
  // A name `[[` could not find, and where it was asked for: the made thing
  // goes there, so making it never costs the writer their place.
  const [creating, setCreating] = useState<{ name: string; place: Place } | null>(null);
  const close = () => setTyping(null);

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
            const edge = box.current?.getBoundingClientRect();
            if (!range || !edge) return null;
            const word = range.getBoundingClientRect();
            const room = Math.max(0, edge.width - POPOVER_WIDTH);
            return {
              top: word.bottom - edge.top + 4,
              left: Math.min(Math.max(0, word.left - edge.left), room),
            };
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

  const choose = (choice: MentionChoice) => {
    if (!typing) return;
    const { place } = typing;
    close();
    // Making something needs a dialog, which says which tools this initiative
    // has and which the writer may add.
    if (!choice.user && "create" in choice) {
      setCreating({ name: choice.create, place });
      return;
    }
    put(
      place,
      choice.user
        ? // Stored without a name, which is only ever read.
          userMentionSyntax("", choice.id)
        : entityMentionSyntax(
            choice.suggestion.entity_type as SearchEntityType,
            choice.suggestion.title,
            choice.suggestion.entity_id
          )
    );
  };

  return (
    // What these wait for (their words, say) doesn't take the text away.
    <Suspense fallback={null}>
      {typing && (
        <MentionPopover
          active={typing.active}
          initiativeId={initiativeId}
          subject={subject}
          anchor={typing.anchor}
          onSelect={choose}
          onClose={close}
        />
      )}
      {creating && (
        <CreateReferencedThingDialog
          name={creating.name}
          initiativeId={initiativeId}
          onCreated={(made) => {
            setCreating(null);
            put(creating.place, entityMentionSyntax(made.entityType, made.name, made.entityId));
          }}
          onClose={() => {
            setCreating(null);
            editor.focus();
          }}
        />
      )}
    </Suspense>
  );
};
