import userEvent from "@testing-library/user-event";
import { vi } from "vitest";

/** Press what asks for a file of this device's, and choose `file`. */
export const chooseFile = async (press: () => Promise<void>, file: File) => {
  let asked: HTMLInputElement | undefined;
  const click = vi.spyOn(HTMLInputElement.prototype, "click").mockImplementation(function (
    this: HTMLInputElement
  ) {
    asked = this;
  });
  await press();
  click.mockRestore();
  if (!asked) throw new Error("No file was asked for");
  await userEvent.upload(asked, file);
};
