import { createContext, useContext } from "react";

/** Where the kit's menus, popovers, dialogs and tooltips open: the page's body,
 *  unless what holds them is drawn into a window or a layer of its own (the
 *  desktop app's title bar), which names its element here. */
export const PortalContainer = createContext<HTMLElement | null>(null);

export const usePortalContainer = (): HTMLElement | undefined =>
  useContext(PortalContainer) ?? undefined;
