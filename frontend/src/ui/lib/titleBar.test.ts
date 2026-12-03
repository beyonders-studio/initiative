import { renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { useCollisionPadding } from "./titleBar";

const lendOverlay = (height: number) => {
  const overlay = Object.assign(new EventTarget(), {
    visible: true,
    getTitlebarAreaRect: () => new DOMRect(0, 0, 800, height),
  });
  Object.defineProperty(navigator, "windowControlsOverlay", {
    value: overlay,
    configurable: true,
  });
};

describe("useCollisionPadding", () => {
  afterEach(() => {
    Reflect.deleteProperty(navigator, "windowControlsOverlay");
  });

  it("keeps a pop-up's own padding where the window draws its own title bar", () => {
    expect(renderHook(() => useCollisionPadding(8)).result.current).toBe(8);
  });

  it("adds the title bar's height at the top of whatever padding it was given", () => {
    lendOverlay(32);
    expect(renderHook(() => useCollisionPadding()).result.current).toEqual({
      top: 32,
      right: 0,
      bottom: 0,
      left: 0,
    });
    expect(renderHook(() => useCollisionPadding(8)).result.current).toEqual({
      top: 40,
      right: 8,
      bottom: 8,
      left: 8,
    });
    expect(renderHook(() => useCollisionPadding({ left: 4 })).result.current).toEqual({
      left: 4,
      top: 32,
    });
  });
});
