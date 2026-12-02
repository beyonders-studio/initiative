/**
 * The phone app's home-screen widgets, as its own `PhoneWidgets` plug-in keeps
 * them: the reader's Home widgets it can show, what each asks the server, and
 * the device's key it asks with. Its widgets draw what `GET /me/widgets/{type}`
 * answers.
 */
import { Capacitor, registerPlugin } from "@capacitor/core";

import { removeItem } from "@/lib/storage";

/** One of the reader's Home widgets, as a phone shows it. */
export interface PhoneWidgetEntry {
  view: string;
  viewName: string;
  id: string;
  type: string;
  title: string;
  query: Record<string, string | string[]>;
}

interface PhoneWidgetsPlugin {
  /** How many of the app's widgets are on the home screen. */
  placed(): Promise<{ count: number }>;
  /** Keep the server, the key (a null one keeps the key held) and the widgets
   *  to choose from, and redraw every placed widget. */
  sync(options: { server: string; key: string | null; widgets: PhoneWidgetEntry[] }): Promise<void>;
  /** Forget all of it; the widgets ask the reader to sign in. */
  clear(): Promise<void>;
}

export const PhoneWidgets = registerPlugin<PhoneWidgetsPlugin>("PhoneWidgets");

/** Whether this is the phone app, where home-screen widgets live. */
export const onPhone = (): boolean => ["android", "ios"].includes(Capacitor.getPlatform());

/** Whose key the phone holds, so the app makes one once. */
export const PHONE_WIDGETS_KEYED = "phone-widgets:keyed";

/** Forget the phone's widgets and their key, as sign-out does. */
export const forgetPhoneWidgets = (): void => {
  if (!onPhone()) return;
  removeItem(PHONE_WIDGETS_KEYED);
  void PhoneWidgets.clear().catch(() => undefined);
};
