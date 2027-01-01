import { registerPlugin } from "@capacitor/core";

/** The tray menu's words, in the person's language. */
export interface DesktopTrayMenu {
  open: string;
  quit: string;
}

/** The words of the menu a right click on a field, text, a link or a picture
 *  opens, in the person's language. */
export interface DesktopContextMenu {
  /** The server's address, which a link to one of the app's own pages is on. */
  server: string | null;
  undo: string;
  redo: string;
  cut: string;
  copy: string;
  paste: string;
  pasteAsPlainText: string;
  selectAll: string;
  addToDictionary: string;
  openInBrowser: string;
  copyLink: string;
  copyImage: string;
  saveImageAs: string;
}

/** The desktop app's own shell (`frontend/electron/plugins`). */
export interface DesktopPlugin {
  /** Show a system notification; clicking it reports `tag` back. */
  notify(options: { title: string; body?: string; tag: string }): Promise<void>;
  /** The unread count on the dock, launcher, taskbar and tray tooltip. */
  setBadge(options: { count: number; overlay?: string; tooltip: string }): Promise<void>;
  /** Name the tray menu, which puts the tray up on Windows and Linux. */
  setTray(menu: DesktopTrayMenu): Promise<void>;
  /** Name the right-click menu's items where the page draws no menu of its
   *  own, which puts that menu up. */
  setContextMenu(menu: DesktopContextMenu): Promise<void>;
  getSettings(): Promise<{ tray: boolean; keepRunning: boolean; openAtLogin: boolean }>;
  setKeepRunning(options: { enabled: boolean }): Promise<void>;
  setOpenAtLogin(options: { enabled: boolean }): Promise<void>;
  /** Colour the window's own buttons at the end of the title bar (Windows, Linux). */
  setTitleBarColors(options: { color: string; symbolColor: string }): Promise<void>;
  /** Open a plug-in connection's vendor page in a window of its own, until its
   *  flow comes back to `returnPath`: that address, or null when the person
   *  closed the window. */
  openVendorPage(options: {
    url: string;
    returnPath: string;
  }): Promise<{ returned: string | null }>;
  /** Show a PDF in a window of its own, to look over and print from there. */
  previewPdf(options: { pdf: ArrayBuffer; title: string }): Promise<void>;
  /** Let the page open its Home widgets in windows of their own (named
   *  `home-widget:…`), and say whether one can be kept on top here. */
  allowPopOuts(): Promise<{ pin: boolean }>;
  /** Keep the pop-out named `name` on top of other windows, or stop. */
  pinPopOut(options: { name: string; pinned: boolean }): Promise<void>;
  /** Bring the app's own window to the front, as a link in a pop-out does. */
  showMain(): Promise<void>;
  addListener(
    eventName: "notificationClicked",
    listener: (event: { tag: string }) => void
  ): Promise<{ remove: () => Promise<void> }>;
  /** The computer saw input, to this app or any other. */
  addListener(
    eventName: "computerActive",
    listener: () => void
  ): Promise<{ remove: () => Promise<void> }>;
}

const Desktop = registerPlugin<DesktopPlugin>("Desktop");

export default Desktop;
