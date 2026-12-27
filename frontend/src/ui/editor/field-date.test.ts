import { describe, expect, it } from "vitest";

import { dateFormats, writeDate } from "@/ui/editor/field-date";

const AT = new Date(2026, 11, 5, 16, 7);

describe("dates in a document", () => {
  it("are written in Word's pictures, in their own language", () => {
    const written = (format: string, lang = "en") => writeDate({ format, lang }, AT);
    expect(written("dddd, MMMM d, yyyy")).toBe("Saturday, December 5, 2026");
    expect(written("ddd dd/MM/yy")).toBe("Sat 05/12/26");
    expect(written("h:mm AM/PM")).toBe("4:07 PM");
    expect(written("d 'de' MMMM 'de' yyyy", "es")).toBe("5 de diciembre de 2026");
    expect(written("dddd, d. MMMM yyyy", "de")).toBe("Samstag, 5. Dezember 2026");
    // What a file from elsewhere holds never stops the page.
    expect(written("yyyy 'open xx QQ")).toBe("2026 open xx QQ");
  });

  it("differ from each other in every language", () => {
    for (const lang of ["en", "de", "es", "fr"]) {
      const all = dateFormats(lang).map((format) => writeDate({ format, lang }, AT));
      expect(new Set(all).size).toBe(all.length);
    }
  });
});
