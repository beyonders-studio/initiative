import { describe, expect, it } from "vitest";

import { linkSearch } from "./pluginLink";

describe("linkSearch", () => {
  it("keeps the settings a vendor's link fills in, and nothing else", () => {
    expect(
      linkSearch({ "settings.shop": "acme", "settings.": "x", next: "/", shop: "other" })
    ).toEqual({ settings: { shop: "acme" } });
  });

  it("reads a store named in digits as written, and this app's own navigation", () => {
    expect(linkSearch({ "settings.shop": 1234 })).toEqual({ settings: { shop: "1234" } });
    expect(linkSearch({ settings: { shop: "acme", bad: { nested: 1 } } })).toEqual({
      settings: { shop: "acme" },
    });
    expect(linkSearch({})).toEqual({});
  });
});
