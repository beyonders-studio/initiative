/**
 * The color theme as the document wears it: the chosen variant's tokens, and
 * for a theme with a finish, the root attribute and `--metal` its sheen reads.
 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import records from "@/api/generated/tools.json";
import { themeCssVariables, useColorTheme } from "@/hooks/useColorTheme";
import { DEFAULT_THEME, THEMES } from "@/lib/themes";

const auth = vi.hoisted(() => ({ colorTheme: "kobold" }));

vi.mock("@/hooks/useAuth", () => ({
  useAuth: () => ({ user: { color_theme: auth.colorTheme } }),
}));
vi.mock("@/hooks/useTheme", () => ({
  useTheme: () => ({ resolvedTheme: "dark" }),
}));

afterEach(() => {
  const root = document.documentElement;
  root.removeAttribute("style");
  delete root.dataset.colorFinish;
});

describe("themeCssVariables", () => {
  it("wears the chosen variant's palette", () => {
    const mocha = THEMES.catppuccin.variants?.find((variant) => variant.id === "mocha");
    expect(themeCssVariables("catppuccin.mocha", "dark")["--background"]).toBe(
      `oklch(${mocha?.dark?.background})`
    );
    expect(themeCssVariables("catppuccin.mocha", "light")["--background"]).toBe(
      `oklch(${THEMES.catppuccin.light.background})`
    );
  });

  it("names the metal only for a theme with a finish", () => {
    expect(themeCssVariables("elemental.gold", "light")["--metal"]).toBeDefined();
    expect(themeCssVariables("nord", "light")["--metal"]).toBeUndefined();
  });
});

describe("the stylesheet's presets", () => {
  // First paint, and a page no theme is applied to, draw the default theme's.
  const css = readFileSync(resolve(__dirname, "../ui/styles.css"), "utf8");
  const block = (selector: string) => {
    const start = css.indexOf(`\n${selector} {`);
    return css.slice(start, css.indexOf("\n}", start));
  };
  const declared = (rules: string, property: string) =>
    rules.match(new RegExp(`\\n {2}${property}: ([^;]+);`))?.[1];
  // The same color however the formatter writes its numbers.
  const numbers = (value: string | undefined) => value?.match(/[\d.]+/g)?.map(Number);

  it.each([
    ["light", ":root"],
    ["dark", ".dark"],
  ] as const)("declares the default theme's %s presets and their ink", (mode, selector) => {
    const rules = block(selector);
    const theme = themeCssVariables(DEFAULT_THEME, mode);
    for (const { name, token } of records.preset_colors) {
      const value = declared(rules, `--preset-${name}`);
      // A status color is drawn from its own variable, which the theme's matches.
      // Black and white is the page's own text color, its ink the page.
      if (token === "foreground") {
        expect(value).toBe("var(--foreground)");
        expect(declared(rules, `--preset-${name}-ink`)).toBe("var(--background)");
        continue;
      }
      expect(numbers(value)).toEqual(numbers(theme[`--preset-${name}`]));
      expect(numbers(declared(rules, `--preset-${name}-ink`))).toEqual(
        numbers(theme[`--preset-${name}-ink`])
      );
    }
  });

  it("declares each preset's highlight", () => {
    const rules = block(":root");
    for (const { name } of records.preset_colors) {
      expect(declared(rules, `--preset-${name}-soft`)).toContain(`var(--preset-${name})`);
    }
  });
});

describe("useColorTheme", () => {
  it("sets the finish on the root and takes it off again", () => {
    const root = document.documentElement;
    auth.colorTheme = "elemental.obsidian";
    const { rerender } = renderHook(() => useColorTheme());
    expect(root.dataset.colorFinish).toBe("metallic");
    expect(root.style.getPropertyValue("--metal")).not.toBe("");

    auth.colorTheme = "nord";
    rerender();
    expect(root.dataset.colorFinish).toBeUndefined();
    expect(root.style.getPropertyValue("--metal")).toBe("");
  });
});
