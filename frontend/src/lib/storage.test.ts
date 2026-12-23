import { beforeEach, describe, expect, it, vi } from "vitest";

/** Preferences as the native plugin keeps it: one store per group, and a
 *  current group set by `configure`. */
const groups = vi.hoisted(() => {
  const stores = new Map<string, Map<string, string>>();
  let current = "CapacitorStorage";
  const store = () => {
    if (!stores.has(current)) stores.set(current, new Map());
    return stores.get(current) as Map<string, string>;
  };
  return {
    stores,
    Preferences: {
      configure: async ({ group }: { group: string }) => {
        current = group;
      },
      keys: async () => ({ keys: [...store().keys()] }),
      get: async ({ key }: { key: string }) => ({ value: store().get(key) ?? null }),
      set: async ({ key, value }: { key: string; value: string }) => {
        store().set(key, value);
      },
      remove: async ({ key }: { key: string }) => {
        store().delete(key);
      },
      clear: async () => store().clear(),
    },
  };
});

const secure = vi.hoisted(() => ({ value: undefined as string | undefined, fails: false }));

vi.mock("@capacitor/core", () => ({ Capacitor: { isNativePlatform: () => true } }));
vi.mock("@capacitor/preferences", () => ({ Preferences: groups.Preferences }));
vi.mock("@/plugins/secureStorage", () => ({
  default: {
    get: async () => {
      if (secure.fails) throw new Error("unreadable");
      return { value: secure.value };
    },
    set: async ({ value }: { value: string }) => {
      if (secure.fails) throw new Error("unwritable");
      secure.value = value;
    },
  },
}));

import { CREDENTIAL_KEYS } from "./storage";

const SERVER_URL = "http://192.168.1.20:8173/api/v1";
const { refreshToken, offlineSession } = CREDENTIAL_KEYS;
const preferences = (group: string) => Object.fromEntries(groups.stores.get(group) ?? []);

/** Opens the app: the module as a new process has it, over what the device kept. */
const launch = async () => {
  vi.resetModules();
  const storage = await import("./storage");
  await storage.initStorage();
  return storage;
};

describe("native storage", () => {
  beforeEach(() => {
    groups.stores.clear();
    groups.stores.set("CapacitorStorage", new Map([["initiative-server-url", SERVER_URL]]));
    secure.value = undefined;
    secure.fails = false;
  });

  it("moves credentials to secure storage once, and keeps them there", async () => {
    groups.stores.set("InitiativeCredentials", new Map([[refreshToken, "rt-1"]]));

    const first = await launch();
    expect(first.getItem(refreshToken)).toBe("rt-1");
    expect(preferences("InitiativeCredentials")).toEqual({});

    await first.setItem(refreshToken, "rt-2");
    await first.setItem(offlineSession, "session");
    await first.removeItem(offlineSession);
    await first.setItem("initiative-theme", "dark");
    expect(JSON.parse(secure.value ?? "")).toEqual({ [refreshToken]: "rt-2" });

    const second = await launch();
    expect(second.getItem(refreshToken)).toBe("rt-2");
    expect(second.getItem(offlineSession)).toBeNull();
    expect(second.getItem("initiative-server-url")).toBe(SERVER_URL);
    expect(preferences("CapacitorStorage")).toEqual({
      "initiative-server-url": SERVER_URL,
      "initiative-theme": "dark",
      "initiative-credentials-secured": "true",
    });
  });

  it("keeps the old copy until secure storage takes the credentials", async () => {
    groups.stores.set("InitiativeCredentials", new Map([[refreshToken, "rt-1"]]));
    secure.fails = true;

    const first = await launch();
    expect(first.getItem(refreshToken)).toBe("rt-1");
    expect(preferences("InitiativeCredentials")).toEqual({ [refreshToken]: "rt-1" });

    secure.fails = false;
    await first.setItem(refreshToken, "rt-2");
    expect(preferences("InitiativeCredentials")).toEqual({});
    expect((await launch()).getItem(refreshToken)).toBe("rt-2");
  });

  it("starts a reinstalled app signed out, whatever the device still holds", async () => {
    secure.value = JSON.stringify({ [refreshToken]: "rt-before" });

    const { getItem } = await launch();

    expect(getItem(refreshToken)).toBeNull();
    expect(secure.value).toBe("{}");
  });

  it("opens signed out when the device can't read what it kept", async () => {
    await launch();
    secure.fails = true;

    const { getItem } = await launch();

    expect(getItem(refreshToken)).toBeNull();
    expect(getItem("initiative-server-url")).toBe(SERVER_URL);
  });
});
