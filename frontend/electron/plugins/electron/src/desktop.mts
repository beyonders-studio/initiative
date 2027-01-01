import { appendFileSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";

import {
  app,
  BrowserWindow,
  clipboard,
  Menu,
  Notification,
  nativeImage,
  powerMonitor,
  session,
  shell,
  Tray,
} from "./app.mjs";

/** What the platform hands a plugin: the way to tell the page something. */
interface Context {
  notifyListeners: (eventName: string, data?: unknown) => void;
}

/** Matches electron-builder's `appId`, which names the app to Windows. */
const APP_ID = "studio.beyonders.initiative";

/** Passed when the computer opens the app at sign-in, to start in the tray. */
const HIDDEN = "--hidden";

/**
 * Passed by the Quit item on the Windows taskbar button, which starts the app
 * again: the copy already running hears it and quits.
 */
const QUIT = "--quit";

/**
 * How often the computer is asked how long it has gone without input. Input
 * since the last asking is the person at the computer, in this app or any
 * other, and the page reports it as the browser reports a click.
 */
const COMPUTER_POLL_MS = 30_000;

/** The session vendor pages open in: apart from the app's own, and kept, so the
 *  person stays signed in at the vendor from one connection to the next. */
const VENDOR_PARTITION = "persist:vendor-pages";

/** A vendor page open now, where its flow comes back to, and the address it
 *  came back with. */
interface VendorPage {
  window: InstanceType<typeof BrowserWindow>;
  returnPath: string;
  returned: string | null;
}

/** The session print previews open in: held in memory, apart from the app's own. */
const PREVIEW_PARTITION = "print-preview";

/** The address a preview reads its PDF from, answered from memory. */
const PREVIEW_SCHEME = "print-preview";

/** What a preview may load: its PDF, and Chromium's viewer for it. */
const PREVIEW_LOADS = [`${PREVIEW_SCHEME}:`, "chrome-extension:", "chrome:", "blob:", "data:"];

/**
 * How long a reloaded page has to stay up before its process ending reloads it
 * again. One that keeps ending is left for the person to reload (the menu's
 * Reload still works) rather than reloaded over and over.
 */
const RELOAD_AGAIN_AFTER_MS = 5 * 60_000;

/** Each time the page's process ended, and why, in the app's data folder. */
const PAGE_GONE_LOG = "page-gone.log";

/** The window name a Home widget popped out of the app opens under. */
const POP_OUT = "home-widget:";

/** The pop-out windows open now, by name. */
const popOuts = new Map<string, InstanceType<typeof BrowserWindow>>();

/** The tray menu's words, in the person's language; the page sends them. */
interface TrayMenu {
  open: string;
  quit: string;
}

/** The right-click menu's words, in the person's language; the page sends them. */
interface ContextMenuWords {
  /** The server's address, which a link to one of the app's own pages is on
   *  in a browser; here the window loads those pages from the app. */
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

/**
 * The desktop app's own shell: system notifications, the unread badge, and
 * staying in the tray when the window closes. Windows and Linux keep running
 * in the tray while the person wants them to; a Mac keeps running in the dock,
 * as Mac apps do. It also tells the page when the person is at the computer,
 * which a browser tab can only tell from input to itself, and opens a plug-in
 * connection's vendor page in a window of its own (`openVendorPage`). The page
 * may open its Home widgets in small windows of their own, which it draws
 * itself (`allowPopOuts`), and keep one on top (`pinPopOut`). A page whose
 * process ends is reloaded (`pageGone`). A right click on a field, selected
 * text, a link or a picture gives the menu a browser would (`setContextMenu`).
 * A PDF to print shows first in a window of its own (`previewPdf`).
 */
export class Desktop {
  static __capacitorElectronPlugin = {
    name: "Desktop",
    methods: [
      "notify",
      "setBadge",
      "setTray",
      "setContextMenu",
      "getSettings",
      "setKeepRunning",
      "setOpenAtLogin",
      "setTitleBarColors",
      "openVendorPage",
      "previewPdf",
      "allowPopOuts",
      "pinPopOut",
      "showMain",
    ],
  };

  private tray: InstanceType<typeof Tray> | null = null;
  private quitting = false;
  private keepRunning = true;
  /** Sent by the page as soon as it loads, signed in or not; the tray waits for it. */
  private menu: TrayMenu | null = null;
  /** Sent by the page with the tray's; no right-click menu shows until then. */
  private contextMenu: ContextMenuWords | null = null;
  private tooltip = "Initiative";
  /** Shown notifications, held until they are clicked or dismissed. */
  private readonly shown = new Set<InstanceType<typeof Notification>>();
  private vendorPage: VendorPage | null = null;
  private preview: { window: InstanceType<typeof BrowserWindow>; pdf: ArrayBuffer } | null = null;
  private popOutsAllowed = false;
  private reloadedAt = Number.NEGATIVE_INFINITY;

  constructor(private readonly context: Context) {}

  load() {
    if (process.platform === "win32") {
      app.setAppUserModelId(APP_ID);
    }
    const settings = readSettings();
    this.keepRunning = settings.keepRunning !== false;
    // On by default: the first packaged start turns it on, once. After that
    // it is the person's to change.
    if (settings.openAtLogin === undefined && app.isPackaged) {
      this.setOpenAtLogin({ enabled: true });
    }
    app.on("before-quit", () => {
      this.quitting = true;
    });
    app.on("activate", () => this.show());
    app.on("second-instance", (_event, argv) => {
      if (argv.includes(QUIT)) {
        app.quit();
      }
    });
    app.on("browser-window-created", (_event, window) => {
      window.on("close", (event) => {
        if (this.quitting || !isMainWindow(window) || !this.staysOpen()) {
          return;
        }
        event.preventDefault();
        window.hide();
      });
      window.webContents.on("render-process-gone", (_event, { reason, exitCode }) => {
        if (isMainWindow(window)) {
          this.pageGone(window, reason, exitCode);
        }
      });
      // Asked for only where the page drew no menu of its own: drawing one
      // cancels the right click, and Chromium then asks for nothing.
      window.webContents.on("context-menu", (_event, params) => {
        const items = this.contextMenu
          ? contextMenuItems(window.webContents, params, this.contextMenu)
          : [];
        if (items.length > 0) {
          Menu.buildFromTemplate(items).popup({ window });
        }
      });
    });
    this.watchComputer();
    // A vendor page's flow comes back to the server's own address, which is
    // taken here rather than loaded (`openVendorPage`).
    session.fromPartition(VENDOR_PARTITION).webRequest.onBeforeRequest((details, callback) => {
      const page = this.vendorPage;
      if (page && details.resourceType === "mainFrame" && pathOf(details.url) === page.returnPath) {
        page.returned = details.url;
        callback({ cancel: true });
        page.window.close();
        return;
      }
      callback({});
    });
    const previews = session.fromPartition(PREVIEW_PARTITION);
    previews.protocol.handle(
      PREVIEW_SCHEME,
      () =>
        new Response(this.preview?.pdf ?? null, { headers: { "Content-Type": "application/pdf" } })
    );
    // A PDF can name addresses of its own; none is asked for from here.
    previews.webRequest.onBeforeRequest(({ url }, callback) => {
      callback({ cancel: !PREVIEW_LOADS.includes(new URL(url).protocol) });
    });
  }

  /**
   * Let the app's window open its Home widgets as windows of their own: small,
   * without a frame, on the taskbar beside the app's own window, so the person
   * can pick one from there. Every other window the page asks for is
   * a web address, opened in the browser, as before. Answers whether a window
   * can be kept on top here: Wayland keeps that to itself.
   */
  async allowPopOuts() {
    const window = mainWindow();
    if (window && !this.popOutsAllowed) {
      this.popOutsAllowed = true;
      window.webContents.setWindowOpenHandler(({ url, frameName }) => {
        if (frameName.startsWith(POP_OUT) && url === "about:blank") {
          return {
            action: "allow",
            overrideBrowserWindowOptions: {
              frame: false,
              maximizable: false,
              fullscreenable: false,
              minWidth: 240,
              minHeight: 160,
            },
          };
        }
        if (isWebAddress(url) || url.startsWith("mailto:")) {
          void shell.openExternal(url);
        }
        return { action: "deny" };
      });
      window.webContents.on("did-create-window", (child, { frameName }) => {
        if (!frameName.startsWith(POP_OUT)) {
          return;
        }
        popOuts.set(frameName, child);
        child.on("closed", () => popOuts.delete(frameName));
      });
    }
    return {
      pin: !(process.platform === "linux" && process.env.XDG_SESSION_TYPE === "wayland"),
    };
  }

  async pinPopOut({ name, pinned }: { name: string; pinned: boolean }) {
    popOuts.get(name)?.setAlwaysOnTop(pinned, "floating");
  }

  async showMain() {
    this.show();
  }

  /** Show one notification. Clicking it brings the window back and hands the page `tag`. */
  async notify({ title, body, tag }: { title: string; body?: string; tag: string }) {
    if (!Notification.isSupported()) {
      return;
    }
    const notification = new Notification({ title, body: body ?? "" });
    this.shown.add(notification);
    notification.on("click", () => {
      this.shown.delete(notification);
      this.show();
      this.context.notifyListeners("notificationClicked", { tag });
    });
    notification.on("close", () => this.shown.delete(notification));
    notification.show();
  }

  /**
   * The unread count on the dock, the launcher and the tray. Windows shows it
   * as an overlay on the taskbar button, drawn by the page as `overlay`.
   */
  async setBadge({
    count,
    overlay,
    tooltip,
  }: {
    count: number;
    overlay?: string;
    tooltip: string;
  }) {
    this.tooltip = tooltip;
    app.setBadgeCount(count);
    const window = mainWindow();
    if (process.platform === "win32" && window) {
      window.setOverlayIcon(
        count > 0 && overlay ? nativeImage.createFromDataURL(overlay) : null,
        tooltip
      );
    }
    this.refreshTray();
  }

  /**
   * Name the tray menu's items, which puts the tray up where there is one. On
   * Windows, Quit also goes on the taskbar button's menu, beside its own Close
   * window, which only hides the window while the tray is up.
   */
  async setTray(menu: TrayMenu) {
    this.menu = menu;
    if (process.platform === "win32") {
      app.setUserTasks([
        {
          program: process.execPath,
          arguments: QUIT,
          title: menu.quit,
          description: menu.quit,
          iconPath: process.execPath,
          iconIndex: 0,
        },
      ]);
    }
    this.refreshTray();
  }

  /** Name the right-click menu's items, which puts that menu up. */
  async setContextMenu(words: ContextMenuWords) {
    this.contextMenu = words;
  }

  async getSettings() {
    return {
      // Only Windows and Linux close to the tray; a Mac always keeps running.
      tray: hasTray(),
      keepRunning: this.keepRunning,
      openAtLogin: openAtLogin(),
    };
  }

  async setKeepRunning({ enabled }: { enabled: boolean }) {
    this.keepRunning = enabled;
    writeSettings({ keepRunning: enabled });
    this.refreshTray();
    // The app opens at sign-in in the tray only while there is a tray to open in.
    if (openAtLogin()) {
      setOpenAtLogin(true, this.startsHidden());
    }
  }

  async setOpenAtLogin({ enabled }: { enabled: boolean }) {
    setOpenAtLogin(enabled, this.startsHidden());
    writeSettings({ openAtLogin: enabled });
  }

  /**
   * Colour the window's own buttons, which Windows and Linux draw over the
   * end of the page's title bar, to match it. A Mac draws its buttons the
   * same in any theme.
   */
  async setTitleBarColors({ color, symbolColor }: { color: string; symbolColor: string }) {
    if (process.platform === "darwin") {
      return;
    }
    mainWindow()?.setTitleBarOverlay({ color, symbolColor });
  }

  /**
   * Open a plug-in connection's vendor page in a window over the app's, in a
   * session of its own, until its flow comes back to `returnPath`: that
   * address is taken rather than loaded, the window closes, and it is
   * answered. Closing the window answers null. One at a time; a new one
   * closes the last. Links the vendor opens in a new window go to the
   * browser.
   */
  async openVendorPage({
    url,
    returnPath,
  }: {
    url: string;
    returnPath: string;
  }): Promise<{ returned: string | null }> {
    const parent = mainWindow();
    if (!parent || !isWebAddress(url) || !returnPath.startsWith("/")) {
      return { returned: null };
    }
    this.vendorPage?.window.close();
    const window = new BrowserWindow({
      parent,
      width: 960,
      height: 760,
      autoHideMenuBar: true,
      webPreferences: { partition: VENDOR_PARTITION, sandbox: true },
    });
    const page: VendorPage = { window, returnPath, returned: null };
    this.vendorPage = page;
    window.webContents.setWindowOpenHandler(({ url: target }) => {
      if (isWebAddress(target)) {
        void shell.openExternal(target);
      }
      return { action: "deny" };
    });
    return new Promise((resolve) => {
      window.on("closed", () => {
        if (this.vendorPage === page) {
          this.vendorPage = null;
        }
        resolve({ returned: page.returned });
      });
      window.loadURL(url).catch(() => undefined);
    });
  }

  /**
   * Show a PDF in Chromium's own viewer, to look over and print from there. The
   * PDF is anyone's upload, so its window is sandboxed, has no way to the app
   * and no network. A newer one takes its place.
   */
  async previewPdf({ pdf, title }: { pdf: ArrayBuffer; title: string }) {
    this.preview?.window.close();
    const window = new BrowserWindow({
      parent: mainWindow() ?? undefined,
      width: 1000,
      height: 800,
      title,
      autoHideMenuBar: true,
      webPreferences: { partition: PREVIEW_PARTITION, sandbox: true, plugins: true },
    });
    const preview = { window, pdf };
    this.preview = preview;
    window.on("closed", () => {
      if (this.preview === preview) {
        this.preview = null;
      }
    });
    window.on("page-title-updated", (event) => event.preventDefault());
    const openLink = (url: string) => {
      if (isWebAddress(url)) {
        void shell.openExternal(url);
      }
    };
    window.webContents.setWindowOpenHandler(({ url }) => {
      openLink(url);
      return { action: "deny" };
    });
    window.webContents.on("will-navigate", (event) => {
      event.preventDefault();
      openLink(event.url);
    });
    // The viewer leaves the shortcut to the browser around it.
    window.webContents.on("before-input-event", (event, { type, key, control, meta }) => {
      if (
        type === "keyDown" &&
        key.toLowerCase() === "p" &&
        (process.platform === "darwin" ? meta : control)
      ) {
        event.preventDefault();
        window.webContents.print();
      }
    });
    // The viewer names a download after the address.
    const name = encodeURIComponent(title.replace(/\.pdf$/i, ""));
    // Closed before it loaded is not a print that failed.
    await window.loadURL(`${PREVIEW_SCHEME}://pdf/${name}.pdf`).catch(() => undefined);
  }

  /**
   * Say "computerActive" whenever the computer saw input since it was last
   * asked. A computer that cannot tell reports no time without input at all,
   * which would read as someone always there, so its readings count only once
   * one has shown it going quiet; until then the page's own input is the sign.
   */
  private watchComputer() {
    let readable = false;
    setInterval(() => {
      if (powerMonitor.getSystemIdleTime() * 1000 >= COMPUTER_POLL_MS) {
        readable = true;
      } else if (readable) {
        this.context.notifyListeners("computerActive");
      }
    }, COMPUTER_POLL_MS);
  }

  /**
   * The page's process ended (out of memory, a crash, killed), which leaves the
   * window blank: reload it, unless the last reload was under
   * `RELOAD_AGAIN_AFTER_MS` ago. The widgets it popped out ended with it, and
   * the reloaded page opens them again. A bundle switch that ends this way is
   * rolled back by the updater, whose reload comes after this one and wins.
   */
  private pageGone(window: InstanceType<typeof BrowserWindow>, reason: string, exitCode: number) {
    const now = Date.now();
    const reload = now - this.reloadedAt >= RELOAD_AGAIN_AFTER_MS;
    for (const popOut of [...popOuts.values()]) {
      popOut.destroy();
    }
    if (reload) {
      this.reloadedAt = now;
      window.webContents.reload();
    }
    try {
      appendFileSync(
        join(app.getPath("userData"), PAGE_GONE_LOG),
        `${new Date(now).toISOString()} ${reason}, exit code ${exitCode}, ${reload ? "reloaded" : "not reloaded"}\n`
      );
    } catch {
      // The log only says why; the page has been seen to already.
    }
  }

  /** Closing hides the window only where there is a way back: the dock, or the tray. */
  private staysOpen() {
    return process.platform === "darwin" || this.tray !== null;
  }

  private startsHidden() {
    return hasTray() && this.keepRunning;
  }

  private show() {
    const window = mainWindow();
    if (!window) {
      return;
    }
    if (window.isMinimized()) {
      window.restore();
    }
    window.show();
    window.focus();
  }

  private refreshTray() {
    const menu = this.menu;
    if (!(hasTray() && this.keepRunning && menu)) {
      this.tray?.destroy();
      this.tray = null;
      return;
    }
    if (!this.tray) {
      const size = process.platform === "win32" ? 16 : 22;
      const icon = nativeImage
        .createFromPath(join(app.getAppPath(), "assets", "icon.png"))
        .resize({ width: size, height: size });
      this.tray = new Tray(icon);
      this.tray.on("click", () => this.show());
    }
    this.tray.setToolTip(this.tooltip);
    this.tray.setContextMenu(
      Menu.buildFromTemplate([
        { label: menu.open, click: () => this.show() },
        { type: "separator" },
        { label: menu.quit, click: () => app.quit() },
      ])
    );
  }
}

const hasTray = () => process.platform === "win32" || process.platform === "linux";

/** The app's own window, as opposed to the splash screen, which is a file, the
 *  vendor pages it opens over itself, and the widgets it pops out. */
const isMainWindow = (window: InstanceType<typeof BrowserWindow>) =>
  !window.getParentWindow() &&
  !window.webContents.getURL().startsWith("file:") &&
  ![...popOuts.values()].includes(window);

/**
 * What a browser's own menu offers where the page right-clicked, in Chromium's
 * order: a misspelled word's fixes, a field's editing, selected text's Copy,
 * a web link and a picture. Each acts on that page alone. A field's items
 * that can't run now are dimmed, as Chromium dims them.
 */
const contextMenuItems = (
  contents: Electron.WebContents,
  params: Electron.ContextMenuParams,
  words: ContextMenuWords
): Electron.MenuItemConstructorOptions[] => {
  const { isEditable, editFlags, misspelledWord, srcURL } = params;
  const linkURL = webLink(params.linkURL, contents.getURL(), words.server);
  const groups: Electron.MenuItemConstructorOptions[][] = [
    misspelledWord
      ? [
          ...params.dictionarySuggestions.map((suggestion) => ({
            label: suggestion,
            click: () => contents.replaceMisspelling(suggestion),
          })),
          {
            label: words.addToDictionary,
            click: () => contents.session.addWordToSpellCheckerDictionary(misspelledWord),
          },
        ]
      : [],
    isEditable
      ? [
          { label: words.undo, enabled: editFlags.canUndo, click: () => contents.undo() },
          { label: words.redo, enabled: editFlags.canRedo, click: () => contents.redo() },
        ]
      : [],
    isEditable
      ? [
          { label: words.cut, enabled: editFlags.canCut, click: () => contents.cut() },
          { label: words.copy, enabled: editFlags.canCopy, click: () => contents.copy() },
          { label: words.paste, enabled: editFlags.canPaste, click: () => contents.paste() },
          {
            label: words.pasteAsPlainText,
            enabled: editFlags.canPaste,
            click: () => contents.pasteAndMatchStyle(),
          },
        ]
      : params.selectionText
        ? [{ label: words.copy, click: () => contents.copy() }]
        : [],
    isEditable
      ? [
          {
            label: words.selectAll,
            enabled: editFlags.canSelectAll,
            click: () => contents.selectAll(),
          },
        ]
      : [],
    isWebAddress(linkURL)
      ? [
          { label: words.openInBrowser, click: () => void shell.openExternal(linkURL) },
          { label: words.copyLink, click: () => clipboard.writeText(linkURL) },
        ]
      : [],
    params.mediaType === "image"
      ? [
          { label: words.copyImage, click: () => contents.copyImageAt(params.x, params.y) },
          // Electron asks where to save it.
          { label: words.saveImageAs, click: () => contents.downloadURL(srcURL) },
        ]
      : [],
  ];
  return groups
    .filter((group) => group.length > 0)
    .flatMap((group, index) => (index === 0 ? group : [{ type: "separator" as const }, ...group]));
};

/** A link as a browser has it: one to the app's own pages, on the address
 *  the window loads them from, is on the server's. A web address, such as a
 *  vendor page's own link, already is. */
const webLink = (link: string, page: string, server: string | null) => {
  if (isWebAddress(link)) return link;
  try {
    const url = new URL(link);
    const { protocol, host } = new URL(page);
    return server && url.protocol === protocol && url.host === host
      ? new URL(`${url.pathname}${url.search}${url.hash}`, server).toString()
      : link;
  } catch {
    return link;
  }
};

const isWebAddress = (address: string) => {
  try {
    const { protocol } = new URL(address);
    return protocol === "https:" || protocol === "http:";
  } catch {
    return false;
  }
};

const pathOf = (address: string) => {
  try {
    return new URL(address).pathname;
  } catch {
    return null;
  }
};

export const mainWindow = () => BrowserWindow.getAllWindows().find(isMainWindow) ?? null;

// --- Settings kept on this computer -------------------------------------------

const settingsFile = () => join(app.getPath("userData"), "desktop.json");

/** What the person chose; a setting they never touched is absent. */
interface Settings {
  keepRunning?: boolean;
  openAtLogin?: boolean;
}

const readSettings = (): Settings => {
  try {
    return JSON.parse(readFileSync(settingsFile(), "utf8"));
  } catch {
    return {};
  }
};

const writeSettings = (change: Settings) => {
  writeFileSync(settingsFile(), JSON.stringify({ ...readSettings(), ...change }));
};

// --- Opening at sign-in -----------------------------------------------------
// Windows and macOS keep a login item for the app. Linux has none, so the app
// writes an autostart entry of its own, as the desktop specification describes.

const autostartFile = () =>
  join(
    process.env.XDG_CONFIG_HOME || join(homedir(), ".config"),
    "autostart",
    "initiative.desktop"
  );

const openAtLogin = (): boolean => {
  if (process.platform === "linux") {
    try {
      readFileSync(autostartFile());
      return true;
    } catch {
      return false;
    }
  }
  return app.getLoginItemSettings().openAtLogin;
};

const setOpenAtLogin = (enabled: boolean, hidden: boolean) => {
  if (process.platform !== "linux") {
    app.setLoginItemSettings({ openAtLogin: enabled, args: hidden ? [HIDDEN] : [] });
    return;
  }
  const file = autostartFile();
  if (!enabled) {
    rmSync(file, { force: true });
    return;
  }
  mkdirSync(join(file, ".."), { recursive: true });
  const exec = `"${process.execPath}"${hidden ? ` ${HIDDEN}` : ""}`;
  writeFileSync(
    file,
    ["[Desktop Entry]", "Type=Application", "Name=Initiative", `Exec=${exec}`, ""].join("\n")
  );
};
