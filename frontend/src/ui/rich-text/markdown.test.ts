import { CodeNode } from "@lexical/code";
import { $isLinkNode, LinkNode } from "@lexical/link";
import {
  $createListItemNode,
  $createListNode,
  $getTaskListItemChecked,
  $isListItemNode,
  $isListNode,
  ListItemNode,
  ListNode,
} from "@lexical/list";
import { HeadingNode, QuoteContainerNode } from "@lexical/rich-text";
import { $isTableNode } from "@lexical/table";
import {
  $createLineBreakNode,
  $createParagraphNode,
  $createTextNode,
  $getRoot,
  $isElementNode,
  $isLineBreakNode,
  $isTextNode,
  createEditor,
  type ElementNode,
  type LexicalNode,
} from "lexical";
import { describe, expect, it } from "vitest";

import {
  MORE_FORMATS,
  type Reading,
  RICH_TEXT_FORMATS,
  RichTextDocument,
  type RichTextFormat,
} from "./markdown";
import { MarkdownNode, SourceNode } from "./source";
import { $rowsOf, TABLE_NODES } from "./table";

const reading = (formats: readonly RichTextFormat[] = RICH_TEXT_FORMATS): Reading => ({
  formats: new Set(formats),
  transformers: [],
  safe: (url) => !url.startsWith("javascript:"),
  plain: formats.length > RICH_TEXT_FORMATS.length ? [">_<", "¯\\_(ツ)_/¯"] : undefined,
});
const ALL = [...RICH_TEXT_FORMATS, ...MORE_FORMATS];

/** An editor shown `markdown`. */
const open = (markdown: string, formats?: readonly RichTextFormat[]) => {
  const editor = createEditor({
    nodes: [
      HeadingNode,
      LinkNode,
      ListNode,
      ListItemNode,
      QuoteContainerNode,
      CodeNode,
      SourceNode,
      MarkdownNode,
      ...TABLE_NODES,
    ],
    onError: (error) => {
      throw error;
    },
  });
  const document = new RichTextDocument(reading(formats));
  editor.update(() => document.$show(markdown), { discrete: true });
  editor.read(() => document.$settle());
  return { editor, document };
};

/** Words as HTML would have them, to compare at a glance. */
const $words = (parent: LexicalNode): string => {
  if ($isLineBreakNode(parent)) return "\n";
  if ($isTextNode(parent)) {
    const look = `${parent.hasFormat("bold") ? "B" : ""}${parent.hasFormat("italic") ? "I" : ""}`;
    return look ? `<${look}>${parent.getTextContent()}</>` : parent.getTextContent();
  }
  const words = $isElementNode(parent) ? parent.getChildren().map($words).join("") : "";
  if (!$isLinkNode(parent)) return words;
  const title = parent.getTitle();
  return `[${words}](${parent.getURL()}${title ? ` ${title}` : ""})`;
};
const read = (markdown: string, formats?: readonly RichTextFormat[]) =>
  open(markdown, formats).editor.read(() =>
    $getRoot()
      .getChildren()
      .filter($isElementNode)
      .filter((node) => !node.isEmpty())
      .map((node) => {
        if (node instanceof ListNode)
          return [node.getListType(), ...node.getChildren().map($words)];
        return node instanceof HeadingNode ? [node.getTag(), $words(node)] : $words(node);
      })
  );

describe("Markdown as it is read", () => {
  it.each([
    ["**Water**: hot\n_Time_: 3 min", ["<B>Water</>: hot\n<I>Time</>: 3 min"]],
    ["**Note:**&#115;tir", ["<B>Note:</>stir"]],
    ["**a _b_** _c_", ["<B>a </><BI>b</> <I>c</>"]],
    ["***a***", ["<BI>a</>"]],
    ["snake_case_name 2 * 3 * 4", ["snake_case_name 2 * 3 * 4"]],
    // An empty line in a paragraph, and a break with nothing after it.
    ["a\n\\\nb&#10;", ["a\n\nb\n"]],
    ["a  \nb\\\nc", ["a\nb\nc"]],
    ["2 \\* 3 \\[x\\] \\_y\\_ \\\\ \\<b> \\&amp; &amp;", ["2 * 3 [x] _y_ \\ <b> &amp; &"]],
    ["1\\. a\n\\- b\n\\# c", ["1. a\n- b\n# c"]],
    [
      '[**There**](<https://a.test/b_(c)> "The \\"one\\"")',
      ['[<B>There</>](https://a.test/b_(c) The "one")'],
    ],
    [
      "Look\\![here](/p) <https://a.test/x>",
      ["Look![here](/p) [https://a.test/x](https://a.test/x)"],
    ],
    ["**see [a](/b)**", ["<B>see </>[<B>a</>](/b)"]],
    ["### Steps ##\nGo.\n\nTitle\n===", [["h3", "Steps"], "Go.", ["h1", "Title"]]],
    [
      "- one\n- two\n  lines\n\n* b",
      [
        ["bullet", "one", "two\nlines"],
        ["bullet", "b"],
      ],
    ],
    [
      "1. a\n2. b\n\n1) c",
      [
        ["number", "a", "b"],
        ["number", "c"],
      ],
    ],
  ])("%j", (markdown, blocks) => {
    expect(read(markdown)).toEqual(blocks);
  });

  it.each([
    "| a | b |\n|---|---|\n| **1** | 2 |",
    "see ![a](/b.png)",
    "use `**a**`",
    "```\na\n\n# b\n```",
    "> a\n> b",
    "a<br>b",
    "---",
    "~~a~~",
    "- a\n  - b",
    "- a\n\n  b",
    "3. a\n4. b",
    "[](/a)",
    "[a](javascript:b)",
  ])("has what it can't hold as it is written: %j", (markdown) => {
    expect(read(markdown)).toEqual([markdown]);
  });

  it("has a format that isn't offered as it is written", () => {
    expect(read("# a\n\n- b\n\n**c** _d_ [e](/f)", ["bold"])).toEqual([
      "# a",
      "- b",
      "<B>c</> _d_ [e](/f)",
    ]);
  });
});

interface Run {
  text: string;
  bold?: boolean;
  italic?: boolean;
}
const $append = <T extends ElementNode>(parent: T, runs: readonly Run[]): T => {
  for (const { text, bold, italic } of runs) {
    for (const [at, line] of text.split("\n").entries()) {
      if (at > 0) parent.append($createLineBreakNode());
      const node = $createTextNode(line);
      if (bold) node.toggleFormat("bold");
      if (italic) node.toggleFormat("italic");
      if (line) parent.append(node);
    }
  }
  return parent;
};
/** The Markdown after `change` in an editor shown `markdown`. */
const edited = (
  markdown: string,
  change: () => void = () => {},
  formats?: readonly RichTextFormat[]
) => {
  const { editor, document } = open(markdown, formats);
  editor.update(change, { discrete: true });
  return editor.read(() => document.$read());
};
const write = (...runs: Run[]) =>
  edited("", () => void $getRoot().clear().append($append($createParagraphNode(), runs)));

/** Each character with its look, but for spaces: one at a line's end is left
 *  off, and the look of any other can't be seen. */
const letters = (runs: readonly Run[]) => {
  const each = runs.flatMap(({ text, bold, italic }) =>
    Array.from(text, (char) => [
      char,
      /\s/.test(char) ? "" : `${bold ? "B" : ""}${italic ? "I" : ""}`,
    ])
  );
  const beside = (at: number, step: number) => {
    let pos = at;
    while (each[pos]?.[0] === " ") pos += step;
    return each[pos]?.[0] ?? "\n";
  };
  return each.filter(
    ([char], at) => char !== " " || (beside(at, -1) !== "\n" && beside(at, 1) !== "\n")
  );
};
const $letters = (markdown: string) => {
  const blocks = $getRoot().getChildren().filter($isElementNode);
  expect(
    blocks.map((node) => node.getType()),
    markdown
  ).toEqual(["paragraph"]);
  return letters(
    blocks[0].getChildren().map((node) => ({
      text: node.getTextContent(),
      bold: $isTextNode(node) && node.hasFormat("bold"),
      italic: $isTextNode(node) && node.hasFormat("italic"),
    }))
  );
};
const lettersOf = (markdown: string) => open(markdown).editor.read(() => $letters(markdown));

it("ends a quote at a block after it, and not at a line that runs on", () => {
  expect(read("> a\nb\n> c\n# d")).toEqual(["> a\nb\n> c", ["h1", "d"]]);
  expect(read("> a\n<em>b</em>\n<div>c</div>")).toEqual(["> a\n<em>b</em>", "<div>c</div>"]);
});

describe("Markdown as it is written", () => {
  const looks = [{}, { bold: true }, { italic: true }, { bold: true, italic: true }];
  it.each(looks)("reads back the same wherever marks meet, from %j", (one) => {
    const pieces = [
      "a",
      " a",
      "a ",
      "(a)",
      ":",
      " ",
      "a\n",
      "*",
      "&",
      "amp;",
      "1. ",
      "~~",
      "é",
      "🍵",
    ];
    const wrong: string[] = [];
    // One editor for them all: there are thousands.
    const { editor, document } = open("");
    const now = { discrete: true } as const;
    for (const two of looks) {
      for (const three of looks) {
        for (const first of pieces) {
          for (const second of pieces) {
            const runs = [
              { text: first, ...one },
              { text: second, ...two },
              { text: "b", ...three },
            ];
            editor.update(
              () => void $getRoot().clear().append($append($createParagraphNode(), runs)),
              now
            );
            const markdown = editor.read(() => document.$read());
            editor.update(() => document.$show(markdown), now);
            const read = editor.read(() => $letters(markdown));
            if (JSON.stringify(read) !== JSON.stringify(letters(runs))) {
              wrong.push(`${JSON.stringify(runs)} as ${JSON.stringify(markdown)}`);
            }
          }
        }
      }
    }
    expect(wrong).toEqual([]);
  });

  it.each([
    "# a",
    "- a",
    "1. a\n> b",
    "---",
    "a|b\n-|-",
    "a\n| - |",
    "a\n===",
    "<b>&amp;`c`",
    "\n\n",
    "!",
    "[a](/b)",
    "&#38; \\&amp;",
    "```\na",
    "\u00a0a\u00a0",
    "https://a.test/b_c_d",
    "<https://a.test>",
  ])("writes characters that would read as marks as themselves: %j", (text) => {
    expect(lettersOf(write({ text })), write({ text })).toEqual(letters([{ text }]));
  });

  it("keeps a `!` and a link after it apart", () => {
    expect(edited("Look\\![here](/p?a&amp;b) x", addToLast)).toBe("Look\\![here](/p?a&b)changed");
  });

  it("keeps a heading's line breaks, and a backslash before one", () => {
    const more = () =>
      void $append($getRoot().getChildren().filter($isElementNode)[0], [{ text: "\\\n\nb" }]);
    const markdown = edited("# a", more);
    expect(markdown).toBe("# a\\\\&#10;&#10;b");
    expect(read(markdown)).toEqual([["h1", "a\\\n\nb"]]);
  });

  it("keeps two lists in a row apart", () => {
    const lists = (...kinds: ("bullet" | "number")[]) =>
      edited("", () => {
        const root = $getRoot().clear();
        for (const kind of kinds) {
          const item = $append($createListItemNode(), [{ text: "a" }]);
          root.append($createListNode(kind).append(item), $createParagraphNode());
        }
      });
    expect(lists("bullet", "bullet", "bullet")).toBe("- a\n\n* a\n\n- a");
    expect(lists("number", "number")).toBe("1. a\n\n1) a");
  });
});

const addToLast = () => {
  const text = $getRoot().getLastDescendant();
  if ($isTextNode(text)) text.setTextContent("changed");
};

describe("Markdown through the editor", () => {
  const all = [
    "__Water__: hot\n*Time*: 3 min  ",
    "Title\n---",
    "| a |\n|---|\n| b |",
    "* one\n* two\n\n- a\n- b",
    "```\ncode\n\n\nmore\n```",
    "**Note:**&#115;tir [x](/a)[y](/a)",
  ].join("\n\n");

  it("is to the letter what it was while nothing changed", () => {
    for (const markdown of [all, "", "\n", ` ${all}\n\n`, "1. a\n\n1) b"]) {
      expect(edited(markdown)).toBe(markdown);
    }
  });

  it("changes only the block that changed", () => {
    expect(edited(`${all}\n\nend`, addToLast)).toBe(`${all}\n\nchanged`);
    expect(edited("> a\n\n`b`", addToLast)).toBe("> a\n\nchanged");
    expect(edited("* a\n\n`b`", addToLast)).toBe("* a\n\nchanged");
    expect(edited("```\r\na\r\n\r\nb\r\n```\r\n\r\nc", addToLast)).toBe(
      "```\r\na\r\n\r\nb\r\n```\n\nchanged"
    );
    // A line's HTML is more of the quote or the paragraph before it.
    for (const before of ["> a\n<em>b</em>", "a\n<em>b</em>", "> a\n\n<div>\nb\n</div>"]) {
      expect(edited(`${before}\n\nc`, addToLast)).toBe(`${before}\n\nchanged`);
    }
    // Code left open would take in what comes after it.
    const more = () => void $getRoot().append($append($createParagraphNode(), [{ text: "b" }]));
    expect(edited("| a |\n|---|", more)).toBe("| a |\n|---|\n\nb");
    expect(edited("```\na", more)).toBe("\\`\\`\\`\na\n\nb");
  });
});

/** A node with what it holds, as it is drawn. */
const $outline = (node: LexicalNode): unknown => {
  if ($isTextNode(node)) {
    const looks = (["bold", "italic", "strikethrough", "code"] as const).filter((each) =>
      node.hasFormat(each)
    );
    return looks.length ? { [looks.join(" ")]: node.getTextContent() } : node.getTextContent();
  }
  if ($isLineBreakNode(node)) return "\n";
  if (!$isElementNode(node)) return node.getType();
  const held = node.getChildren().map($outline);
  if ($isListNode(node)) {
    const start = node.getStart();
    return { [`${node.getListType()}${start === 1 ? "" : ` ${start}`}`]: held };
  }
  if ($isListItemNode(node)) {
    const checked = $getTaskListItemChecked(node);
    return checked === undefined ? held : [checked, ...held];
  }
  return { [node.getType()]: held };
};
const outline = (markdown: string) =>
  open(markdown, ALL).editor.read(() => $getRoot().getChildren().map($outline));
/** What is written for all of `markdown`'s blocks, as if each had changed. */
const rewritten = (markdown: string) => {
  const editor = open(markdown, ALL);
  const document = new RichTextDocument(reading(ALL));
  return editor.editor.read(() => document.$read());
};

describe("the formats an app asks for", () => {
  it.each([
    ["~~a~~ ~b~", [{ paragraph: [{ strikethrough: "a" }, " ", { strikethrough: "b" }] }]],
    ["`**a** &amp;` ``b`c``", [{ paragraph: [{ code: "**a** &amp;" }, " ", { code: "b`c" }] }]],
    ["**`a`** `b\nc`", [{ paragraph: [{ "bold code": "a" }, " ", { code: "b c" }] }]],
    ["```ts\na\n\n# b\n```", [{ code: ["a", "\n", "\n", "# b"] }]],
    ["    a\n      b", [{ code: ["a", "\n", "  b"] }]],
    ["~~~\n```\n~~~", [{ code: ["```"] }]],
    [
      "> a\n> b\n>\n> - c\n>\n> > d",
      [
        {
          "quote-container": [
            { paragraph: ["a", "\n", "b"] },
            { bullet: [["c"]] },
            { "quote-container": [{ paragraph: ["d"] }] },
          ],
        },
      ],
    ],
    ["> a\n\n> b", ["a", "b"].map((each) => ({ "quote-container": [{ paragraph: [each] }] }))],
    [
      "- [ ] a\n- [x] b\n- [X] c",
      [
        {
          check: [
            [false, "a"],
            [true, "b"],
            [true, "c"],
          ],
        },
      ],
    ],
    ["- [ ] a\n- b\n- \\[ ] c", [{ bullet: [[false, "a"], ["b"], ["[ ] c"]] }]],
    [
      "- a\n  - b\n    1. c\n- d",
      [{ bullet: [["a"], [{ bullet: [["b"], [{ number: [["c"]] }]] }], ["d"]] }],
    ],
    [
      "1. [x] a\n   - b\n   1. c",
      [{ number: [[true, "a"], [{ bullet: [["b"]] }], [{ number: [["c"]] }]] }],
    ],
    ["- a\n\n  b\n  - c", [{ bullet: [["a", "\n", "\n", "b"], [{ bullet: [["c"]] }]] }]],
    ["3. a\n4. b", [{ "number 3": [["a"], ["b"]] }]],
    ["- a\n\n  3. b", [{ bullet: [["a"], [{ "number 3": [["b"]] }]] }]],
    [">_< hm ¯\\_(ツ)_/¯", [{ paragraph: [">_< hm ¯\\_(ツ)_/¯"] }]],
    [
      "see https://a.test/b_c_d?e=*f* (www.a.test/~g/~h) a_b@c.test",
      [{ paragraph: ["see https://a.test/b_c_d?e=*f* (www.a.test/~g/~h) a_b@c.test"] }],
    ],
  ])("are read, and written to read the same: %j", (markdown, blocks) => {
    expect(outline(markdown)).toEqual(blocks);
    expect(outline(rewritten(markdown)), rewritten(markdown)).toEqual(blocks);
    expect(edited(markdown, undefined, ALL)).toBe(markdown);
  });

  it.each([
    [
      "| a | b |\n|---|---|\n| **1** | 2 |",
      [
        ["a", "b"],
        [{ bold: "1" }, "2"],
      ],
    ],
    [
      "a | b\n:-: | --:\n1",
      [
        ["a", "b"],
        ["1", ""],
      ],
    ],
    ["| a |\n|---|\n| b \\| `c\\|d` \\\\ |", [["a"], ["b | c|d \\"]]],
    ["|  |\n|---|\n| - b |", [[""], ["- b"]]],
  ])("draw a table, and write one that reads the same: %j", (markdown, cells) => {
    const $cells = () => {
      const [table] = $getRoot().getChildren();
      if (!$isTableNode(table)) return null;
      return $rowsOf(table).map((row) =>
        row.map((cell) => {
          const [line] = cell.getChildren();
          const held = $isElementNode(line) ? line.getChildren().map($outline) : [];
          return held.length === 1 ? held[0] : cell.getTextContent();
        })
      );
    };
    const shown = open(markdown, ALL);
    expect(shown.editor.read($cells)).toEqual(cells);
    expect(open(rewritten(markdown), ALL).editor.read($cells)).toEqual(cells);
    expect(rewritten(rewritten(markdown))).toBe(rewritten(markdown));
    expect(edited(markdown, undefined, ALL)).toBe(markdown);
  });

  it("have a link to an address between `<>` as one", () => {
    const markdown = "[a](<https://a.test/b_(c)>) b";
    for (const written of [markdown, rewritten(markdown)]) {
      expect(read(written, ALL)).toEqual(["[a](https://a.test/b_(c)) b"]);
    }
  });

  it("write a table as most do, with its columns' sides", () => {
    expect(rewritten("a|b|c\n:-|:-:|-:\n1|2")).toBe(
      "| a | b | c |\n| --- | :---: | ---: |\n| 1 | 2 |  |"
    );
  });

  it.each([
    "| a |\n|---|\n| b | c |",
    "| a | b |\n|---|",
    "<details>\nb\n</details>",
    "---",
    "- - a",
  ])("leave the rest as it is written: %j", (markdown) => {
    expect(read(markdown, ALL)).toEqual([markdown]);
    expect(read(rewritten(markdown), ALL)).toEqual([markdown]);
  });

  it("keep a table that isn't drawn a table as its Markdown is changed", () => {
    const addRow = () => {
      const table = $getRoot().getChildren().find($isElementNode);
      table?.append($createLineBreakNode(), $createTextNode("| *c* | 1\\|2 |"));
    };
    const table = "| a | b |\n|---|---|\n| **1** | 2 |";
    const undrawn = ALL.filter((format) => format !== "table");
    expect(edited(`${table}\n\nend`, addRow, undrawn)).toBe(`${table}\n| *c* | 1\\|2 |\n\nend`);
    expect(edited(`> ${table.replaceAll("\n", "\n> ")}\n\nend`, addToLast, ALL)).toBe(
      `> ${table.replaceAll("\n", "\n> ")}\n\nchanged`
    );
  });

  it("leave a list with code in it as it is written", () => {
    const markdown = "- a\n  ```\n  b\n  ```";
    expect(read(markdown, ALL)).toEqual([markdown]);
  });

  it("are written as most write them", () => {
    for (const markdown of [
      "~~a~~ `b` https://a.test/b_c_d",
      "> a\n>\n> - b",
      "- [ ] a\n- [x] b",
      "- a\n  - b\n    - c\n- d",
      "1. a\n   1. b\n2. c",
      "```js\na\n```",
      "- a\n  - b\n\n  * c",
    ]) {
      expect(rewritten(markdown)).toBe(markdown);
    }
  });
});
