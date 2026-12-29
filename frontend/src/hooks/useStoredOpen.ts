import { useEffect, useState } from "react";

import { getItem, setItem } from "@/lib/storage";

/** The open or closed folds kept under `storageKey`, by id. */
export const storedOpen = (storageKey: string): Record<string, boolean> => {
  try {
    const stored = getItem(storageKey);
    return stored ? (JSON.parse(stored) as Record<string, boolean>) : {};
  } catch {
    return {};
  }
};

/**
 * Whether one fold of the sidebar is open, kept on this device under
 * `storageKey` by `id`, `fallback` until it is first opened or closed. A change
 * of `collapseKey` reads it again, after a collapse or expand all wrote them.
 */
export const useStoredOpen = (
  storageKey: string,
  id: string | number,
  fallback: boolean,
  collapseKey?: number
) => {
  const [isOpen, setIsOpen] = useState(() => storedOpen(storageKey)[id] ?? fallback);

  useEffect(() => {
    try {
      setItem(storageKey, JSON.stringify({ ...storedOpen(storageKey), [id]: isOpen }));
    } catch {
      // Ignore storage errors
    }
  }, [storageKey, id, isOpen]);

  useEffect(() => {
    if (collapseKey === undefined) return;
    setIsOpen(storedOpen(storageKey)[id] ?? fallback);
  }, [collapseKey, storageKey, id, fallback]);

  return [isOpen, setIsOpen] as const;
};
