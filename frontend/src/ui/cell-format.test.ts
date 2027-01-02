import { describe, expect, it } from "vitest";

import {
  borderAfterPreset,
  type CellStyle,
  cellInk,
  cssColorToHex,
  NO_LINE,
  pickCellStyle,
  portableStyle,
  presetDraws,
  sanitizeStyle,
  styleFromCss,
  styleToCss,
} from "@/ui/cell-format";
import { themeHex } from "@/ui/lib/theme-colors";
import { BUILT_IN_THEMES } from "@/ui/theme";

/** The inline style an element ends up with once `css` is set on it. */
const inline = (css: string): CSSStyleDeclaration => {
  const element = document.createElement("td");
  element.setAttribute("style", css);
  return element.style;
};

describe("sanitizeStyle", () => {
  it("keeps valid props, lowercases hex, clamps font size and drops the rest", () => {
    expect(
      sanitizeStyle({
        bold: true,
        italic: false,
        underline: true,
        valign: "top",
        fontSize: 999,
        color: "#AABBCC",
        fill: "not-a-color",
        align: "diagonal",
        squiggly: true,
      })
    ).toEqual({
      bold: true,
      italic: false,
      underline: true,
      valign: "top",
      fontSize: 96,
      color: "#aabbcc",
    });
    expect(sanitizeStyle({ valign: "sideways", fontSize: 3 })).toEqual({ fontSize: 6 });
    expect(sanitizeStyle({ align: "weird", color: "rebeccapurple" })).toBeUndefined();
    expect(sanitizeStyle("nope")).toBeUndefined();
  });

  it("keeps a preset by name, and transparency on a fill alone", () => {
    expect(sanitizeStyle({ color: "Blue", fill: "#FFF7CC80" })).toEqual({
      color: "blue",
      fill: "#fff7cc80",
    });
    expect(sanitizeStyle({ color: "#11223380" })).toBeUndefined();
    expect(styleToCss({ color: "blue" })).toEqual({ color: "var(--preset-blue)" });
    // Out of the app, a preset is the hex it draws on a light page.
    expect(portableStyle({ color: "blue", fill: "#fff7cc80" }).color).toMatch(/^#[0-9a-f]{6}$/);
  });

  it("keeps a cell style by name, and a theme color by its role and step", () => {
    const kept = { style: "good", fill: "theme:accent-lighter-80" };
    expect(sanitizeStyle(kept)).toEqual(kept);
    for (const color of ["theme:accent-10", "theme:accent-", "theme:constructor"]) {
      expect(sanitizeStyle({ style: "shiny", color })).toBeUndefined();
    }
  });

  it("keeps a font a cell can quote", () => {
    expect(sanitizeStyle({ fontFamily: "Georgia" })).toEqual({ fontFamily: "Georgia" });
    for (const fontFamily of ['Arial", red', "Back\\slash", "Line\nbreak", "  ", "x".repeat(65)]) {
      expect(sanitizeStyle({ fontFamily })).toBeUndefined();
    }
  });

  it("keeps each valid border edge on its own", () => {
    const style = sanitizeStyle({
      border: {
        top: { style: "MEDIUM", color: "#ABCDEF" },
        right: { style: "medium", color: "#ABCDEF" },
        bottom: { style: "thin", color: "rebeccapurple" },
        left: { style: "dotted", color: "#123456" },
        diagonal: { style: "thin", color: "#000000" },
      },
    });
    expect(style?.border).toEqual({
      right: { style: "medium", color: "#abcdef" },
      left: { style: "dotted", color: "#123456" },
    });
    expect(sanitizeStyle({ border: { top: { style: "nope", color: "x" } } })).toBeUndefined();
  });
});

describe("styleToCss", () => {
  it("maps only the set properties", () => {
    expect(styleToCss({})).toEqual({});
    expect(
      styleToCss({
        bold: true,
        underline: true,
        strike: true,
        align: "right",
        valign: "bottom",
        fill: "#fff000",
        fontSize: 18,
      })
    ).toEqual({
      fontWeight: 600,
      textDecorationLine: "underline line-through",
      textAlign: "right",
      verticalAlign: "bottom",
      alignItems: "flex-end",
      backgroundColor: "#fff000",
      fontSize: "18px",
    });
  });

  it("draws an offered font by its family, and any other by its name", () => {
    expect(styleToCss({ fontFamily: "Georgia" })).toEqual({
      fontFamily: 'Georgia, "Gelasio Variable", serif',
    });
    expect(styleToCss({ fontFamily: "Aptos" })).toEqual({ fontFamily: '"Aptos", sans-serif' });
  });

  it("draws a brand role in the community's font for it", () => {
    expect(styleToCss({ fontFamily: "brand:body" })).toEqual({ fontFamily: "var(--brand-body)" });
    expect(styleToCss({ fontFamily: "brand:title" })).toEqual({
      fontFamily: '"brand:title", sans-serif',
    });
  });

  it("renders per-edge borders, widths by line style", () => {
    expect(
      styleToCss({
        border: {
          top: { style: "thin", color: "#475569" },
          right: { style: "double", color: "#0000ff" },
          bottom: { style: "thick", color: "#ff0000" },
          left: { style: "dashed", color: "#00ff00" },
        },
      })
    ).toEqual({
      borderTop: "1px solid #475569",
      borderRight: "3px double #0000ff",
      borderBottom: "3px solid #ff0000",
      borderLeft: "1px dashed #00ff00",
    });
  });

  it("copies a cell style's look into the cells it is picked for", () => {
    // In place of their own formatting, which a later change then edits.
    expect(pickCellStyle("heading-1")).toEqual({
      style: "heading-1",
      fontFamily: "brand:heading",
      fontSize: 20,
      bold: true,
      color: "theme:primary",
      border: { bottom: { style: "thick", color: "theme:primary" } },
    });
    // Copied out of the app, the look is spelled out in the theme's hexes.
    const [classic] = BUILT_IN_THEMES;
    expect(portableStyle({ ...pickCellStyle("primary-20"), bold: true }, classic)).toEqual({
      bold: true,
      fill: themeHex("theme:primary-lighter-80", classic),
    });
  });
});

describe("styleFromCss", () => {
  it("reads back everything styleToCss writes", () => {
    const style: CellStyle = {
      bold: true,
      italic: true,
      underline: true,
      strike: true,
      color: "#123456",
      fill: "#fff7cc",
      align: "center",
      valign: "middle",
      fontSize: 18,
      fontFamily: "Georgia",
      border: {
        top: { style: "thin", color: "#475569" },
        right: { style: "medium", color: "#000000" },
        bottom: { style: "double", color: "#ff0000" },
        left: NO_LINE,
      },
    };
    const element = document.createElement("td");
    Object.assign(element.style, styleToCss(style));
    expect(styleFromCss(element.style)).toEqual(style);
  });

  it("reads what other apps write, and nothing from a bare cell", () => {
    expect(
      styleFromCss(
        inline(
          "font-weight: bold; font-size: 12pt; color: rgb(255, 0, 0); background-color: #FC0;" +
            " text-align: start; border-bottom: 0.5pt solid windowtext;" +
            " border-left: none; border-right: 0pt solid #000000; font-family: Arial, sans-serif"
        )
      )
    ).toEqual({
      bold: true,
      fontSize: 16,
      color: "#ff0000",
      fill: "#ffcc00",
      fontFamily: "Arial",
      border: { right: NO_LINE, bottom: { style: "thin", color: "#000000" }, left: NO_LINE },
    });
    expect(styleFromCss(inline(""))).toBeUndefined();
    expect(styleFromCss(inline("color: rgb(0, 0, 0); background-color: #fff"))).toBeUndefined();
  });
});

describe("cssColorToHex", () => {
  it("reads hex and rgb(), and nothing transparent or named", () => {
    expect(cssColorToHex("#ABCDEF")).toBe("#abcdef");
    expect(cssColorToHex("#abc")).toBe("#aabbcc");
    expect(cssColorToHex("rgb(255, 247, 204)")).toBe("#fff7cc");
    expect(cssColorToHex("rgba(0, 0, 0, 0.5)")).toBe("#000000");
    expect(cssColorToHex("rgba(0, 0, 0, 0)")).toBeUndefined();
    expect(cssColorToHex("red")).toBeUndefined();
    expect(cssColorToHex("")).toBeUndefined();
  });
});

describe("borderAfterPreset", () => {
  const edge = { style: "thin", color: "#475569" } as const;
  const old = { style: "thick", color: "#000000" } as const;
  const inside = { top: false, right: false, bottom: false, left: false };
  const corner = { top: true, right: false, bottom: false, left: true };
  const only = { top: true, right: true, bottom: true, left: true };

  it("sets or clears every side", () => {
    const cell = { border: { top: old }, onEdge: corner };
    expect(borderAfterPreset("all", edge, cell, true)).toEqual({
      top: edge,
      right: edge,
      bottom: edge,
      left: edge,
    });
    expect(borderAfterPreset("none", edge, cell, false)).toBeUndefined();
  });

  it("draws the box round the block and clears inside it", () => {
    const border = { right: old };
    expect(borderAfterPreset("outer", edge, { border, onEdge: corner }, true)).toEqual({
      top: edge,
      left: edge,
    });
    expect(borderAfterPreset("outer", edge, { border, onEdge: inside }, true)).toBeUndefined();
  });

  it("draws the lines inside the block, and not round it", () => {
    const cell = { border: { top: old }, onEdge: corner };
    expect(borderAfterPreset("inside", edge, cell, true)).toEqual({
      top: old,
      right: edge,
      bottom: edge,
    });
    expect(borderAfterPreset("insideVertical", edge, cell, true)).toEqual({
      top: old,
      right: edge,
    });
  });

  it("turns one side on or off and keeps the others", () => {
    const cell = { border: { top: old }, onEdge: only };
    expect(presetDraws("bottom", [cell])).toBe(true);
    expect(borderAfterPreset("bottom", edge, cell, true)).toEqual({ top: old, bottom: edge });
    expect(presetDraws("top", [cell])).toBe(false);
    expect(borderAfterPreset("top", edge, cell, false)).toBeUndefined();
  });
});

describe("cellInk", () => {
  it("reads on the fill, whatever color the fill is kept as", () => {
    expect(cellInk({ fill: "#ffffff" })).toBe("#0F172A");
    expect(cellInk({ fill: "#1e3a5f" })).toBe("#FFFFFF");
    expect(cellInk({ fill: "yellow" })).toBe("var(--preset-yellow-ink)");
    expect(cellInk({ fill: "theme:primary-lighter-80" })).toBe(
      "var(--theme-primary-lighter-80-ink)"
    );
  });

  it("is none with no fill, and reads on the page through a see-through one", () => {
    expect(cellInk({ color: "#123456" })).toBeUndefined();
    expect(cellInk({ fill: "#66666680" })).toContain(
      "color-mix(in srgb, #666666 50%, var(--background))"
    );
  });

  it("is never in the CSS a copied cell carries", () => {
    expect(styleToCss({ fill: "#ffffff" })).toEqual({ backgroundColor: "#ffffff" });
  });
});
