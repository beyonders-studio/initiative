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
