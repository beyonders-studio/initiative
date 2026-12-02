import { createContext, useContext } from "react";

/** Where the kit's menus, popovers, dialogs and tooltips open: the page's body,
 *  unless what holds them is drawn into a window of its own, which names its
 *  body here. */
export const PortalContainer = createContext<HTMLElement | null>(null);

export const usePortalContainer = (): HTMLElement | undefined =>
  useContext(PortalContainer) ?? undefined;
