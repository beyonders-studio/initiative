import { mkdtempSync, readFileSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { expect, it, vi } from "vitest";

const electron = vi.hoisted(() => ({ userData: "", available: true }));

vi.mock("./app.mjs", () => ({
  app: { getPath: () => electron.userData },
  safeStorage: {
    isEncryptionAvailable: () => electron.available,
    encryptString: (text: string) => Buffer.from([...text].reverse().join("")),
    decryptString: (data: Buffer) => [...data.toString()].reverse().join(""),
  },
}));

import { SecureStorage } from "./secureStorage.mjs";

it("encrypts the credentials where the computer can, and reads back either form", async () => {
  electron.userData = mkdtempSync(join(tmpdir(), "initiative-credentials-"));
  const file = join(electron.userData, "credentials.json");
  const platform = vi.spyOn(process, "platform", "get").mockReturnValue("linux");
  const storage = new SecureStorage();
  expect(await storage.get()).toEqual({});

  // Linux without a keyring.
  electron.available = false;
  await storage.set({ value: "rt-1" });
  expect(statSync(file).mode & 0o777).toBe(0o600);

  electron.available = true;
  expect(await storage.get()).toEqual({ value: "rt-1" });
  await storage.set({ value: "rt-2" });
  expect(readFileSync(file, "utf8")).not.toContain("rt-2");
  expect(await storage.get()).toEqual({ value: "rt-2" });

  // A Mac app without a developer signature leaves the keychain alone.
  platform.mockReturnValue("darwin");
  await storage.set({ value: "rt-3" });
  expect(readFileSync(file, "utf8")).toContain("rt-3");
  expect(await storage.get()).toEqual({ value: "rt-3" });
});
