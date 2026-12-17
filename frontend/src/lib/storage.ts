import { Capacitor } from "@capacitor/core";
import { Preferences } from "@capacitor/preferences";

import SecureStorage from "@/plugins/secureStorage";

const isNative = () => Capacitor.isNativePlatform();
const hasLocalStorage = typeof localStorage !== "undefined";

/**
 * Keys whose values let this device act as its account. On native they are kept
 * together in the device's secure storage, which a backup doesn't carry to
 * another phone: one restored from a backup keeps its settings and server
 * address and signs in again.
 */
export const CREDENTIAL_KEYS = {
  refreshToken: "initiative-refresh-token",
  offlineSession: "initiative-offline-session",
  pendingSignIn: "initiative-pending-sign-in",
  pendingConnect: "initiative-pending-connect",
} as const;

const credentialKeys = new Set<string>(Object.values(CREDENTIAL_KEYS));

/** Set once this install's credentials are in secure storage. */
const CREDENTIALS_SECURED_KEY = "initiative-credentials-secured";

const DEFAULT_GROUP = "CapacitorStorage";
/** The Preferences group that held the credentials before. */
const CREDENTIALS_GROUP = "InitiativeCredentials";

/**
 * In-memory cache used on native platforms. Hydrated once at startup from
 * Capacitor Preferences and secure storage so that all subsequent reads are
 * synchronous.
 */
const cache = new Map<string, string>();

const loadPreferences = async () => {
  const { keys } = await Preferences.keys();
  await Promise.all(
    (Array.isArray(keys) ? keys : []).map(async (key) => {
      const { value } = await Preferences.get({ key });
      if (value !== null) cache.set(key, value);
    })
  );
};

const loadCredentials = async () => {
  try {
    const { value } = await SecureStorage.get();
    for (const [key, kept] of Object.entries<string>(JSON.parse(value ?? "{}"))) {
      cache.set(key, kept);
    }
  } catch {
    // The device can't open what it kept, so the person signs in again.
  }
};

const saveCredentials = async () => {
  const credentials = [...cache].filter(([key]) => credentialKeys.has(key));
  try {
    await SecureStorage.set({ value: JSON.stringify(Object.fromEntries(credentials)) });
  } catch {
    // The sign-in lasts until the app closes.
    return;
  }
  if (cache.has(CREDENTIALS_SECURED_KEY)) return;
  // The old copy goes once secure storage has taken the new one. The device
  // runs these in order, and sent together they let no other call in between
  // to land in the old group.
  await Promise.all([
    Preferences.configure({ group: CREDENTIALS_GROUP }),
    Preferences.clear(),
    Preferences.configure({ group: DEFAULT_GROUP }),
    setItem(CREDENTIALS_SECURED_KEY, "true"),
  ]);
};

/**
 * Until secure storage has taken the credentials, they are read from the old
 * group. It is written even when there is nothing to move: the iOS Keychain
 * outlives the app, and a reinstalled app starts signed out.
 */
const moveCredentials = async () => {
  await Preferences.configure({ group: CREDENTIALS_GROUP });
  await loadPreferences();
  await Preferences.configure({ group: DEFAULT_GROUP });
  await saveCredentials();
};

/**
 * Call once before React renders. On web this is a no-op (resolves instantly).
 * On native it loads every persisted key into the in-memory cache so that
 * getItem() can remain synchronous.
 */
export async function initStorage(): Promise<void> {
  if (!isNative()) {
    return;
  }
  await loadPreferences();
  await (cache.has(CREDENTIALS_SECURED_KEY) ? loadCredentials() : moveCredentials());
}

export function getItem(key: string): string | null {
  if (!isNative()) {
    return hasLocalStorage ? localStorage.getItem(key) : null;
  }
  return cache.get(key) ?? null;
}

/**
 * Reads see the value at once. On native the durable write finishes later;
 * await the result where the app may be closed before it does.
 */
export function setItem(key: string, value: string): Promise<void> {
  if (!isNative()) {
    if (hasLocalStorage) localStorage.setItem(key, value);
    return Promise.resolve();
  }
  cache.set(key, value);
  return credentialKeys.has(key) ? saveCredentials() : Preferences.set({ key, value });
}

/**
 * Mirror a value into the WebView's own localStorage as well, for the one
 * reader that runs before any of this module exists: the pre-paint script in
 * index.html. On web, `setItem` already lands there. On native the durable
 * copy is in Preferences and this is only a hint — the OS may clear it, and
 * the script falls back to the system theme when it is gone.
 */
export function setFirstPaintHint(key: string, value: string): void {
  if (!isNative() || !hasLocalStorage) return;
  try {
    localStorage.setItem(key, value);
  } catch {
    // A hint only: the first frame falls back to the system theme.
  }
}

export function removeItem(key: string): Promise<void> {
  if (!isNative()) {
    if (hasLocalStorage) localStorage.removeItem(key);
    return Promise.resolve();
  }
  cache.delete(key);
  return credentialKeys.has(key) ? saveCredentials() : Preferences.remove({ key });
}

/**
 * Values for the life of this tab, or of the app process on native: gone when
 * it closes, on every platform, so they stay in the WebView's sessionStorage.
 */
export function getSessionItem(key: string): string | null {
  try {
    return sessionStorage.getItem(key);
  } catch {
    return null;
  }
}

export function setSessionItem(key: string, value: string): void {
  try {
    sessionStorage.setItem(key, value);
  } catch {
    // Storage unavailable; the value is simply not kept.
  }
}

/** Enumerate every stored key. */
export function listKeys(): string[] {
  if (!isNative()) {
    if (!hasLocalStorage) return [];
    return Object.keys(localStorage);
  }
  return Array.from(cache.keys());
}
