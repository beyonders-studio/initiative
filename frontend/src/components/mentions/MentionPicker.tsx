import { $isCodeNode } from "@lexical/code";
import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { createDOMRange } from "@lexical/selection";
import { mergeRegister } from "@lexical/utils";
import {
  $getNodeByKey,
  $getSelection,
  $isElementNode,
  $isRangeSelection,
  $isTextNode,
  $setSelection,
  BLUR_COMMAND,
  COMMAND_PRIORITY_LOW,
  type EditorState,
  FOCUS_COMMAND,
  type LexicalNode,
  type NodeKey,
} from "lexical";
import {
  type Ref,
  type RefObject,
  Suspense,
  useCallback,
  useEffect,
  useImperativeHandle,
  useState,
} from "react";

import {
  type MentionAnchor,
  type MentionChoice,
  MentionPopover,
} from "@/components/mentions/MentionPopover";
import { askedFor, askForMention } from "@/components/mentions/pickers";
import { CreateReferencedThingDialog } from "@/components/references/CreateReferencedThingDialog";
import { type ActiveMention, activeMention } from "@/lib/mentions";
import { $readSource, $selectSource } from "@/ui/markdown/source";

// The popover's width (w-64), to keep it within the box, and about the most
// height it takes, to know when it fits under the word.
const POPOVER_WIDTH = 256;
const POPOVER_HEIGHT = 200;

export interface MentionPickerHandle {
  /** Whether it is open, and has the keyboard. */
  open: boolean;
  close: () => void;
  /** Write a bare trigger where the caret is, which opens it. */
  ask: (trigger: string) => void;
}

/** Who or what was picked. */
export type Mention =
  | { user: true; id: number; name: string }
  | { user: false; type: string; id: number; name: string };

/** How a mention was asked for. */
export interface MentionPlace {
  /** In the text's Markdown, to be written as Markdown. */
  raw: boolean;
  /** With `![[`: the thing in full, not a link to it. */
  embed: boolean;
  /** A space follows it already. */
  spaced: boolean;
}

/** A mention being typed, and what it takes up: from `start` to `end` of the
 *  text node `key`, or in Markdown, of the block that holds it. */
interface Typing {
  active: ActiveMention;
  raw: boolean;
  key: NodeKey;
  start: number;
  end: number;
}

interface Reads {
  /** Whether a code block is the text's own Markdown. */
  $isSource: (block: LexicalNode) => boolean;
  /** Whether `![[` asks for an embed. */
  embeds: boolean;
  /** Whether `#` is offered. */
  things: boolean;
}

// One already written in the Markdown: `@[Ada](4)`, `[[task:12|Roll call]]`.
const WRITTEN = /^(?:\[|[a-z_][\w.]*:\d)/;
// The rest of a `[[name]]` the caret is in the middle of.
const CLOSING = /^([^[\]\n]{0,75})\]\]/;

/** The mention the caret is at the end of, and the word it is drawn as. */
const $typing = ({ $isSource, embeds, things }: Reads) => {
  const selection = $getSelection();
  if (!$isRangeSelection(selection) || !selection.isCollapsed()) return null;
  const node = selection.anchor.getNode();
  if (!$isTextNode(node) || node.hasFormat("code")) return null;
  const { offset } = selection.anchor;
  const block = node.getParent();
  const source = $isCodeNode(block) ? block : null;
  if (source && !$isSource(source)) return null;
  // Colored as code is, a word of the Markdown can be in several nodes.
  const { value: text, start: caret } = (source && $readSource(source)) ?? {
    value: node.getTextContent(),
    start: offset,
  };
  const previous = source ? null : node.getPreviousSibling();
  const last = $isTextNode(previous) ? previous.getTextContent().slice(-1) : "";
  const line = last + text.slice(text.lastIndexOf("\n", caret - 1) + 1, caret);
  let active = activeMention(line, true);
  if (!active || active.length > caret) return null;
  if (source && WRITTEN.test(active.query)) return null;
  if (!things && !active.user && !active.canCreate) return null;
  let start = caret - active.length;
  let end = caret;
  if (active.canCreate) {
    const closing = CLOSING.exec(text.slice(caret));
    if (closing) {
      active = { ...active, query: active.query + closing[1] };
      end += closing[0].length;
    }
    if (embeds && start > 0 && /(?:^|\s)!$/.test(line.slice(0, start - caret))) {
      active = { ...active, embed: true };
      start -= 1;
    }
  }
  const typing: Typing = {
    active,
    raw: source !== null,
    key: (source ?? node).getKey(),
    start,
    end,
  };
  return { typing, word: { node, from: Math.max(0, offset - (caret - start)), to: offset } };
};

/** What of the page `box` can be seen in: the screen, less what scrolls or
 *  cuts off around it. */
const seenIn = (box: HTMLElement) => {
  let [top, bottom] = [0, window.innerHeight];
  for (let around = box.parentElement; around; around = around.parentElement) {
    if (around === document.body) break;
    if (getComputedStyle(around).overflowY === "visible") continue;
    const edge = around.getBoundingClientRect();
    top = Math.max(top, edge.top);
    bottom = Math.min(bottom, edge.bottom);
  }
  return { top, bottom };
};

/** Under `word` in `box`, or over it where there is more room, and not past
 *  its side. */
const beside = (word: DOMRect, box: HTMLElement): MentionAnchor => {
  const edge = box.getBoundingClientRect();
  const room = Math.max(0, edge.width - POPOVER_WIDTH);
  const left = Math.min(Math.max(0, word.left - edge.left), room);
  const seen = seenIn(box);
  const below = seen.bottom - word.bottom;
  return below < POPOVER_HEIGHT && word.top - seen.top > below
    ? { bottom: edge.bottom - word.top + 4, left }
    : { top: word.bottom - edge.top + 4, left };
};

const never = () => false;

/**
 * The picker over a mention being typed in the editor it is in, a comment or a
 * document, in its text or its Markdown, and the dialog that makes a thing not
 * there yet. `@` is for a person, `#` for anything and `[[` for a tool. While
 * it is open it owns the keyboard.
 *
 * What a mention is in the text is its editor's: `$write` puts one in place of
 * the selection, which is what was typed.
 */
export const MentionPicker = ({
  initiativeId,
  subject,
  box,
  $write,
  $isSource = never,
  suggests = true,
  embeds = false,
  things = true,
  ref,
}: {
  initiativeId: number;
  /** The thing being written in, as a reference (`file:12`). Never offered: a
   *  thing does not point at itself. */
  subject?: string | null;
  /** What it is placed against. */
  box: RefObject<HTMLElement | null>;
  $write: (mention: Mention, place: MentionPlace) => void;
  /** Whether typing in the Markdown opens it, where `@` may be only that. A
   *  button that asks for it always does. */
  suggests?: boolean;
  ref?: Ref<MentionPickerHandle>;
} & Partial<Reads>) => {
  const [editor] = useLexicalComposerContext();
  const [typing, setTyping] = useState<(Typing & { anchor: MentionAnchor | null }) | null>(null);
  // Whether the list is out of the way: a mention is typed, and none is picked.
  const [away, setAway] = useState(false);
  // A name `[[` could not find, and where it was asked for: the made thing
  // goes there, so making it never costs the writer their place.
  const [creating, setCreating] = useState<{ name: string; typed: Typing } | null>(null);

  const close = useCallback(() => {
    askedFor.delete(editor);
    setTyping(null);
  }, [editor]);

  useEffect(() => {
    /** Open or close it, and say whether a mention is being typed. */
    const look = (editorState: EditorState, focused: boolean) => {
      const found = editor.isEditable()
        ? editorState.read(() => $typing({ $isSource, embeds, things }))
        : null;
      if (!found || !focused || (found.typing.raw && !suggests && !askedFor.has(editor))) {
        setTyping(null);
        return found !== null;
      }
      const { node, from, to } = found.word;
      const range = editorState.read(() => createDOMRange(editor, node, from, node, to));
      setTyping({
        ...found.typing,
        anchor: range && box.current ? beside(range.getBoundingClientRect(), box.current) : null,
      });
      return true;
    };
    return mergeRegister(
      editor.registerUpdateListener(({ editorState }) => {
        const focused = editor.getRootElement()?.contains(document.activeElement) ?? false;
        // Gone once what it was asked with is.
        if (!look(editorState, focused)) askedFor.delete(editor);
      }),
      // Asked for from a menu, which has the focus until it closes.
      editor.registerCommand(
        FOCUS_COMMAND,
        () => {
          if (askedFor.has(editor) && look(editor.getEditorState(), true)) {
            // The page's own caret may have been left anywhere meanwhile.
            editor.update(() => $setSelection($getSelection()?.clone() ?? null));
          }
          return false;
        },
        COMMAND_PRIORITY_LOW
      ),
      editor.registerCommand(
        BLUR_COMMAND,
        () => {
          setTyping(null);
          return false;
        },
        COMMAND_PRIORITY_LOW
      )
    );
  }, [editor, box, suggests, $isSource, embeds, things]);

  useImperativeHandle(
    ref,
    () => ({
      open: typing !== null && !away,
      close,
      ask: (trigger) => askForMention(editor, trigger),
    }),
    [editor, typing, away, close]
  );

  /** Put a mention in place of what was typed, and the caret after it. */
  const put = ({ active, raw, key, start, end }: Typing, mention: Mention) => {
    editor.update(() => {
      const node = $getNodeByKey(key);
      const text = node?.getTextContent() ?? "";
      const last = Math.min(end, text.length);
      if ($isTextNode(node)) node.select(start, last);
      else if ($isElementNode(node)) $selectSource(node, start, last);
      $write(mention, {
        raw,
        embed: active.embed ?? false,
        spaced: /^\s/.test(text.slice(end)),
      });
    });
    editor.focus();
  };

  const choose = (choice: MentionChoice) => {
    if (!typing) return;
    setTyping(null);
    if (choice.user) {
      put(typing, { user: true, id: choice.id, name: choice.label });
    } else if ("create" in choice) {
      // Making something needs a dialog, which says which tools this
      // initiative has and which the writer may add.
      setCreating({ name: choice.create, typed: typing });
    } else {
      const { entity_type, entity_id, title } = choice.suggestion;
      put(typing, { user: false, type: entity_type, id: entity_id, name: title });
    }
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
          field={editor.getRootElement()}
          onSelect={choose}
          onClose={close}
          onAway={setAway}
        />
      )}
      {creating && (
        <CreateReferencedThingDialog
          name={creating.name}
          initiativeId={initiativeId}
          onCreated={(made) => {
            setCreating(null);
            put(creating.typed, {
              user: false,
              type: made.entityType,
              id: made.entityId,
              name: made.name,
            });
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
