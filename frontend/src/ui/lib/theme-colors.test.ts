import { describe, expect, it } from "vitest";

import { host } from "@/ui/host";
import { ACCENT_ROLES, themeColor, themeColorsOf, themeHex } from "@/ui/lib/theme-colors";
import { BUILT_IN_THEMES, themeVariables } from "@/ui/theme";

/** WCAG 2's contrast between two hexes. */
const contrastRatio = (a: string, b: string): number => {
  const [dark, light] = [a, b]
    .map((hex) => {
      const [r, g, blue] = [1, 3, 5]
        .map((at) => Number.parseInt(hex.slice(at, at + 2), 16) / 255)
        .map((part) => (part <= 0.04045 ? part / 12.92 : ((part + 0.055) / 1.055) ** 2.4));
      return 0.2126 * r + 0.7152 * g + 0.0722 * blue;
    })
    .sort((x, y) => x - y);
  return (light + 0.05) / (dark + 0.05);
};

describe("themeHex", () => {
  const theme = {
    ...BUILT_IN_THEMES[0],
    colors: themeColorsOf({ primary: "#2563eb", secondary: "#64748b", accent: "#f59e0b" }),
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

describe("a theme's twelve colors", () => {
  it("are the brand's three and the rest worked out from them", () => {
    const colors = themeColorsOf({ primary: "#2563eb", secondary: "#64748b", accent: "#f59e0b" });
    expect(Object.keys(colors)).toHaveLength(12);
    expect(colors.accent4).toBe(themeHex("theme:primary-lighter-40", { colors }));
    expect(colors.light1).toBe("#ffffff");
  });

  it("are drawn with every step a color may be kept as", () => {
    const variables = themeVariables({ theme: BUILT_IN_THEMES[0], brand: false });
    for (const { role, steps } of host.themeSlots) {
      for (const step of Object.keys(steps)) {
        expect(variables).toHaveProperty(`--theme-${role}-${step}`, expect.stringMatching(/^#/));
      }
    }
  });

  it("read on white paper and on a dark page in every built-in theme", () => {
    for (const { colors } of BUILT_IN_THEMES) {
      for (const role of [...ACCENT_ROLES, "hyperlink", "followed"] as const) {
        expect(contrastRatio(colors[role], "#ffffff")).toBeGreaterThanOrEqual(3);
        expect(contrastRatio(colors[role], "#020618")).toBeGreaterThanOrEqual(3);
      }
    }
  });
});
