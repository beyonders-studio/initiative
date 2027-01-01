import { type ComponentType, createElement, type ReactNode, useSyncExternalStore } from "react";

import type {
  RecurrencePreview,
  RecurrencePreviewRequest,
  SearchEntityType,
} from "@/api/generated/initiativeAPI.schemas";
import type { CellStyleSpec } from "@/ui/cell-format";
import type { Font } from "@/ui/fonts";
import { collator } from "@/ui/lib/intl";
import { BLOCKED_URL, sanitizeUrl } from "@/ui/lib/safeUrl";
import type { ThemeSlot } from "@/ui/lib/theme-colors";
import type { Member, MemberId } from "@/ui/member-picker";
import type { UserValue } from "@/ui/properties/propertyHelpers";
import type { ItemRef } from "@/ui/scene/sceneSpec";
import type { TableStyleSpec } from "@/ui/table-style";

/**
 * What the app hands the kit.
 *
 * The kit fetches nothing and knows nothing of the app around it, so what it
 * needs from that app arrives here. The reader's clock and week start change
 * while the app runs: the app writes them and components subscribe. The rest
 * is set once, at boot, with `setHost`: how to show a notice, take a picture,
 * link to a page or an item, hold a move away from one, offer to ask for
 * something the reader cannot open, open another site, keep a preference,
 * find the emoji data, load the spelling dictionary, recognise the app's own
 * origin, draw a person a field names, preview a repeat's dates, name the
 * colors the color pickers offer and sort a table's cells.
 */

export type TimeFormatPreference = "system" | "12" | "24";
export type WeekStart = 0 | 1 | 2 | 3 | 4 | 5 | 6;

export const TIME_FORMAT_PREFERENCES: readonly TimeFormatPreference[] = ["system", "12", "24"];

/** Narrow a stored or API value to a clock we know. */
export const parseTimeFormat = (value: unknown): TimeFormatPreference =>
  TIME_FORMAT_PREFERENCES.includes(value as TimeFormatPreference)
    ? (value as TimeFormatPreference)
    : "system";

/** Narrow a stored or API value to a day of the week, Sunday when it is none. */
export const parseWeekStart = (value: unknown): WeekStart =>
  Number.isInteger(value) && (value as number) >= 0 && (value as number) <= 6
    ? (value as WeekStart)
    : 0;

/** Where a picture comes from: the camera, or the pictures already on the device. */
export type PhotoSource = "camera" | "library";

/** Why a capture produced no file. A cancelled one is not an error — it is `null`. */
export type PhotoCaptureFailure = "permission" | "unavailable" | "failed";

export class PhotoCaptureError extends Error {
  constructor(readonly reason: PhotoCaptureFailure) {
    super(`Photo capture failed: ${reason}`);
    this.name = "PhotoCaptureError";
  }
}

export interface HostLinkProps {
  to: string;
  search?: Record<string, unknown>;
  /** A place on the page, by the `id` of what is there: a heading's anchor. */
  hash?: string;
  className?: string;
  /** What the link is called where its text alone does not say. */
  "aria-label"?: string;
  /** False where the link sits on something dragged, which carries the drag. */
  draggable?: boolean;
  children?: ReactNode;
}

/** One of the named colors the color pickers offer: its name, which is how a
 *  color picked from it is kept, and its color on a light page, which is what
 *  the name means away from one (an export, an email). On the page it is
 *  drawn from the stylesheet's `--preset-<name>`, which each color theme sets. */
export interface PresetColor {
  name: string;
  light: string;
}

/** A move to another of the app's pages, held while the page asks whether to
 *  leave: `proceed` lets it go on, and `reset` stays. */
export interface Blocker {
  blocked: boolean;
  proceed: () => void;
  reset: () => void;
}

const NOT_BLOCKED: Blocker = { blocked: false, proceed: () => {}, reset: () => {} };

export interface Host {
  /** Shows a short notice. */
  toast: { success: (message: string) => void; error: (message: string) => void };
  /** Takes or chooses a picture with the device, where the app can; null where
   *  the browser's file field is the only way. Fails with `PhotoCaptureError`. */
  camera: { capture: (source: PhotoSource) => Promise<File | null> } | null;
  /** A link to one of the app's own pages. */
  Link: ComponentType<HostLinkProps>;
  /** The page of the app an item a scene names opens on, or `null` for a kind
   *  with no page; a card that names one opens nothing when unset. */
  itemPath?: (ref: ItemRef) => string | null;
  /** Draws an item's picture, which a scene names: a picture file, or a
   *  whiteboard as its export draws it, read under the reader's own access.
   *  A scene's picture draws nothing when unset. */
  ItemPicture?: ComponentType<{ item: ItemRef }>;
  /** The address a picture stored in the community's uploads is drawn from;
   *  the stored path itself when unset. */
  uploadUrl?: (path: string) => string;
  /** In place of something that could not be read: the way to ask for it
   *  when the reader knows it is there and cannot open it, `children`
   *  otherwise. `children` alone when unset. */
  AskWhereUnavailable?: ComponentType<{
    kind: SearchEntityType;
    entityId: number;
    children: ReactNode;
  }>;
  /** Holds a move to another of the app's pages while `when` says, and asks
   *  the browser's own question before the tab closes then. A hook. */
  useBlocker: (when: () => boolean) => Blocker;
  /** Opens another site, away from the app. */
  openExternal: (url: string) => void;
  /** The light tap a phone gives when a long press opens a menu; none when unset. */
  haptic?: () => void;
  /** Where a preference is kept between visits. */
  storage: {
    getItem: (key: string) => string | null;
    setItem: (key: string, value: string) => void;
  };
  /** Where the emoji picker reads its data; the picker's own source when unset. */
  emojibaseUrl?: string;
  /** The English dictionary the editor suggests spellings from, as Hunspell's
   *  `.aff` and `.dic` texts; the editor suggests none when unset. */
  spellCheckDictionary?: () => Promise<{ aff: string; dic: string }>;
  /** Whether an address is served from the app's own origin. */
  isOwnOrigin: (url: string) => boolean;
  /** How a person a field's value names is drawn: their name, picture and
   *  initials, from the person as the server reads them back. A method, whose
   *  parameter TypeScript checks both ways: an app that knows its people by
   *  number draws them by number. */
  member(person: UserValue): Member<MemberId>;
  /** The next starts of a repeat, from the engine the app's calendar uses;
   *  the editor shows none when unset. */
  previewRecurrence?: (request: RecurrencePreviewRequest) => Promise<RecurrencePreview>;
  /** The named colors the color pickers offer, most wanted first (a
   *  community's brand colors take their places from the end), and the order
   *  a picker shows them in. None when unset: the pickers then offer the
   *  brand's colors and custom ones alone. */
  presets: { colors: readonly PresetColor[]; order: readonly string[] };
  /** A file theme's colors, in the order a picker shows them. None when
   *  unset: a file's theme then has no colors. */
  themeSlots: readonly ThemeSlot[];
  /** The cell styles a spreadsheet's and a document table's cells offer, in
   *  the gallery's order. None when unset: a cell keeps no style. */
  cellStyles: readonly CellStyleSpec[];
  /** The styles a whole table offers, in a document or a spreadsheet. None
   *  when unset: a table keeps no style. */
  tableStyles: readonly TableStyleSpec[];
  /** The typefaces the font menus offer. None when unset: the menus
   *  then offer the brand's and the app's own. */
  fonts: readonly Font[];
  /** The positions of a table column's cells, by their text, in the order
   *  the app's spreadsheet sorts them, empty cells last either way. Text
   *  order when unset. */
  sortCells: (texts: readonly string[], descending: boolean) => number[];
}

const kept = new Map<string, string>();

export const host: Host = {
  toast: { success: () => {}, error: () => {} },
  camera: null,
  Link: ({ to, hash, className, "aria-label": label, draggable, children }) =>
    createElement(
      "a",
      { href: hash ? `${to}#${hash}` : to, className, "aria-label": label, draggable },
      children
    ),
  useBlocker: () => NOT_BLOCKED,
  openExternal: (url) => {
    const safe = sanitizeUrl(url);
    if (safe !== BLOCKED_URL) window.open(safe, "_blank", "noopener,noreferrer");
  },
  storage: {
    getItem: (key) => kept.get(key) ?? null,
    setItem: (key, value) => kept.set(key, value),
  },
  isOwnOrigin: (url) => {
    try {
      return new URL(url, window.location.href).origin === window.location.origin;
    } catch {
      return false;
    }
  },
  member: ({ id }) => ({ id, name: `#${id}`, initials: "?" }),
  presets: { colors: [], order: [] },
  themeSlots: [],
  cellStyles: [],
  tableStyles: [],
  fonts: [],
  sortCells: (texts, descending) => {
    const { compare } = collator(undefined, { numeric: true });
    const keys = texts.map((text) => text.trim());
    return keys
      .map((_, index) => index)
      .sort((a, b) =>
        !keys[a] || !keys[b]
          ? Number(!keys[a]) - Number(!keys[b])
          : (descending ? -1 : 1) * compare(keys[a], keys[b])
      );
  },
};

/** Hand the kit what it needs from the app. Called at boot, before rendering. */
export const setHost = (parts: Partial<Host>): void => {
  Object.assign(host, parts);
};

/**
 * The reader's clock: whether times read "1:30 PM" or "13:30", and the day a
 * week starts on; and whether lengths read in centimeters or inches.
 *
 * Formatters deep in render trees read it as a plain value, so it lives here
 * rather than in a context. The time format is kept between visits, so a
 * returning reader's first paint is already on their clock; the app overwrites
 * both as soon as it knows the reader.
 */
export interface Clock {
  timeFormat: TimeFormatPreference;
  weekStart: WeekStart;
  /** Lengths in centimeters and A4 paper, in place of inches and Letter. */
  metric: boolean;
}

const TIME_FORMAT_KEY = "initiative.timeFormat";

// `null` until something asks: the app sets where preferences are kept at boot,
// after this module is imported.
let clock: Clock | null = null;
const listeners = new Set<() => void>();

export const getClock = (): Clock => {
  clock ??= {
    timeFormat: parseTimeFormat(host.storage.getItem(TIME_FORMAT_KEY)),
    weekStart: 0,
    metric: false,
  };
  return clock;
};

/**
 * Write the reader's clock without telling anybody, and say whether it changed.
 *
 * Split from `notifyClock` so the app can write it while its root renders,
 * which puts every time below the root on the right clock in the same pass, and
 * tell subscribers after the commit.
 */
export const writeClock = (next: Partial<Clock>): boolean => {
  const current = getClock();
  const timeFormat = next.timeFormat ?? current.timeFormat;
  const weekStart = next.weekStart ?? current.weekStart;
  const metric = next.metric ?? current.metric;
  if (
    timeFormat === current.timeFormat &&
    weekStart === current.weekStart &&
    metric === current.metric
  ) {
    return false;
  }
  clock = { timeFormat, weekStart, metric };
  if (timeFormat !== current.timeFormat) {
    try {
      host.storage.setItem(TIME_FORMAT_KEY, timeFormat);
    } catch {
      // A browser that refuses storage still gets the right clock this session.
    }
  }
  return true;
};

export const notifyClock = (): void => {
  for (const listener of listeners) listener();
};

export const setClock = (next: Partial<Clock>): void => {
  if (writeClock(next)) notifyClock();
};

export const subscribeClock = (listener: () => void): (() => void) => {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
};

const getTimeFormat = () => getClock().timeFormat;
const getWeekStart = () => getClock().weekStart;
const getMetric = () => getClock().metric;

/** The reader's time format, re-rendering the caller when it changes. A
 *  component that formats inline needs nothing: the formatters read the same
 *  value, already current by the time anything below the root renders. */
export const useTimeFormat = (): TimeFormatPreference =>
  useSyncExternalStore(subscribeClock, getTimeFormat, getTimeFormat);

/** The day the reader's week starts on, re-rendering the caller when it changes. */
export const useWeekStart = (): WeekStart =>
  useSyncExternalStore(subscribeClock, getWeekStart, getWeekStart);

/** Whether the reader measures in metric, re-rendering the caller when it
 *  changes. */
export const useMetric = (): boolean => useSyncExternalStore(subscribeClock, getMetric, getMetric);

/**
 * The brand of the community being read in: its named colors and its fonts.
 *
 * The color pickers and the font menus offer it first. The app sets it on
 * entering a community and clears it on leaving; a plug-in that copies the kit
 * never sets it, so its pickers and menus offer only their own lists. Each
 * brand font is drawn from the page's `--brand-<role>` variable
 * (`brandFamily`), which the app sets beside it.
 */
export const BRAND_COLOR_ROLES = ["primary", "secondary", "accent"] as const;
export type BrandColorRole = (typeof BRAND_COLOR_ROLES)[number];
export const BRAND_FONT_ROLES = ["heading", "body"] as const;
export type BrandFontRole = (typeof BRAND_FONT_ROLES)[number];

/** The `font-family` that draws the community's font for a role. Text is set
 *  in the role rather than the font, so a community that changes its font
 *  restyles everything set in it; outside a community the variable is unset
 *  and the text takes the font around it. */
export const brandFamily = (role: BrandFontRole): string => `var(--brand-${role})`;

/** The brand role a `font-family` value draws, when it is a `brandFamily`. */

export interface Brand {
  /** The colors the community set, in role order. */
  colors: readonly { role: BrandColorRole; value: string }[];
  /** The fonts the community set, in role order, each by its own name. */
  fonts: readonly { role: BrandFontRole; name: string }[];
}

let brand: Brand | null = null;
const brandListeners = new Set<() => void>();

export const setBrand = (next: Brand | null): void => {
  if (next === brand) return;
  brand = next;
  for (const listener of brandListeners) listener();
};

const subscribeBrand = (listener: () => void): (() => void) => {
  brandListeners.add(listener);
  return () => {
    brandListeners.delete(listener);
  };
};

const getBrand = () => brand;

/** The brand of the community being read in, or `null` outside one. */
export const useBrand = (): Brand | null =>
  useSyncExternalStore(subscribeBrand, getBrand, getBrand);
