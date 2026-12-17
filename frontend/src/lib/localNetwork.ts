import { Capacitor } from "@capacitor/core";

import { isCloudOrigin } from "@/lib/cloud";
import AppEnvironment from "@/plugins/appEnvironment";

/**
 * Whether Android keeps the app from `serverUrl` because that server is on the
 * phone's own network and the person has not allowed it, which Android 17
 * requires. `ask` shows Android's prompt first. False anywhere else, and when
 * the phone cannot say.
 */
export const localNetworkBlocked = async (serverUrl: string, ask = false): Promise<boolean> => {
  if (Capacitor.getPlatform() !== "android") return false;
  try {
    const { hostname, origin } = new URL(serverUrl);
    if (isCloudOrigin(origin)) return false;
    return (await AppEnvironment.localNetwork({ host: hostname, ask })).blocked;
  } catch {
    return false;
  }
};
