import { readFileSync, renameSync, writeFileSync } from "node:fs";
import { join } from "node:path";

import { app, safeStorage } from "./app.mjs";

interface Kept {
  value: string;
  encrypted: boolean;
}

const credentialsFile = () => join(app.getPath("userData"), "credentials.json");

/**
 * Keeps one value for the page, the account's credentials, in a file only the
 * person's account on this computer can read. Windows encrypts it, and Linux
 * does where the desktop has a keyring. A Mac asks for the keychain password
 * after every update of an app without an Apple developer signature, which
 * this one doesn't have, so there the file stays as it is.
 */
export class SecureStorage {
  static __capacitorElectronPlugin = { name: "SecureStorage", methods: ["get", "set"] };

  async get(): Promise<{ value?: string }> {
    let file: string;
    try {
      file = readFileSync(credentialsFile(), "utf8");
    } catch {
      return {};
    }
    const { value, encrypted } = JSON.parse(file) as Kept;
    return { value: encrypted ? safeStorage.decryptString(Buffer.from(value, "base64")) : value };
  }

  async set({ value }: { value: string }) {
    const encrypted = process.platform !== "darwin" && safeStorage.isEncryptionAvailable();
    const kept: Kept = {
      value: encrypted ? safeStorage.encryptString(value).toString("base64") : value,
      encrypted,
    };
    // Whole before it takes the old file's place, so a cut-off write loses nothing.
    const next = `${credentialsFile()}.new`;
    writeFileSync(next, JSON.stringify(kept), { mode: 0o600 });
    renameSync(next, credentialsFile());
  }
}
