import { type Ref, type RefObject, useEffect, useImperativeHandle, useState } from "react";

import { getCaretCoordinates } from "@/lib/caretCoordinates";
import { activeMention } from "@/lib/mentions";
import { useMarkdownBox } from "@/ui/rich-text/markdown-view";

import { MentionMenu, type MentionMenuHandle, type Typing, under } from "./MentionMenu";

interface Place {
  start: number;
  end: number;
}

/** The mention the caret is at the end of. */
const typingIn = (text: HTMLTextAreaElement, box: HTMLElement | null): Typing<Place> | null => {
  const end = text.selectionEnd;
  if (text.selectionStart !== end) return null;
  const active = activeMention(text.value.slice(0, end));
  // One already written, `@[](4)`, isn't being typed.
  if (!active || (active.user && active.query.startsWith("["))) return null;
  const start = end - active.length;
  const edge = text.getBoundingClientRect();
  const caret = getCaretCoordinates(text, start);
  return {
    active,
    place: { start, end },
    anchor:
      box &&
      under({ bottom: edge.top + caret.top + caret.height, left: edge.left + caret.left }, box),
  };
};

/** The picker over a mention being typed in the Markdown view it is in. `box`
 *  is what it is placed against, and `insert` writes where the caret is. */
export const MarkdownMentionPicker = ({
  initiativeId,
  subject,
  box,
  insert,
  ref,
}: {
  initiativeId: number;
  subject?: string | null;
  box: RefObject<HTMLElement | null>;
  insert: (markdown: string) => void;
  ref: Ref<MentionMenuHandle>;
}) => {
  const text = useMarkdownBox();
  const [typing, setTyping] = useState<Typing<Place> | null>(null);
  const close = () => setTyping(null);

  useEffect(() => {
    const field = text.current;
    if (!field) return;
    const read = () => setTyping(typingIn(field, box.current));
    // Escape closes it, so only the keys that move the caret ask again.
    const moved = (event: KeyboardEvent) => {
      if (/^(Arrow(Left|Right)|Home|End)$/.test(event.key)) read();
    };
    const left = () => setTyping(null);
    field.addEventListener("input", read);
    field.addEventListener("click", read);
    field.addEventListener("keyup", moved);
    field.addEventListener("blur", left);
    return () => {
      field.removeEventListener("input", read);
      field.removeEventListener("click", read);
      field.removeEventListener("keyup", moved);
      field.removeEventListener("blur", left);
    };
  }, [text, box]);

  useImperativeHandle(ref, () => ({ open: typing !== null, close: () => setTyping(null) }), [
    typing,
  ]);

  const put = ({ start, end }: Place, written: string) => {
    const field = text.current;
    if (!field) return;
    field.setSelectionRange(start, end);
    insert(/^\s/.test(field.value.slice(end)) ? written : `${written} `);
  };

  return (
    <MentionMenu
      typing={typing}
      onClose={close}
      put={put}
      focus={() => text.current?.focus()}
      initiativeId={initiativeId}
      subject={subject}
    />
  );
};
