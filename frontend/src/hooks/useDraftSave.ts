/**
 * An edit held here and saved whole on a pause, for an editor each of whose
 * saves sends everything: a dashboard's canvas, a form's draft.
 *
 * What is on screen is the held copy from the first change on. Saves go one
 * at a time, in order, so an older copy never lands after a newer one, and
 * what changed while one was on its way goes next. A copy `blocked` refuses
 * waits for the next change, and so does one whose save failed. What is
 * waiting when the editor closes is still sent, behind any save on its way;
 * `flush` sends it now.
 *
 * With `release`, the server's copy takes the screen back once a save lands
 * and nothing changed since: for an editor whose server answers with what it
 * keeps (a dashboard's clamped layout). Without it the held copy stays, for
 * one whose server trims what it is sent, so somebody still typing keeps the
 * space they just typed.
 */

import { useCallback, useEffect, useRef, useState } from "react";

/** Long enough that typing a word or settling a drag is one save, short
 *  enough that it feels saved as it happens. */
export const SAVE_PAUSE_MS = 800;

/** Where the held copy stands: as saved, changed and waiting, on its way, or
 *  refused (kept, and sent again with the next change). */
export type SaveStatus = "saved" | "unsaved" | "saving" | "failed";

export interface DraftSave<T> {
  /** The held copy, or the stored one until the first change. */
  value: T;
  /** Whether anything was changed here since it was opened. */
  dirty: boolean;
  status: SaveStatus;
  change: (next: T) => void;
  /** Sends what is waiting, and resolves once every save has landed: true
   *  when every change is saved, false when one failed or is blocked. */
  flush: () => Promise<boolean>;
  /** Drops what is held here, for the stored copy: after a discard. */
  reset: () => void;
}

export function useDraftSave<T extends object>(
  stored: T,
  save: (value: T) => Promise<unknown>,
  { blocked, release = false }: { blocked: (value: T) => boolean; release?: boolean }
): DraftSave<T> {
  const [held, setHeld] = useState<T | null>(null);
  const [status, setStatus] = useState<SaveStatus>("saved");
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pending = useRef<T | null>(null);
  const chain = useRef<Promise<void>>(Promise.resolve());
  // Read as each save is sent, so a save queued earlier sends with what the
  // caller passes now.
  const latest = useRef({ save, blocked, release });
  latest.current = { save, blocked, release };

  /** Send what is waiting once the saves already on their way have landed:
   *  whatever is waiting then, so changes made meanwhile go as one. */
  const send = useCallback((): Promise<void> => {
    if (timer.current) {
      clearTimeout(timer.current);
      timer.current = null;
    }
    chain.current = chain.current.then(async () => {
      const next = pending.current;
      if (!next || latest.current.blocked(next)) return;
      pending.current = null;
      setStatus("saving");
      try {
        await latest.current.save(next);
        setStatus(pending.current ? "unsaved" : "saved");
        if (latest.current.release) setHeld((current) => (current === next ? null : current));
      } catch {
        // Told by the save's own toast; sent again with the next change.
        pending.current ??= next;
        setStatus("failed");
      }
    });
    return chain.current;
  }, []);

  const change = useCallback(
    (next: T) => {
      setHeld(next);
      pending.current = next;
      setStatus("unsaved");
      if (timer.current) clearTimeout(timer.current);
      timer.current = setTimeout(() => void send(), SAVE_PAUSE_MS);
    },
    [send]
  );

  const reset = useCallback(() => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
    pending.current = null;
    setHeld(null);
    setStatus("saved");
  }, []);

  const flush = useCallback(() => send().then(() => pending.current === null), [send]);

  // A pending change is not lost to leaving the editor. `send` never
  // changes, so an ordinary re-render never runs this cleanup.
  useEffect(() => () => void send(), [send]);

  return { value: held ?? stored, dirty: held !== null, status, change, flush, reset };
}
