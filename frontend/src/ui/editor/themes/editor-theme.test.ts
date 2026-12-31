import { describe, expect, it } from "vitest";

import { editorTheme } from "./editor-theme";

const list = editorTheme.list ?? {};
const classesOf = (value: unknown): string[] =>
  typeof value === "string"
    ? value.split(/\s+/)
    : Array.isArray(value)
      ? value.flatMap(classesOf)
      : value && typeof value === "object"
        ? Object.values(value).flatMap(classesOf)
        : [];

describe("editorTheme lists", () => {
  // Every level of a nested list is indented by what the theme sets, so space
  // on both sides would take twice the width a level needs, and a few levels
  // down a phone has a word a line left.
  it("indents from the start side only", () => {
    const bothOrEnd = classesOf(list).filter((c) =>
      /^!?-?(m|p)(x|e|r)-/.test(c.replace(/^[\w-]+:/, ""))
    );
    expect(bothOrEnd).toEqual([]);
  });

  // The checkbox sits in the start padding, so in a right-to-left list it has
  // to move to the right with it, or wrapped lines run under it.
  it("places the checkbox on the start side", () => {
    const physical = classesOf([list.listitemChecked, list.listitemUnchecked]).filter((c) =>
      /^(before|after):(left|right)-/.test(c)
    );
    expect(physical).toEqual([]);
  });

  it("indents a level once, on the list rather than its items", () => {
    expect(classesOf(list.ul)).toContain("ps-8");
    expect(classesOf(list.ol)).toContain("ps-8");
    expect(classesOf(list.listitem)).toEqual([]);
    // A check list's item holding a nested list takes its checkbox's padding
    // too; it must not add it to the nested list's indent.
    expect(classesOf(list.nested?.listitem)).toContain("!ps-0");
  });
});
