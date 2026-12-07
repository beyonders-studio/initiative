/**
 * A document's widgets as the person exporting it sees them. Only the browser
 * draws a widget, so an export of the document draws, in each widget's place,
 * a picture of it taken from the page the export starts on and stored like a
 * pasted picture. A widget the page isn't showing, or one that fails to draw,
 * prints its title instead; nothing saves the pictures, so the server sweeps
 * them away.
 */

import { uploadPastedImage } from "@/lib/attachmentUtils";

/** What marks a widget block on the page with its widget's id. */
export const WIDGET_ID_ATTR = "data-widget-id";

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
  const shown = widgetIds(content).flatMap((id) => {
    const element = document.querySelector(`[${WIDGET_ID_ATTR}="${CSS.escape(id)}"]`);
    return element ? [[id, element] as const] : [];
  });
  if (shown.length === 0) return {};
  const { domToBlob } = await import("modern-screenshot");
  const backgroundColor = getComputedStyle(document.body).backgroundColor;
  const taken = await Promise.all(
    shown.map(async ([id, element]) => {
      try {
        const blob = await domToBlob(element, {
          type: "image/png",
          scale: 2,
          backgroundColor,
          // Its header's buttons (its menu, its table switch) are for the
          // page, not the picture.
          filter: (node) =>
            !(node instanceof HTMLButtonElement && element.contains(node.closest("header"))),
        });
        const file = new File([blob], "widget.png", { type: "image/png" });
        return [[id, await uploadPastedImage(communityId, file)] as const];
      } catch {
        return [];
      }
    })
  );
  return Object.fromEntries(taken.flat());
};
