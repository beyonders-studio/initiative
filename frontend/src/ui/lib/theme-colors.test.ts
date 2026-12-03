import { describe, expect, it } from "vitest";

import { themeColor, themeHex } from "@/ui/lib/theme-colors";
import { BUILT_IN_THEMES } from "@/ui/theme";

describe("themeHex", () => {
  const theme = {
    ...BUILT_IN_THEMES[0],
    colors: { primary: "#2563eb", secondary: "#64748b", accent: "#f59e0b" },
  };

  it("works out Office's steps as the server's exports do", () => {
    expect(themeHex(themeColor("primary"), theme)).toBe("#2563eb");
    expect(themeHex(themeColor("primary", "lighter-80"), theme)).toBe("#d3e0fb");
    expect(themeHex(themeColor("primary", "darker-50"), theme)).toBe("#0b2f7d");
  });

  it("reads nothing else as a theme color", () => {
    expect(themeHex("theme:primary-lighter-10", theme)).toBeUndefined();
    expect(themeHex("red", theme)).toBeUndefined();
  });
});
