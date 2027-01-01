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
  useRef,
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
import { $isMarkdownNode } from "@/ui/rich-text/source";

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

interface Typing {
  active: ActiveMention;
  place: Place;
  /** Whether it is the text's Markdown it is typed in. */
  raw: boolean;
}

/** The mention the caret is at the end of. */
const $typing = (): Typing | null => {
  const selection = $getSelection();
  if (!$isRangeSelection(selection) || !selection.isCollapsed()) return null;
  const node = selection.anchor.getNode();
  if (!$isTextNode(node) || node.hasFormat("code")) return null;
  const raw = $isMarkdownNode(node.getParent());
  if ($isCodeNode(node.getParent()) && !raw) return null;
  const end = selection.anchor.offset;
  const before = node.getPreviousSibling();
  const last = $isTextNode(before) ? before.getTextContent().slice(-1) : "";
  const active = activeMention(last + node.getTextContent().slice(0, end));
  if (!active || active.length > end) return null;
  // One already written, `@[Ada](4)`, isn't being typed.
  if (raw && active.user && active.query.startsWith("[")) return null;
  return { active, raw, place: { key: node.getKey(), start: end - active.length, end } };
};

/** Under `word` in `box`, and not past its side. */
const under = (word: DOMRect, box: HTMLElement) => {
  const edge = box.getBoundingClientRect();
  const room = Math.max(0, edge.width - POPOVER_WIDTH);
  return {
    top: word.bottom - edge.top + 4,
    left: Math.min(Math.max(0, word.left - edge.left), room),
  };
};

/**
 * The picker over a mention being typed in the editor it is in, in its text or
 * its Markdown, and the dialog that makes a thing not there yet. While it is
 * open it owns the keyboard. `box` is what it is placed against.
 */
export const MentionPicker = ({
  initiativeId,
  subject,
  box,
  suggests,
  onName,
  ref,
}: {
  initiativeId: number;
  subject?: string | null;
  box: RefObject<HTMLElement | null>;
  /** Whether typing in the Markdown opens it, where `@` may be only that. A
   *  button that asks for it always does. */
  suggests: boolean;
  /** Somebody was written into the Markdown by this name. */
  onName: (userId: number, name: string) => void;
  ref: Ref<MentionPickerHandle>;
}) => {
  const [editor] = useLexicalComposerContext();
  const [typing, setTyping] = useState<
    (Typing & { anchor: { top: number; left: number } | null }) | null
  >(null);
  // A name `[[` could not find, and where it was asked for: the made thing
  // goes there, so making it never costs the writer their place.
  const [creating, setCreating] = useState<{ name: string; place: Place } | null>(null);
  const asked = useRef(false);

  useEffect(
    () =>
      mergeRegister(
        editor.registerUpdateListener(({ editorState }) => {
          const root = editor.getRootElement();
          const found =
            editor.isEditable() && root?.contains(document.activeElement)
              ? editorState.read($typing)
              : null;
          if (!found) asked.current = false;
          if (!found || (found.raw && !suggests && !asked.current)) {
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
    [editor, box, suggests]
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
              asked.current = true;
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
      if ($isMarkdownNode(node?.getParent())) {
        $getSelection()?.insertText(spaced ? written : `${written} `);
        return;
      }
      $insertNodes([$createMentionNode(written), ...(spaced ? [] : [$createTextNode(" ")])]);
    });
    editor.focus();
  };

  const choose = (choice: MentionChoice) => {
    if (!typing) return;
    const { place, raw } = typing;
    setTyping(null);
    // Making something needs a dialog, which says which tools this initiative
    // has and which the writer may add.
    if (!choice.user && "create" in choice) {
      setCreating({ name: choice.create, place });
      return;
    }
    if (!choice.user) {
      const { entity_type, title, entity_id } = choice.suggestion;
      put(place, entityMentionSyntax(entity_type as SearchEntityType, title, entity_id));
      return;
    }
    // Stored without a name, which is only ever read: as Markdown is, here.
    if (raw) onName(choice.id, choice.label);
    put(place, userMentionSyntax(raw ? choice.label : "", choice.id));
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
          onClose={() => setTyping(null)}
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
