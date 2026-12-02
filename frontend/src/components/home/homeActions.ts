import { createContext, useContext } from "react";

/** What the home page offers the widgets on it beyond their own options; a
 *  widget popped out of the desktop app is offered none. */
export interface HomeActions {
  /** Puts the page into customizing, as its own button does. */
  customize?: () => void;
}

export const HomeActionsContext = createContext<HomeActions>({});

export const useHomeActions = () => useContext(HomeActionsContext);
