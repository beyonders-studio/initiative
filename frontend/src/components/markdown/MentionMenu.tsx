import { Suspense, useState } from "react";

import type { SearchEntityType } from "@/api/generated/initiativeAPI.schemas";
import { type MentionChoice, MentionPopover } from "@/components/comments/MentionPopover";
import { CreateReferencedThingDialog } from "@/components/references/CreateReferencedThingDialog";
import { type ActiveMention, entityMentionSyntax, userMentionSyntax } from "@/lib/mentions";

// Matches the popover's width (w-64), to keep it within the box.
const POPOVER_WIDTH = 256;

export interface MentionMenuHandle {
  /** Whether it is open, and has the keyboard. */
  open: boolean;
  close: () => void;
}

/** A mention being typed, and where: `Place` is the editor's own. */
export interface Typing<Place> {
  active: ActiveMention;
  place: Place;
  anchor: { top: number; left: number } | null;
}

/** Under `word` in `box`, and not past its side. */
export const under = (word: { bottom: number; left: number }, box: HTMLElement) => {
  const edge = box.getBoundingClientRect();
  const room = Math.max(0, edge.width - POPOVER_WIDTH);
  return {
    top: word.bottom - edge.top + 4,
    left: Math.min(Math.max(0, word.left - edge.left), room),
  };
};

/**
 * What a mention being typed could be, and the dialog that makes a thing not
 * there yet. While it is open it owns the keyboard.
 */
export const MentionMenu = <Place,>({
  typing,
  onClose,
  put,
  focus,
  initiativeId,
  subject,
}: {
  typing: Typing<Place> | null;
  onClose: () => void;
  /** Write a mention in a place, with the caret after it. */
  put: (place: Place, written: string) => void;
  /** Go back to the text. */
  focus: () => void;
  initiativeId: number;
  subject?: string | null;
}) => {
  // A name `[[` could not find, and where it was asked for: the made thing
  // goes there, so making it never costs the writer their place.
  const [creating, setCreating] = useState<{ name: string; place: Place } | null>(null);

  const choose = (choice: MentionChoice) => {
    if (!typing) return;
    const { place } = typing;
    onClose();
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
          onClose={onClose}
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
            focus();
          }}
        />
      )}
    </Suspense>
  );
};
