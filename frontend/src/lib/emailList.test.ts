import { expect, it } from "vitest";

import { parseEmailList } from "@/lib/emailList";

it("reads a pasted list, with names, once per address", () => {
  expect(
    parseEmailList(
      "ada@example.com, Sam Lee <sam@example.com>;\nADA@example.com kit@example.com nope"
    )
  ).toEqual({
    emails: ["ADA@example.com", "sam@example.com", "kit@example.com"],
    invalid: ["nope"],
  });
});

it("loses nobody when named and bare addresses share a line", () => {
  expect(
    parseEmailList('"Doe, Ada" <ada@example.com> sam@example.com Kit <kit@example.com> Lou <>')
  ).toEqual({
    emails: ["ada@example.com", "sam@example.com", "kit@example.com"],
    invalid: ["Lou <>"],
  });
});
