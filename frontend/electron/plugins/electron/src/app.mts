// Electron, through a module of the plugins' own, so a test can stand in for
// it without Electron installed.
export {
  app,
  BrowserWindow,
  clipboard,
  Menu,
  Notification,
  nativeImage,
  nativeTheme,
  net,
  powerMonitor,
  safeStorage,
  session,
  shell,
  Tray,
  WebContentsView,
} from "electron";
