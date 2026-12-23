/**
 * A document's widgets as the person exporting it sees them. Only the browser
 * draws a widget, so an export of the document draws, in each widget's place,
 * a picture of it, stored like a pasted picture. Each widget the page shows
 * draws a copy of itself for the picture, off the page, laid out as a printed
 * page holds it: at the width that prints its words the size the document's
 * are, in the light palette, on its card without its header, and as big as
 * all it holds, since paper doesn't scroll. A widget the page isn't showing,
 * or one that fails to draw, prints its title instead; nothing saves the
 * pictures, so the server sweeps them away.
 */

import { useSyncExternalStore } from "react";

import { uploadPastedImage } from "@/lib/attachmentUtils";

/** What marks a widget block on the page with its widget's id. */
export const WIDGET_ID_ATTR = "data-widget-id";

/** How wide a widget is drawn for its picture, in CSS pixels, by the format
 *  it is exported in: so narrow that a widget's 14px text prints at the size
 *  of the format's own once the picture fills the width its text runs. A PDF
 *  sets 10pt across 17.4cm; a Word file 11pt across the 6 inches of
 *  python-docx's page. Markdown has no size of its own, so takes the PDF's. */
const pictureWidth = (format: string) => (format === "docx" ? 550 : 690);

/** How long a copy holds still before it is pictured, and the longest it is
 *  waited for, in milliseconds: long enough for a chart to grow in. */
export const PICTURE_SETTLE_MS = 250;
export const PICTURE_WAIT_MS = 4000;

/** The most pixels a picture's canvas holds, and its longest side. iOS draws
 *  nothing on a canvas of more than 4,096 by 4,096 pixels, so a picture that
 *  would be bigger is drawn whole at a lower resolution. */
const CANVAS_AREA = 4096 * 4096;
const CANVAS_SIDE = 16_384;

/** How much further than its box what `element` holds runs, across and down:
 *  the most that any part of it the page scrolls has to scroll. */
export const scrolledPast = (element: HTMLElement) => {
  let across = 0;
  let down = 0;
  for (const part of element.querySelectorAll<HTMLElement>("*")) {
    const { overflowX, overflowY } = getComputedStyle(part);
    if (overflowX === "auto" || overflowX === "scroll") {
      across = Math.max(across, part.scrollWidth - part.clientWidth);
    }
    if (overflowY === "auto" || overflowY === "scroll") {
      down = Math.max(down, part.scrollHeight - part.clientHeight);
    }
  }
  return { across, down };
};

/** What a widget's copy is handed while it is pictured: how wide to draw
 *  itself, and what to call once it is drawn. */
export interface PictureRequest {
  width: number;
  drawn: (element: HTMLElement) => void;
}

/** The widgets being pictured, by id. */
let requests: ReadonlyMap<string, PictureRequest> = new Map();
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

/** While widget `id` is being pictured, what its copy is handed. */
export const usePictureRequest = (id: string) =>
  useSyncExternalStore(subscribe, () => requests.get(id));

/** The ids of the widgets a document's body holds, but its tables: the server
 *  writes a table widget as a table. */
const widgetIds = (content: unknown): string[] => {
  const ids: string[] = [];
  const stack: unknown[] = [(content as { root?: unknown } | null)?.root];
  while (stack.length > 0) {
    const node = stack.pop() as {
      type?: unknown;
      widget?: { id?: unknown; type?: unknown };
      children?: unknown;
    };
    if (!node || typeof node !== "object") continue;
    if (
      node.type === "widget" &&
      typeof node.widget?.id === "string" &&
      node.widget.type !== "table"
    ) {
      ids.push(node.widget.id);
    }
    if (Array.isArray(node.children)) stack.push(...node.children);
  }
  return ids;
};

/** Each widget of `content` the page shows, pictured for an export in
 *  `format` and stored, by its id. */
export const pictureWidgets = async (
  communityId: number,
  content: unknown,
  format: string
): Promise<Record<string, string>> => {
  const shown = widgetIds(content).filter((id) =>
    document.querySelector(`[${WIDGET_ID_ATTR}="${CSS.escape(id)}"]`)
  );
  if (shown.length === 0) return {};
  const { domToBlob } = await import("modern-screenshot");
  const width = pictureWidth(format);
  const next = new Map<string, PictureRequest>();
  const drawn = shown.map(
    (id) =>
      new Promise<HTMLElement | null>((resolve) => {
        next.set(id, { width, drawn: resolve });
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
          const { offsetWidth: wide, offsetHeight: tall } = element;
          const scale = Math.min(
            2,
            Math.sqrt(CANVAS_AREA / (wide * tall)),
            CANVAS_SIDE / Math.max(wide, tall)
          );
          const blob = await domToBlob(element, { type: "image/png", scale });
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
