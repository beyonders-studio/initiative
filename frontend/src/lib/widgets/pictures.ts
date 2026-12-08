/**
 * A document's widgets as the person exporting it sees them. Only the browser
 * draws a widget, so an export of the document draws, in each widget's place,
 * a picture of it, stored like a pasted picture. Each widget the page shows
 * draws a copy of itself for the picture, off the page, laid out as a printed
 * page holds it: at the width that prints its words the size the document's
 * are, in the light palette, without its header. A widget the page isn't
 * showing, or one that fails to draw, prints its title instead; nothing saves
 * the pictures, so the server sweeps them away.
 */

import { useSyncExternalStore } from "react";

import { uploadPastedImage } from "@/lib/attachmentUtils";

/** What marks a widget block on the page with its widget's id. */
export const WIDGET_ID_ATTR = "data-widget-id";

/** How wide a widget is drawn for its picture, in CSS pixels: so narrow that
 *  the PDF, which draws the picture as wide as its text runs (17.4cm), prints
 *  a widget's 14px text at its own 10pt. */
export const PICTURE_WIDTH = 690;

/** How long a copy holds still before it is pictured, and the longest it is
 *  waited for, in milliseconds: long enough for a chart to grow in. */
export const PICTURE_SETTLE_MS = 250;
export const PICTURE_WAIT_MS = 4000;

/** The widgets being pictured, by id: what each one's copy is handed. */
let requests: ReadonlyMap<string, (element: HTMLElement) => void> = new Map();
const listeners = new Set<() => void>();
const publish = (next: typeof requests) => {
  requests = next;
  for (const listener of listeners) listener();
};
const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
};

/** While widget `id` is being pictured, what its copy calls once it is drawn. */
export const usePictureRequest = (id: string) =>
  useSyncExternalStore(subscribe, () => requests.get(id));

/** The ids of the widgets a document's body holds. */
const widgetIds = (content: unknown): string[] => {
  const ids: string[] = [];
  const stack: unknown[] = [(content as { root?: unknown } | null)?.root];
  while (stack.length > 0) {
    const node = stack.pop() as { type?: unknown; widget?: { id?: unknown }; children?: unknown };
    if (!node || typeof node !== "object") continue;
    if (node.type === "widget" && typeof node.widget?.id === "string") ids.push(node.widget.id);
    if (Array.isArray(node.children)) stack.push(...node.children);
  }
  return ids;
};

/** Each widget of `content` the page shows, pictured and stored, by its id. */
export const pictureWidgets = async (
  communityId: number,
  content: unknown
): Promise<Record<string, string>> => {
  const shown = widgetIds(content).filter((id) =>
    document.querySelector(`[${WIDGET_ID_ATTR}="${CSS.escape(id)}"]`)
  );
  if (shown.length === 0) return {};
  const { domToBlob } = await import("modern-screenshot");
  const next = new Map<string, (element: HTMLElement) => void>();
  const drawn = shown.map(
    (id) =>
      new Promise<HTMLElement | null>((resolve) => {
        next.set(id, resolve);
        // A block gone from the page before its copy was drawn.
        setTimeout(() => resolve(null), PICTURE_WAIT_MS + 1000);
      })
  );
  publish(next);
  try {
    const taken = await Promise.all(
      shown.map(async (id, index) => {
        const element = await drawn[index];
        if (!element) return [];
        try {
          const blob = await domToBlob(element, { type: "image/png", scale: 2 });
          const file = new File([blob], "widget.png", { type: "image/png" });
          return [[id, await uploadPastedImage(communityId, file)] as const];
        } catch {
          return [];
        }
      })
    );
    return Object.fromEntries(taken.flat());
  } finally {
    publish(new Map());
  }
};
