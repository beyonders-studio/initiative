import { registerPlugin } from "@capacitor/core";

export interface SecureStoragePlugin {
  /**
   * The one value this app keeps with the device's own protection: the Keychain on iOS, a
   * Keystore key on Android, the computer's secret store on desktop. Absent when nothing is
   * kept; rejects when the device can't open what it holds.
   */
  get(): Promise<{ value?: string }>;
  set(options: { value: string }): Promise<void>;
}

const SecureStorage = registerPlugin<SecureStoragePlugin>("SecureStorage");

export default SecureStorage;
