import { describe, expect, it } from "vitest";

import records from "@/api/generated/tools.json";
import { contrastRatio, hex, parseOklch } from "@/lib/oklch";
import {
  type ColorToken,
  DEFAULT_THEME,
  getThemeList,
  resolveThemeChoice,
  THEMES,
  type ThemeColors,
  themeChoiceId,
  variantPalettes,
} from "@/lib/themes";

/** Text the app sets on each surface, held to WCAG AA for body text (4.5:1). */
const TEXT_PAIRS: [ColorToken, ColorToken][] = [
  ["foreground", "background"],
  ["foreground", "card"],
  ["foreground", "popover"],
  ["foreground", "secondary"],
  ["foreground", "muted"],
  ["foreground", "accent"],
  ["cardForeground", "card"],
  ["popoverForeground", "popover"],
  ["secondaryForeground", "secondary"],
  ["accentForeground", "accent"],
  ["mutedForeground", "background"],
  ["mutedForeground", "card"],
  ["mutedForeground", "popover"],
  ["mutedForeground", "muted"],
  // A hovered row keeps its muted line.
  ["mutedForeground", "accent"],
  ["sidebarForeground", "sidebar"],
  ["sidebarAccentForeground", "sidebarAccent"],
  ["sidebarPrimaryForeground", "sidebarPrimary"],
  // Error messages.
  ["red", "background"],
  ["red", "card"],
];

/** Focus rings, held to the 3:1 WCAG asks of a control's outline. */
const OUTLINE_PAIRS: [ColorToken, ColorToken][] = [
  ["ring", "background"],
  ["ring", "card"],
];

/**
 * Every palette a person can wear: each theme in each of its variants, both
 * modes, once each (Catppuccin's flavors share one Latte).
 */
const seen = new Set<ThemeColors>();
const palettes = getThemeList().flatMap((theme) =>
  (theme.variants ?? [undefined]).flatMap((variant) => {
    const { light, dark } = variantPalettes(theme, variant);
    const name = variant ? `${theme.id}.${variant.id}` : theme.id;
    return [
      { name: `${name} light`, mode: "light" as const, colors: light },
      { name: `${name} dark`, mode: "dark" as const, colors: dark },
    ].filter(({ colors }) => !seen.has(colors) && seen.add(colors));
  })
);

describe("theme contrast", () => {
  it.each(palettes)("$name carries readable text", ({ colors }) => {
    const failing = TEXT_PAIRS.map(([text, surface]) => ({
      pair: `${text} on ${surface}`,
      ratio: contrastRatio(colors[text], colors[surface], colors.background),
    })).filter(({ ratio }) => ratio < 4.5);
    expect(failing).toEqual([]);
  });

  it.each(palettes)("$name shows its focus ring", ({ colors }) => {
    const failing = OUTLINE_PAIRS.map(([outline, surface]) => ({
      pair: `${outline} on ${surface}`,
      ratio: contrastRatio(colors[outline], colors[surface], colors.background),
    })).filter(({ ratio }) => ratio < 3);
    expect(failing).toEqual([]);
  });

  it.each(palettes)(
    "$name keeps a destructive button's white label readable",
    ({ mode, colors }) => {
      // The button is solid in light mode and 60% over the page in dark (ui/button.tsx).
      const ratio =
        mode === "light"
          ? contrastRatio("1 0 0", colors.red)
          : contrastRatio("1 0 0", `${colors.red} / 60%`, colors.background);
      expect(ratio).toBeGreaterThanOrEqual(4.5);
    }
  );
});

/** `share` of `top` over `bottom`, mixed in OKLab as the stylesheet's `color-mix` mixes. */
const mix = (top: string, bottom: string, share: number): string => {
  const lab = (token: string) => {
    const { l, c, h } = parseOklch(token);
    const radians = (h * Math.PI) / 180;
    return [l, c * Math.cos(radians), c * Math.sin(radians)];
  };
  const under = lab(bottom);
  const [l, a, b] = lab(top).map((value, i) => value * share + under[i] * (1 - share));
  return `${l} ${Math.hypot(a, b)} ${(Math.atan2(b, a) * 180) / Math.PI}`;
};

describe("theme presets", () => {
  const names = records.preset_colors.map((preset) => preset.name);

  it.each(palettes)("$name declares every preset", ({ colors }) => {
    expect(Object.keys(colors.presets).sort()).toEqual([...names].sort());
  });

  it.each(palettes)("$name shows each preset on its surfaces", ({ colors }) => {
    // A preset's dot or line carries meaning, so it is held to WCAG's 3:1.
    const failing = Object.entries(colors.presets).flatMap(([name, token]) =>
      (["background", "card", "popover"] as const)
        .map((surface) => ({
          pair: `${name} on ${surface}`,
          ratio: contrastRatio(token, colors[surface]),
        }))
        .filter(({ ratio }) => ratio < 3)
    );
    expect(failing).toEqual([]);
  });

  it.each(palettes)("$name keeps text readable on each preset's highlight", ({ colors }) => {
    // --preset-<name>-soft in styles.css: a quarter of the preset over the page.
    const failing = Object.entries(colors.presets)
      .map(([name, token]) => ({
        name,
        ratio: contrastRatio(colors.foreground, mix(token, colors.background, 0.25)),
      }))
      .filter(({ ratio }) => ratio < 4.5);
    expect(failing).toEqual([]);
  });

  it("draws the default theme's presets as tools.json says, red as its destructive color", () => {
    for (const mode of ["light", "dark"] as const) {
      const colors = THEMES[DEFAULT_THEME][mode];
      for (const preset of records.preset_colors) {
        expect(colors.presets[preset.name]).toBe(
          preset.name === "red"
            ? colors.red
            : preset.name === "contrast"
              ? colors.foreground
              : hex(preset[mode])
        );
      }
    }
  });

  it("ties red and black and white to each palette's own colors", () => {
    for (const { colors } of palettes) {
      expect(colors.presets.red).toBe(colors.red);
      expect(colors.presets.contrast).toBe(colors.foreground);
    }
  });
});

describe("resolveThemeChoice", () => {
  it("wears a theme's default variant for its bare id", () => {
    const choice = resolveThemeChoice("catppuccin");
    expect(choice.variant?.id).toBe("macchiato");
    expect(choice.dark).toBe(THEMES.catppuccin.dark);
  });

  it("swaps only the palette a variant replaces", () => {
    const choice = resolveThemeChoice("catppuccin.mocha");
    expect(choice.variant?.id).toBe("mocha");
    expect(choice.light).toBe(THEMES.catppuccin.light);
    expect(choice.dark).not.toEqual(THEMES.catppuccin.dark);
  });

  it("swaps both palettes for a variant that names both", () => {
    const gold = resolveThemeChoice("elemental.gold");
    const copper = resolveThemeChoice("elemental");
    expect(gold.light).not.toEqual(copper.light);
    expect(gold.dark).not.toEqual(copper.dark);
  });

  it("falls back to the theme's default for an unknown variant", () => {
    expect(resolveThemeChoice("elemental.tin").variant?.id).toBe("copper");
  });

  it("falls back to the default theme for an unknown id", () => {
    expect(resolveThemeChoice("displacer").theme.id).toBe(DEFAULT_THEME);
    expect(resolveThemeChoice(null).theme.id).toBe(DEFAULT_THEME);
  });
});

describe("themeChoiceId", () => {
  it("stores the default variant as the bare theme id", () => {
    expect(themeChoiceId(THEMES.catppuccin, "macchiato")).toBe("catppuccin");
    expect(themeChoiceId(THEMES.kobold)).toBe("kobold");
  });

  it("stores another variant after a dot, within the column's 50 characters", () => {
    expect(themeChoiceId(THEMES.elemental, "obsidian")).toBe("elemental.obsidian");
    for (const theme of getThemeList()) {
      for (const variant of theme.variants ?? []) {
        expect(themeChoiceId(theme, variant.id).length).toBeLessThanOrEqual(50);
      }
    }
  });
});
