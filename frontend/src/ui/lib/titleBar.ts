import { useSyncExternalStore } from "react";

import { usePortalContainer } from "@/ui/lib/portalContainer";

/** The part of the window controls overlay read here; TypeScript's DOM types lack it. */
interface WindowControlsOverlay extends EventTarget {
  visible: boolean;
  getTitlebarAreaRect(): DOMRect;
}

const overlay = () =>
  (navigator as Navigator & { windowControlsOverlay?: WindowControlsOverlay })
    .windowControlsOverlay;

const subscribe = (listener: () => void) => {
  overlay()?.addEventListener("geometrychange", listener);
  return () => overlay()?.removeEventListener("geometrychange", listener);
};

const titleBarHeight = () => {
  const controls = overlay();
  return controls?.visible ? controls.getTitlebarAreaRect().height : 0;
};

/**
 * The height of the title bar the desktop app leaves the page to draw, or 0
 * where the window draws its own: a browser, a phone, a desktop app from
 * before it drew one, or a window gone full screen.
 */
export const useTitleBarHeight = () => useSyncExternalStore(subscribe, titleBarHeight, () => 0);

type CollisionPadding = number | Partial<Record<"top" | "right" | "bottom" | "left", number>>;

/**
 * A floating pop-up's collision padding with the title bar's height added at
 * the top, so a menu or tooltip flips or shrinks below the bar instead of
 * opening under it. A pop-up opening in another window (a Home widget's) has
 * no bar above it.
 */
export const useCollisionPadding = (padding: CollisionPadding = 0): CollisionPadding => {
  const bar = useTitleBarHeight();
  const container = usePortalContainer();
  if (!bar || (container && container.ownerDocument !== document)) {
    return padding;
  }
  return typeof padding === "number"
    ? { top: padding + bar, right: padding, bottom: padding, left: padding }
    : { ...padding, top: (padding.top ?? 0) + bar };
};
