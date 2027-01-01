import { buildEditorFromExtensions } from "@lexical/extension";
import { cleanup } from "@testing-library/react";
import { defineExtension } from "lexical";
import { expect, it } from "vitest";

import { renderWithProviders } from "@/__tests__/helpers/render";
import { FACES } from "@/lib/remarkProse";
import { BLOCKED_URL, sanitizeUrl } from "@/ui/lib/safeUrl";
import { richTextExtension } from "@/ui/rich-text/extension";
import { MORE_FORMATS, RICH_TEXT_FORMATS, RichTextDocument } from "@/ui/rich-text/markdown";
import { pictureExtension, pictureTransformer } from "@/ui/rich-text/picture";

import { Markdown } from "./Markdown";
import { mentionExtension, mentionTransformer } from "./mentionNode";

/** What the editor makes of `markdown`: as it keeps it, and with every block
 *  written anew. */
const through = (markdown: string) => {
  const safe = (url: string) => sanitizeUrl(url) !== BLOCKED_URL;
  const reading = {
    formats: new Set([...RICH_TEXT_FORMATS, ...MORE_FORMATS]),
    transformers: [mentionTransformer, pictureTransformer(safe)],
    safe,
    plain: FACES,
  };
  const open = (settled: boolean) => {
    const document = new RichTextDocument(reading);
    const editor = buildEditorFromExtensions(
      richTextExtension({
        document,
        markdown,
        reading,
        singleLine: false,
        editable: true,
        extension: defineExtension({
          name: "test",
          dependencies: [mentionExtension, pictureExtension],
        }),
      })
    );
    editor.update(() => {}, { discrete: true });
    if (settled) editor.read(() => document.$settle());
    const text = editor.read(() => document.$read());
    editor.dispose();
    return text;
  };
  return { kept: open(true), anew: open(false) };
};

const shown = (markdown: string) => {
  const { container } = renderWithProviders(
    <Markdown content={markdown} surface="comment" mentions onChange={() => {}} />
  );
  // Space between the elements of a block isn't drawn.
  const html = (container.querySelector("[data-written]")?.innerHTML ?? "")
    .replace(/>\s+</g, "><")
    .replace(/\s+(?=<\/?(?:li|ul|ol|p)\b)/g, "");
  cleanup();
  return html;
};

it.each([
  "One line\nand another\n\nA new *paragraph*, **bold _both_** and ~~gone~~ `co*de`.",
  "a  \nb\\\nc",
  "# Plan\n\nTitle\n---\n\n### Small ###",
  "- one\n- two\n  - under\n    1. deeper\n  - again\n- three\n  lines",
  "1. a\n2. b\n\n3) c\n\n7. from seven",
  "- [ ] to do\n- [x] done **well**\n  - [ ] under @[](4)",
  "* star\n* list\n\n- another",
  "> Said\n- b",
  "> # T\nafter\n\n> lazy\non",
  "> Said\n> twice\n>\n> - a\n> - b\n\n> > within",
  "```ts\nconst a = `1`;\n\n  indented\n```\n\nafter\n\n    code by spaces",
  "@[](4) and @[Ada]() see #task[Ship *it* \\[now\\]](3), (#wiki-page[Home](8)) and a@[x](1)",
  "![shot](/uploads/9/a.png) beside\n![two](/uploads/9/b.png)",
  '![away](https://a.test/x.png) [site](https://a.test/b_(c) "Title") https://a.test/x_y_z <https://b.test>',
  "www.a.test** https://a.test/b_*",
  "snake_case_name 2 * 3 * 4 \\*not\\* &amp; 1\\. x",
  ">_<\n\nhello ¯\\_(ツ)_/¯ *_*",
])("is kept to the letter, and reads the same written anew: %j", (markdown) => {
  const { kept, anew } = through(markdown);
  expect(kept).toBe(markdown);
  expect(shown(anew)).toBe(shown(markdown));
});

it.each([
  "| a | b |\n|---|---|\n| 1 | 2 |",
  "<details>\n<summary>x</summary>\n</details>",
  "---",
  "- a\n\n  > quoted in a list",
  "[a][1] ![b][1]\n\n[1]: /uploads/9/a.png",
])("keeps what it can't hold as it is written: %j", (markdown) => {
  expect(through(markdown).kept).toBe(markdown);
});
