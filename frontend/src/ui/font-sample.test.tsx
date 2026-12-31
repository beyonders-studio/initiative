import { act, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { FontSample } from "@/ui/font-sample";

afterEach(() => vi.unstubAllGlobals());

it("draws its words in the font once they are on screen", () => {
  let report: (entries: { isIntersecting: boolean }[]) => void = () => {};
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      constructor(callback: typeof report) {
        report = callback;
      }
      observe() {}
      disconnect() {}
    }
  );
  render(<FontSample family="Lora, serif">Lora</FontSample>);

  act(() => report([{ isIntersecting: false }]));
  expect(screen.getByText("Lora").style.fontFamily).toBe("");
  act(() => report([{ isIntersecting: true }]));
  expect(screen.getByText("Lora").style.fontFamily).toBe("Lora, serif");
});
