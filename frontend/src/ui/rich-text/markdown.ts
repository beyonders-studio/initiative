/**
 * The Markdown a rich text holds: paragraphs, headings, flat lists, links,
 * bold and italic.
 *
 * Lexical reads and writes what is within a line: the marks, links, escapes
 * and characters' codes. Its reading of whole documents leaves out line breaks
 * and takes a table, code or a quote apart, so the blocks are found here, and
 * each one's words given to Lexical.
 *
 * **What can't be held** (a table, a picture, code, a quote, a list in a list,
 * or a format the editor doesn't offer) is shown as the characters it is
 * written in. Nothing is dropped.
 */

import { $isLinkNode, type LinkNode } from "@lexical/link";
import {
  $createListItemNode,
  $createListNode,
  $isListItemNode,
  $isListNode,
  type ListNode,
} from "@lexical/list";
import {
  $convertToMarkdownString,
  $generateNodesFromMarkdownString,
  BOLD_ITALIC_STAR,
  BOLD_ITALIC_UNDERSCORE,
  BOLD_STAR,
  BOLD_UNDERSCORE,
  type ElementTransformer,
  ITALIC_STAR,
  ITALIC_UNDERSCORE,
  LINK,
  type TextMatchTransformer,
  type Transformer,
} from "@lexical/markdown";
import { $createHeadingNode, $isHeadingNode, type HeadingTagType } from "@lexical/rich-text";
import {
  $createLineBreakNode,
  $createParagraphNode,
  $createTextNode,
  $getRoot,
  $isElementNode,
  $isTextNode,
  type ElementNode,
  type LexicalNode,
  type NodeKey,
} from "lexical";

export const RICH_TEXT_FORMATS = ["bold", "italic", "link", "heading", "list"] as const;
export type RichTextFormat = (typeof RICH_TEXT_FORMATS)[number];

export interface Reading {
  formats: ReadonlySet<RichTextFormat>;
  /** How the app's own nodes are written. */
  transformers: readonly TextMatchTransformer[];
  /** Whether a link may go to an address. */
  safe: (url: string) => boolean;
}

/** The marks for the formats offered, the longest first. */
export const marksFor = (formats: ReadonlySet<RichTextFormat>): Transformer[] => [
  ...(formats.has("bold") && formats.has("italic")
    ? [BOLD_ITALIC_STAR, BOLD_ITALIC_UNDERSCORE]
    : []),
  ...(formats.has("bold") ? [BOLD_STAR, BOLD_UNDERSCORE] : []),
  // The first of a format's is what it is written with.
  ...(formats.has("italic") ? [ITALIC_UNDERSCORE, ITALIC_STAR] : []),
  ...(formats.has("link") ? [LINK] : []),
];

// Reading the words in a block.

/** A line break while Lexical reads the words on both its sides as one line:
 *  a space to Markdown, and no character a text has. */
const BREAK = "\f";

const SCHEME = "[a-zA-Z][a-zA-Z\\d+.-]{1,31}:";
/** Not where a link's own address starts. */
const WORDS = "(?<!\\]\\([ \\t\\n]*)";
/** What is read before the marks are: an escape, code, a picture, an address
 *  between `<>`, a tag, a character's name and a line's end. */
const FIRST = new RegExp(
  [
    "\\\\[!-/:-@[-`{-~]",
    "(?<code>(?<ticks>`+)(?!`)[^]*?[^`]\\k<ticks>(?!`)|`+)",
    "(?<picture>!\\[(?:\\\\.|[^\\]\\\\])*\\]\\((?:\\\\.|[^()\\\\]|\\([^()]*\\))*\\))",
    `${WORDS}<(?<address>${SCHEME}[^<>\\s]*|[^\\s<>@]+@[a-zA-Z\\d-]+(?:\\.[a-zA-Z\\d-]+)*)>`,
    `${WORDS}(?<tag><(?:/?[a-zA-Z]|[!?])[^<>]*>)`,
    "(?<name>&[a-zA-Z][a-zA-Z\\d]{1,31};)",
    "(?<end> *\\\\?\\n[ \\t]*)",
  ].join("|"),
  "y"
);

const escaped = (text: string) => text.replace(/[!-/:-@[-`{-~]/g, "\\$&");
const sticky = ({ importRegExp, regExp }: TextMatchTransformer) => {
  const { source, flags } = importRegExp ?? regExp;
  return new RegExp(source, `${flags.replace(/[gy]/g, "")}y`);
};

/** `text` as Lexical reads it right: on one line, with what it would take for
 *  marks, and isn't, escaped. */
const prepared = (text: string, { formats, transformers }: Reading) => {
  const tokens = transformers.map(sticky);
  let ready = "";
  for (let at = 0; at < text.length; ) {
    const find = (each: RegExp) => {
      each.lastIndex = at;
      return each.exec(text);
    };
    const token = tokens.map(find).find((each) => each?.[0])?.[0];
    const found = token ? null : find(FIRST);
    const groups: Partial<Record<string, string>> = found?.groups ?? {};
    const { code, picture, tag, address, name, end } = groups;
    const taken = token ?? found?.[0] ?? text[at];
    if (end) ready += BREAK;
    else if (name) {
      const area = document.createElement("textarea");
      area.innerHTML = name;
      ready += area.value === name ? escaped(name) : `&#${area.value.codePointAt(0)};`;
    } else if (address && formats.has("link")) {
      const url = address.includes(":") ? address : `mailto:${address}`;
      ready += `[${escaped(address)}](<${url}>)`;
    } else ready += code || picture || tag || address ? escaped(taken) : taken;
    at += taken.length;
  }
  return ready;
};

const $append = (parent: ElementNode, text: string) => {
  for (const [at, line] of text.split("\n").entries()) {
    if (at > 0) parent.append($createLineBreakNode());
    if (line) parent.append($createTextNode(line));
  }
};

/** Leave a link's words where it was. */
export const $unlink = (link: LinkNode) => {
  for (const child of link.getChildren()) link.insertBefore(child);
  link.remove();
};

/** Make each line break within `parent` one, and a link that can't be one the
 *  characters it is written in. */
const $settleWords = (parent: ElementNode, safe: Reading["safe"]) => {
  for (const node of parent.getChildren()) {
    if ($isTextNode(node) && node.isSimpleText() && /[\f\n]/.test(node.getTextContent())) {
      for (const [at, line] of node
        .getTextContent()
        .split(/[\f\n]/)
        .entries()) {
        if (at > 0) node.insertBefore($createLineBreakNode());
        if (!line) continue;
        node.insertBefore($createTextNode(line).setFormat(node.getFormat()));
      }
      node.remove();
    } else if ($isLinkNode(node)) {
      $settleWords(node, safe);
      if (node.getTitle()?.includes(BREAK)) {
        node.setTitle((node.getTitle() ?? "").replaceAll(BREAK, "\n"));
      }
      if (safe(node.getURL()) && node.getTextContent().trim()) continue;
      node.insertBefore($createTextNode("["));
      node.insertAfter($createTextNode(`](${node.getURL()})`));
      $unlink(node);
    }
  }
};

const $appendWords = <T extends ElementNode>(parent: T, text: string, reading: Reading): T => {
  const transformers = [...reading.transformers, ...marksFor(reading.formats)];
  const [line] = $generateNodesFromMarkdownString(prepared(text, reading), transformers);
  if ($isElementNode(line)) parent.append(...line.getChildren());
  $settleWords(parent, reading.safe);
  return parent;
};

// Reading the blocks.

const HEADING = /^ {0,3}(#{1,6})(?:[ \t]+(.*?))??(?:[ \t]+#+)?[ \t]*$/;
const RULE = /^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$/;
const UNDERLINE = /^ {0,3}(=+|-+)[ \t]*$/;
const FENCE = /^ {0,3}(`{3,}(?=[^`]*$)|~{3,})/;
const QUOTE = /^ {0,3}>/;
const HTML = new RegExp(`^ {0,3}<(?!${SCHEME}|[^<>\\s]+@)[a-zA-Z/!?]`);
/** The HTML that ends a paragraph: a block's. Any other, as `<em>`, runs on in it. */
const HTML_BLOCK =
  /^ {0,3}<(?:[!?]|\/?(?:address|article|aside|base|basefont|blockquote|body|caption|center|col|colgroup|dd|details|dialog|dir|div|dl|dt|fieldset|figcaption|figure|footer|form|frame|frameset|h[1-6]|head|header|hr|html|iframe|legend|li|link|main|menu|menuitem|nav|noframes|ol|optgroup|option|p|param|pre|script|search|section|style|summary|table|tbody|td|textarea|tfoot|th|thead|title|tr|track|ul)(?=[\s/>]|$))/i;
const ITEM = /^( {0,3})([-+*]|(\d{1,9})([.)]))(?:([ \t]+)(.*))?$/;
const COLUMNS = /^ {0,3}(?=.*[|:])\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)*\|?[ \t]*$/;

const blank = (line: string) => !line.trim();
const indented = (line: string) => /^(?: {4}| {0,3}\t)/.test(line);

/** Whether `line` starts a block of its own where a paragraph is under way. */
const interrupts = (line: string) => {
  if (indented(line)) return false;
  const item = ITEM.exec(line);
  return (
    [HEADING, RULE, FENCE, QUOTE, HTML_BLOCK].some((each) => each.test(line)) ||
    (item !== null && Boolean(item[6]?.trim()) && (!item[3] || Number(item[3]) === 1))
  );
};

/** What a block is, and the words it holds: a list's, each item's. */
interface Found {
  kind: "paragraph" | "literal" | "bullet" | "number" | HeadingTagType;
  words: string[];
  end: number;
}

/** The list at `at`: `literal` where it isn't a flat one from 1. */
const findList = (lines: string[], at: number, first: RegExpExecArray): Found => {
  const sign = first[4] ?? first[2];
  const items: string[][] = [];
  let holds = !first[3] || Number(first[3]) === 1;
  let end = at;
  let offset = 0;
  for (let pos = at; pos < lines.length; pos += 1) {
    const line = lines[pos];
    if (blank(line)) continue;
    const gap = pos > end;
    const indent = /^ */.exec(line.replace(/\t/g, "    "))?.[0].length ?? 0;
    const item = ITEM.exec(line);
    const last = items.at(-1);
    const empty = !last?.some(Boolean);
    if (last && indent >= offset && !(gap && empty)) {
      // Within the item: more of its text, or a block of its own.
      const inner = line.trimStart();
      if (gap || interrupts(inner) || UNDERLINE.test(inner)) holds = false;
      last.push(inner);
    } else if (item && !RULE.test(line) && (item[4] ?? item[2]) === sign) {
      const text = item[6] ?? "";
      const spaces = (item[5] ?? " ").replace(/\t/g, "    ").length;
      if (text && (spaces > 4 || interrupts(text) || ITEM.test(text))) holds = false;
      offset = item[1].length + item[2].length + (text ? spaces : 1);
      items.push([text]);
    } else if (last && !gap && !empty && !interrupts(line)) {
      // A line of the item's that isn't indented with it.
      last.push(line.trim());
    } else break;
    end = pos + 1;
  }
  const words = items.map((item) => item.join("\n").trim());
  return { kind: !holds ? "literal" : first[3] ? "number" : "bullet", words, end };
};

const findBlock = (lines: string[], at: number): Found => {
  const line = lines[at];
  const until = (ends: (each: string) => boolean) => {
    const found = lines.findIndex((each, index) => index > at && ends(each));
    return found < 0 ? lines.length : found;
  };
  const literal = (end: number): Found => ({ kind: "literal", words: [], end });

  if (indented(line)) return literal(until((each) => !blank(each) && !indented(each)));
  const fence = FENCE.exec(line)?.[1];
  if (fence) {
    const closes = new RegExp(`^ {0,3}${fence[0]}{${fence.length},}[ \\t]*$`);
    return literal(Math.min(lines.length, until((each) => closes.test(each)) + 1));
  }
  const heading = HEADING.exec(line);
  if (heading) {
    const kind = `h${heading[1].length}` as HeadingTagType;
    return { kind, words: [(heading[2] ?? "").trim()], end: at + 1 };
  }
  if (RULE.test(line)) return literal(at + 1);
  if (QUOTE.test(line)) {
    return literal(until((each) => blank(each) || (!QUOTE.test(each) && interrupts(each))));
  }
  if (HTML.test(line)) return literal(until(blank));
  const item = ITEM.exec(line);
  if (item) return findList(lines, at, item);
  if (line.includes("|") && COLUMNS.test(lines[at + 1] ?? "")) {
    return literal(until((each) => blank(each) || interrupts(each)));
  }
  const end = until((each) => blank(each) || interrupts(each) || UNDERLINE.test(each));
  const words = [lines.slice(at, end).join("\n").trim()];
  const under = UNDERLINE.exec(lines[end] ?? "")?.[1];
  return under
    ? { kind: under[0] === "=" ? "h1" : "h2", words, end: end + 1 }
    : { kind: "paragraph", words, end };
};

/** `markdown`'s lines, each but the last followed by what ends it. */
const withEnds = (markdown: string) => markdown.split(/(\r\n?|[\n\v\f])/);
const linesIn = (markdown: string) => withEnds(markdown).filter((_, at) => at % 2 === 0);

/** The blocks `markdown` holds, each as a node with the Markdown it is from. */
export const $readMarkdown = (markdown: string, reading: Reading) => {
  const parts = withEnds(markdown);
  const lines = linesIn(markdown);
  const blocks: { node: ElementNode; source: string }[] = [];
  for (let at = 0; at < lines.length; ) {
    if (blank(lines[at])) {
      at += 1;
      continue;
    }
    const { kind, words, end } = findBlock(lines, at);
    const text = lines.slice(at, end).join("\n");
    const source = parts.slice(at * 2, end * 2 - 1).join("");
    at = end;
    let node: ElementNode;
    const listed = kind === "bullet" || kind === "number";
    if (kind === "paragraph") node = $appendWords($createParagraphNode(), words[0], reading);
    else if (kind === "literal" || !reading.formats.has(listed ? "list" : "heading")) {
      node = $createParagraphNode();
      $append(node, text);
    } else if (listed) {
      node = $createListNode(kind).append(
        ...words.map((each) => $appendWords($createListItemNode(), each, reading))
      );
    } else node = $appendWords($createHeadingNode(kind), words[0], reading);
    blocks.push({ node, source });
  }
  return blocks;
};

// Writing.

/** What starts a line that would read as a heading, a quote, a list, a rule,
 *  a table or the line under a heading. Lexical leaves these as they are. */
const LINE_START = /^(?:#{1,6}(?=\s|$)|[-+](?=\s|$|[-:|])|[=>]|[:|](?=[ \t|:]*-))/;
const NUMBERED = /^(\d{1,9})([.)])(?=\s|$)/;

const coded = (char: string) => `&#${char.codePointAt(0)};`;
/** `line` without the spaces reading leaves off, and any other space at either
 *  end by its code. */
const edged = (line: string) =>
  line
    .replace(/^[ \t]+|[ \t]+$/g, "")
    .replace(/^\s/, coded)
    .replace(/\s$/, coded);

/** The lines of what Lexical wrote, which has an empty one as `\`. */
const linesOf = (text: string) => text.split("\n").map((line) => (line === "\\" ? "" : line));

/** Written `text` with each line starting and ending as it reads, its empty
 *  lines kept and the breaks at its end by their code. */
const lined = (text: string) => {
  const lines = linesOf(text)
    .map(edged)
    .map((line) => line.replace(LINE_START, "\\$&").replace(NUMBERED, "$1\\$2"));
  let after = 0;
  while (lines.length > 1 && !lines.at(-1)) {
    lines.pop();
    after += 1;
  }
  const held = lines.length > 1 || lines[0] ? lines.map((line) => line || "\\").join("\n") : "";
  return held + coded("\n").repeat(after);
};

const listText = (items: readonly string[], list: ListNode, other: boolean) =>
  items
    .map((text, index) => {
      const bullet = other ? "*" : "-";
      const marker = list.getListType() === "number" ? `${index + 1}${other ? ")" : "."}` : bullet;
      return `${marker} ${text}`.trimEnd().replace(/\n/g, `\n${" ".repeat(marker.length + 1)}`);
    })
    .join("\n");

interface Written {
  node: LexicalNode;
  /** Its Markdown; a list's with its `other` mark where it follows one of its
   *  kind, which would run on into it. Empty for one holding nothing. */
  text: (other?: boolean) => string;
}

/** The editor's blocks as Markdown. */
const $writeBlocks = ({ formats, transformers }: Reading): Written[] => {
  // What the app wrote for its own nodes, left as it is.
  const own = new Set<string>();
  const mended = (text: string) => {
    let rest = text;
    let done = "";
    while (rest) {
      const next = [...own]
        .map((each) => ({ each, at: rest.indexOf(each) }))
        .filter(({ at }) => at >= 0)
        .sort((a, b) => a.at - b.at || b.each.length - a.each.length)[0];
      // Lexical leaves a character's name, and a `!` before a link, as they
      // are: they would read as the character, and as a picture.
      done += rest
        .slice(0, next?.at)
        .replace(/&(?=[a-zA-Z][a-zA-Z\d]{1,31};)/g, "\\&")
        .replace(/!(?=\[)/g, "\\!");
      done += next?.each ?? "";
      rest = next ? rest.slice(next.at + next.each.length) : "";
    }
    return done;
  };
  const blocks: Written[] = [];
  const write: ElementTransformer = {
    type: "element",
    dependencies: [],
    regExp: /$^/,
    replace: () => false,
    export: (node, $words) => {
      let text: Written["text"];
      if ($isListNode(node)) {
        const items = node.getChildren().filter($isListItemNode);
        const words = items.map((item) => lined(mended($words(item))));
        text = (other = false) => listText(words, node, other);
      } else {
        const words = $isElementNode(node) ? mended($words(node)) : node.getTextContent();
        const heading = $isHeadingNode(node) && `${"#".repeat(Number(node.getTag().slice(1)))} `;
        const line = edged(linesOf(words).join(coded("\n")));
        const closed = line.replace(/(?<=^|\s)#+$/, (signs) => "\\#".repeat(signs.length));
        const all = heading ? closed && heading + closed : lined(words);
        text = () => all;
      }
      blocks.push({ node, text });
      return "";
    },
  };
  const tokens = transformers.map((each) => ({
    ...each,
    export: (...given: Parameters<NonNullable<typeof each.export>>) => {
      const text = each.export?.(...given) ?? null;
      if (text) own.add(text);
      return text;
    },
  }));
  $convertToMarkdownString([write, ...tokens, ...marksFor(formats)]);
  return blocks;
};

/** Whether what follows `source` would be read as more of it: code that isn't
 *  closed, say. */
const runsOn = (source: string) => {
  const lines = linesIn(source);
  return findBlock([...lines, "", "a"], 0).end > lines.length;
};

/**
 * The Markdown an editor shows, and which of its blocks each of its nodes was
 * read from: a node that still says what it did is written as it was.
 */
export class RichTextDocument {
  private markdown = "";
  private blocks: readonly { key: NodeKey; source: string; says?: string }[] = [];

  constructor(private readonly reading: Reading) {}

  /** Show `markdown`, in place of what is there. */
  $show(markdown: string) {
    const root = $getRoot().clear();
    const blocks = $readMarkdown(markdown, this.reading);
    for (const { node } of blocks) {
      const last = root.getLastChild();
      // The editor joins two lists of a kind in a row, without a line between.
      if ($isListNode(last) && $isListNode(node) && last.getListType() === node.getListType()) {
        root.append($createParagraphNode());
      }
      root.append(node);
    }
    if (!blocks.length) root.append($createParagraphNode());
    this.markdown = markdown;
    this.blocks = blocks.map(({ node, source }) => ({ key: node.getKey(), source }));
  }

  /** Take what the editor made of what it was shown as what that says. Read
   *  once it has settled: it joins neighbouring text of one look, say. */
  $settle() {
    const says = new Map(
      $writeBlocks(this.reading).map(({ node, text }) => [node.getKey(), text()])
    );
    this.blocks = this.blocks.map((block) => ({ ...block, says: says.get(block.key) }));
  }

  /** The Markdown for what the editor holds: what it was shown, to the
   *  letter, while it says the same. */
  $read(): string {
    const from = new Map(this.blocks.map((block) => [block.key, block]));
    const held = $writeBlocks(this.reading).flatMap(({ node, text }) => {
      const block = from.get(node.getKey());
      const kept = block?.says === text() ? block : undefined;
      return kept || text() ? [{ node, text, kept }] : [];
    });
    if (
      held.length === this.blocks.length &&
      held.every(({ kept }, at) => kept === this.blocks[at])
    ) {
      return this.markdown;
    }
    let before = "";
    return held
      .map(({ node, text, kept }, at) => {
        let written =
          kept && (at === held.length - 1 || !runsOn(kept.source)) ? kept.source : text();
        if ($isListNode(node)) {
          // Two lists in a row are told apart by their marks.
          const signOf = (list: string) => /^ {0,3}\d*([-+*.)])/.exec(list)?.[1];
          if (before && signOf(written) === signOf(before)) {
            written = text(signOf(text()) === signOf(before));
          }
          before = written;
        } else before = "";
        return written;
      })
      .join("\n\n");
  }
}
