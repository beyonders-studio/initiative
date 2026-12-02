import { describe, expect, it } from "vitest";

import { forgetPhoneWidgets, phoneWidgetsInTurn } from "./phoneWidgets";

describe("phoneWidgetsInTurn", () => {
  it("runs jobs in the order asked, and a sign-out ends the ones begun before it", async () => {
    const done: string[] = [];
    let release = () => {};
    const first = phoneWidgetsInTurn(async (current) => {
      await new Promise<void>((resolve) => {
        release = resolve;
      });
      done.push(current() ? "first wrote" : "first stopped");
    });
    const second = phoneWidgetsInTurn(async () => {
      done.push("second");
    });
    forgetPhoneWidgets();
    const after = phoneWidgetsInTurn(async (current) => {
      done.push(current() ? "after wrote" : "after stopped");
    });
    await Promise.resolve();
    release();
    await Promise.all([first, second, after]);
    expect(done).toEqual(["first stopped", "second", "after wrote"]);
  });
});
