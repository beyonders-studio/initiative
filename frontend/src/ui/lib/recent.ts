/**
 * A picker's Recent row: what was picked in it before, newest first, kept on
 * this device under the picker's own key.
 */

import { host } from "@/ui/host";

/** One row's worth. */
export const RECENT_PLACES = 8;

/** What was picked under `key`, newest first. */
export const readRecent = (key: string): string[] => {
  try {
    const kept: unknown = JSON.parse(host.storage.getItem(key) ?? "[]");
    return Array.isArray(kept)
      ? kept.filter((value): value is string => typeof value === "string" && value !== "")
      : [];
  } catch {
    return [];
  }
};

/** `value` picked: first under `key`, once, as `same` tells. */
export const remember = (
  key: string,
  value: string,
  same: (a: string, b: string) => boolean = (a, b) => a === b
) => {
  if (!value) return;
  const recent = [value, ...readRecent(key).filter((kept) => !same(kept, value))];
  try {
    host.storage.setItem(key, JSON.stringify(recent.slice(0, RECENT_PLACES)));
  } catch {
    // A browser that refuses storage still picks.
  }
};
