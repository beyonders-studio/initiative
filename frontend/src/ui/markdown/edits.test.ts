import { describe, expect, it } from "vitest";

import {
  breakLine,
  hasMark,
  indentLines,
  inFence,
  insertTable,
  linkAt,
  type MarkdownEdit,
  type MarkdownSelection,
  outdentLines,
  removeLink,
  setHeading,
  setLink,
  toggleCode,
  toggleFence,
  toggleList,
  toggleMark,
  toggleQuote,
} from "./edits";

/**
 * A field written as a string with the selection marked by `|`, so a case
 * reads as what the writer sees rather than as a pair of offsets. One `|` is a
 * caret; two mark the ends of a selection.
 */
const parse = (marked: string): MarkdownSelection => {
  const start = marked.indexOf("|");
  const end = marked.indexOf("|", start + 1);
  const value = marked.replaceAll("|", "");
  return { value, start, end: end === -1 ? start : end - 1 };
};

const render = ({ value, start, end }: MarkdownSelection) =>
  start === end
    ? `${value.slice(0, start)}|${value.slice(start)}`
    : `${value.slice(0, start)}|${value.slice(start, end)}|${value.slice(end)}`;

const run = (edit: MarkdownEdit, marked: string) => {
  const next = edit(parse(marked));
  return next && render(next);
};

const bold = toggleMark("bold");
const italic = toggleMark("italic");

describe("toggleMark", () => {
  it("wraps the selection and keeps it selected", () => {
    expect(run(bold, "hello |world|")).toBe("hello **|world|**");
  });

  it("opens empty markers with the caret between them", () => {
    expect(run(bold, "hello |")).toBe("hello **|**");
  });

  it("unwraps when the markers are inside the selection", () => {
    expect(run(bold, "hello |**world**|")).toBe("hello |world|");
  });

  it("unwraps when the markers sit just outside the selection", () => {
    expect(run(bold, "hello **|world|**")).toBe("hello |world|");
  });

  it("steps out of marked words at their end", () => {
    expect(run(bold, "a **b|** c")).toBe("a **b**| c");
    expect(run(italic, "_b|_")).toBe("_b_|");
    expect(run(bold, "a|**b**")).toBe("a**|****b**");
  });

  it("takes off a mark however it is written, and tells bold from italic", () => {
    expect(run(italic, "*|a|*")).toBe("|a|");
    expect(run(bold, "|__a__|")).toBe("|a|");
    expect(run(italic, "**|a|**")).toBe("**_|a|_**");
    expect(run(italic, "***|a|***")).toBe("**|a|**");
    expect(hasMark(parse("***|a|***"), "bold")).toBe(true);
    expect(hasMark(parse("**|a|**"), "italic")).toBe(false);
  });

  it("does not mistake the marker itself for a wrapped run", () => {
    expect(run(bold, "|**|")).toBe("**|**|**");
  });
});

describe("toggleCode", () => {
  it("uses inline code within a line", () => {
    expect(run(toggleCode, "call |render()| twice")).toBe("call `|render()|` twice");
  });

  it("fences a selection that spans lines", () => {
    expect(run(toggleCode, "|one\ntwo|")).toBe("|```\none\ntwo\n```|");
  });

  it("unfences a block that is already fenced", () => {
    expect(run(toggleCode, "|```\none\ntwo\n```|")).toBe("|one\ntwo|");
  });
});

describe("toggleFence", () => {
  it("takes the fences off the code the caret is in", () => {
    expect(run(toggleFence, "a\n```ts\non|e\n```\nb")).toBe("a\non|e\nb");
    expect(inFence(parse("```\na\n```\n|b"))).toBe(false);
  });

  it("fences code that has fences in it with longer ones", () => {
    expect(run(toggleFence, "|```\na\n```\nb|")).toBe("|````\n```\na\n```\nb\n````|");
  });
});

describe("toggleList and toggleQuote", () => {
  const bullets = toggleList("bullet");
  const numbers = toggleList("number");
  const tasks = toggleList("check");

  it("prefixes every line the selection touches", () => {
    expect(run(bullets, "on|e\ntw|o")).toBe("|- one\n- two|");
  });

  it("numbers an ordered list from one", () => {
    expect(run(numbers, "|one\ntwo\nthree|")).toBe("|1. one\n2. two\n3. three|");
  });

  it("removes the prefix when every line already has it", () => {
    expect(run(bullets, "|- one\n- two|")).toBe("|one\ntwo|");
  });

  it("starts a list from an empty field, with the caret after the marker", () => {
    expect(run(bullets, "|")).toBe("- |");
  });

  it("leaves a caret where it was on the line, so typing continues it", () => {
    expect(run(bullets, "on|e")).toBe("- on|e");
  });

  it("swaps one list kind for another rather than nesting them", () => {
    expect(run(bullets, "|- [ ] one|")).toBe("|- one|");
    expect(run(tasks, "|- one|")).toBe("|- [ ] one|");
  });

  it("treats a checklist as a checklist, not as bullets to remove", () => {
    expect(run(tasks, "|- [ ] one\n- [x] two|")).toBe("|one\ntwo|");
  });

  it("leaves blank lines inside a selection alone", () => {
    expect(run(toggleQuote, "|one\n\ntwo|")).toBe("|> one\n\n> two|");
  });

  it("does not reach the line after a selection that ends on a newline", () => {
    // Selecting a whole line takes its newline with it, and that offset is the
    // start of the next line — which the writer did not select.
    expect(run(bullets, "|one\n|two")).toBe("|- one|\ntwo");
  });

  it("only takes the prefix off when every written line has it", () => {
    expect(run(bullets, "|- one\ntwo|")).toBe("|- one\n- two|");
  });
});

describe("breakLine", () => {
  const carry = (marked: string) => run(breakLine, marked);

  it("carries a bullet down to the next line", () => {
    expect(carry("- one|")).toBe("- one\n- |");
  });

  it("counts an ordered list on", () => {
    expect(carry("1. one\n2. two|")).toBe("1. one\n2. two\n3. |");
  });

  it("carries a checklist down unticked", () => {
    expect(carry("- [x] one|")).toBe("- [x] one\n- [ ] |");
  });

  it("keeps the indent of the item it is continuing", () => {
    expect(carry("  - one|")).toBe("  - one\n  - |");
  });

  it("ends the list when the item is empty", () => {
    expect(carry("- one\n- |")).toBe("- one\n|");
  });

  it("takes the rest of the line with it when the caret is mid-item", () => {
    expect(carry("- one| two")).toBe("- one\n- | two");
  });

  it("is only a new line anywhere else, as far in as the one it ends", () => {
    expect(carry("just a sentence|")).toBe("just a sentence\n|");
    expect(carry("|- one")).toBe("\n|- one");
    expect(carry("- |one|")).toBe("- \n|");
    expect(carry("```\n  - a|\n```")).toBe("```\n  - a\n  |\n```");
  });
});

describe("setHeading", () => {
  it("sets the level of every line selected, and clears it", () => {
    expect(run(setHeading(2), "ti|tle")).toBe("## ti|tle");
    expect(run(setHeading(1), "|### one\n\ntwo|")).toBe("|# one\n\n# two|");
    expect(run(setHeading(0), "## ti|tle")).toBe("ti|tle");
  });
});

describe("indentLines and outdentLines", () => {
  it("puts an item under the one above it, and brings it out again", () => {
    expect(run(indentLines, "- a\n- b|")).toBe("- a\n  - b|");
    expect(run(indentLines, "1. a\n2. b|")).toBe("1. a\n   2. b|");
    expect(run(outdentLines, "1. a\n   2. b|")).toBe("1. a\n2. b|");
    expect(run(outdentLines, "- a|")).toBe("- a|");
  });
});

describe("links", () => {
  it("links what is selected, or the address itself", () => {
    expect(run(setLink("/a", "x"), "see |the docs|")).toBe("see [the docs](/a)|");
    expect(run(setLink("/a_(b)", "a_(b)"), "see |")).toBe("see [|a_(b)|](</a_(b)>)");
  });

  it("changes and removes the link the caret is in", () => {
    expect(linkAt(parse('a [b](</c d> "t")|'))?.url).toBe("/c d");
    expect(run(setLink("/e", ""), 'a [b|](/c "t") d')).toBe('a [b](/e "t")| d');
    expect(run(removeLink, "a [b|](/c) d")).toBe("a b| d");
  });

  it("leaves pictures and mentions alone", () => {
    for (const text of ["![a|](/b)", "@[Ada|](4)", "#task[Wat|er](3)", "a|"]) {
      expect(linkAt(parse(text))).toBeNull();
    }
  });
});

it("puts a table in on lines of its own, the caret in its first cell", () => {
  const made = insertTable(2, 2)({ value: "ab\nc", start: 1, end: 1 });
  expect(made?.value).toBe("ab\n\n|  |  |\n| --- | --- |\n|  |  |\n\nc");
  expect(made?.start).toBe("ab\n\n| ".length);
});
