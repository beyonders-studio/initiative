import type { ListNode } from "@lexical/list";
import { $getState, $setState, createState } from "lexical";

import { BLOCKED_URL, sanitizeUrl } from "@/ui/lib/safeUrl";

/** How a numbered list's level can count, as CSS names it: Word's numbering
 *  library. */
export const NUMBER_FORMATS = [
  "decimal",
  "lower-alpha",
  "upper-alpha",
  "lower-roman",
  "upper-roman",
] as const;
export type NumberFormat = (typeof NUMBER_FORMATS)[number];

/** A list level's chosen format, kept on its list; without one it counts as
 *  the theme has its depth count. */
const numberFormatState = createState("numberFormat", {
  parse: (value): NumberFormat | undefined => NUMBER_FORMATS.find((format) => format === value),
});

/** What a bulleted list's level is marked with: a character, or a picture. */
export type Bullet = string | { src: string };

/** A saved bullet, or none where it is no bullet this draws. */
export const parseBullet = (value: unknown): Bullet | undefined => {
  if (typeof value === "string") return /^[^\s\p{C}]$/u.test(value) ? value : undefined;
  const src = (value as { src?: unknown } | null | undefined)?.src;
  return typeof src === "string" && sanitizeUrl(src) !== BLOCKED_URL ? { src } : undefined;
};

/** A list level's chosen bullet, kept on its list; without one it has the
 *  theme's disc. */
const bulletState = createState("bullet", {
  parse: parseBullet,
  isEqual: (a, b) => a === b || (typeof a === "object" && typeof b === "object" && a.src === b.src),
});

export const $setNumberFormat = (list: ListNode, format: NumberFormat | undefined) =>
  $setState(list, numberFormatState, format);

/** The format a list counts in, which only a numbered list does. */
export const $numberFormat = (list: ListNode) =>
  list.getListType() === "number" ? $getState(list, numberFormatState) : undefined;

/** Mark a list with `bullet`, or with the theme's again. */
export const $setBullet = (list: ListNode, bullet: Bullet | undefined) =>
  $setState(list, bulletState, bullet);

/** The bullet a list chose, which only a bulleted list has. */
export const $bullet = (list: ListNode) =>
  list.getListType() === "bullet" ? $getState(list, bulletState) : undefined;
