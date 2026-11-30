/**
 * The builder's draft: the sections being edited, held here and saved whole
 * on a pause, as the dashboard canvas saves its layout.
 *
 * What is on screen is this copy from the first edit on. The server's answer
 * is not put back over it, because a save trims what it is sent and a person
 * still typing would lose the space they just typed. Saves go one at a time,
 * in order, so an older draft never lands after a newer one; a pending one is
 * sent when the builder closes, and `flush` waits for all of them, which
 * Publish does before it numbers the draft, and publishes only once every
 * change is saved.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { useSaveFormDraft } from "@/hooks/useForms";
import { type DraftSection, draftPayload, draftProblem } from "@/lib/forms";

/** Long enough that typing a question is one save, short enough that it
 *  feels saved as it is written. */
export const SAVE_DEBOUNCE_MS = 800;

/** Where the draft stands: as saved, changed and waiting, on its way, or
 *  refused (kept, and sent again with the next change). */
export type DraftStatus = "saved" | "unsaved" | "saving" | "failed";

export interface FormDraftEditor {
  sections: DraftSection[];
  status: DraftStatus;
  /** Why it can't be saved yet, if it can't. */
  problem: ReturnType<typeof draftProblem>;
  /** Whether anything was changed here since it was opened. */
  dirty: boolean;
  change: (next: DraftSection[]) => void;
  /** Sends what is waiting, and resolves once every save has landed: true
   *  when every change is saved, false when one failed or can't be sent. */
  flush: () => Promise<boolean>;
  /** Drops what is held here, for the server's copy: after a discard. */
  reset: () => void;
}

export function useFormDraftEditor(
  communityId: number,
  formId: number,
  stored: DraftSection[]
): FormDraftEditor {
  const save = useSaveFormDraft(communityId, formId);
  const [draft, setDraft] = useState<DraftSection[] | null>(null);
  const [status, setStatus] = useState<DraftStatus>("saved");
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pending = useRef<DraftSection[] | null>(null);
  const chain = useRef<Promise<void>>(Promise.resolve());
  const mutateAsync = useRef(save.mutateAsync);
  mutateAsync.current = save.mutateAsync;

  const sections = draft ?? stored;
  const problem = useMemo(() => draftProblem(sections), [sections]);

  /** Queue what is waiting behind the saves already on their way. */
  const send = useCallback((): Promise<void> => {
    if (timer.current) {
      clearTimeout(timer.current);
      timer.current = null;
    }
    const next = pending.current;
    if (!next || draftProblem(next)) return chain.current;
    pending.current = null;
    chain.current = chain.current.then(async () => {
      setStatus("saving");
      try {
        await mutateAsync.current(draftPayload(next));
        setStatus(pending.current ? "unsaved" : "saved");
      } catch {
        // Told by the save's own toast; sent again with the next change.
        pending.current ??= next;
        setStatus("failed");
      }
    });
    return chain.current;
  }, []);

  const change = useCallback(
    (next: DraftSection[]) => {
      setDraft(next);
      pending.current = next;
      setStatus("unsaved");
      if (timer.current) clearTimeout(timer.current);
      timer.current = setTimeout(() => void send(), SAVE_DEBOUNCE_MS);
    },
    [send]
  );

  const reset = useCallback(() => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
    pending.current = null;
    setDraft(null);
    setStatus("saved");
  }, []);

  const flush = useCallback(() => send().then(() => pending.current === null), [send]);

  // A pending edit is not lost to leaving the builder. Depends on nothing,
  // so an ordinary re-render never runs its cleanup.
  const sendRef = useRef(send);
  sendRef.current = send;
  useEffect(() => () => void sendRef.current(), []);

  return { sections, status, problem, dirty: draft !== null, change, flush, reset };
}
