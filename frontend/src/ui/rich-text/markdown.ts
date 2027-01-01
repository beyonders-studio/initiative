/**
 * The Markdown a rich text holds: paragraphs, headings, flat lists, links,
 * bold and italic, and the formats an app asks for beyond those.
 *
 * Lexical reads and writes what is within a line: the marks, links, escapes
 * and characters' codes. Its reading of whole documents leaves out line breaks
 * and takes a table, code or a quote apart, so the blocks are found here, and
 * each one's words given to Lexical.
 *
 * **What can't be held** (HTML, a picture, code, a quote, a list in a list, or
 * any other format the editor doesn't offer) is shown as the characters it is
 * written in. Nothing is dropped. Where code can be written, such a block is
 * edited as its own Markdown (`SourceNode`), and stays what it is.
 *
 * **The Markdown view** has all of it as one block of Markdown
 * (`MarkdownNode`), which is then what is read.
 */

import { $createCodeNode, $isCodeNode } from "@lexical/code";
import { $isLinkNode, type LinkNode } from "@lexical/link";
import {
  $createListItemNode,
  $createListNode,
  $getTaskListItemChecked,
  $isListItemNode,
  $isListNode,
  $setTaskListItemChecked,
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
  INLINE_CODE,
  ITALIC_STAR,
  ITALIC_UNDERSCORE,
  LINK,
  STRIKETHROUGH,
  type TextFormatTransformer,
  type TextMatchTransformer,
  type Transformer,
} from "@lexical/markdown";
import {
  $createHeadingNode,
  $createQuoteContainerNode,
  $isHeadingNode,
  $isQuoteContainerNode,
  type HeadingTagType,
} from "@lexical/rich-text";
import { $isTableNode } from "@lexical/table";
import {
  $createLineBreakNode,
  $createParagraphNode,
  $createTextNode,
  $getRoot,
  $getSelection,
  $isElementNode,
  $isTextNode,
  type ElementNode,
  type LexicalNode,
  type NodeKey,
} from "lexical";

import { $replaceInSource } from "@/ui/markdown/source";
import {
  type ColumnAlign,
  escapeCell,
  readDivider,
  rowCells,
  writeDivider,
} from "@/ui/markdown/table";
import {
  $createMarkdownNode,
  $createSourceNode,
  $isSourceNode,
  $markdownNode,
} from "@/ui/rich-text/source";
import { $createTable, $rowsOf } from "@/ui/rich-text/table";

/** What an editor offers unless it is told. */
export const RICH_TEXT_FORMATS = ["bold", "italic", "link", "heading", "list"] as const;
/** What one offers only where it is asked to. `nestedList` is lists in lists,
 *  and ones numbered from elsewhere than 1; `autolink` has a bare address be a
 *  link, as it is where the text is shown. */
export const MORE_FORMATS = [
  "strikethrough",
  "code",
  "codeBlock",
  "quote",
  "checklist",
  "nestedList",
  "autolink",
  "table",
] as const;
export type RichTextFormat = (typeof RICH_TEXT_FORMATS)[number] | (typeof MORE_FORMATS)[number];

export interface Reading {
  formats: ReadonlySet<RichTextFormat>;
  /** How the app's own nodes are written. */
  transformers: readonly TextMatchTransformer[];
  /** Whether a link may go to an address. */
  safe: (url: string) => boolean;
  /** Words that are as they were typed, whatever marks they hold: faces, say. */
  plain?: readonly string[];
}

/** `~a~`, which is read as `~~a~~` is. */
const SINGLE_TILDE: TextFormatTransformer = { ...STRIKETHROUGH, tag: "~" };

/** The marks for the formats offered, the longest first. */
export const marksFor = (formats: ReadonlySet<RichTextFormat>): Transformer[] => [
  ...(formats.has("bold") && formats.has("italic")
    ? [BOLD_ITALIC_STAR, BOLD_ITALIC_UNDERSCORE]
    : []),
  ...(formats.has("bold") ? [BOLD_STAR, BOLD_UNDERSCORE] : []),
  // The first of a format's is what it is written with.
  ...(formats.has("italic") ? [ITALIC_UNDERSCORE, ITALIC_STAR] : []),
  ...(formats.has("strikethrough") ? [STRIKETHROUGH, SINGLE_TILDE] : []),
  ...(formats.has("code") ? [INLINE_CODE] : []),
  ...(formats.has("link") ? [LINK] : []),
];

// Reading the words in a block.

/** A line break while Lexical reads the words on both its sides as one line:
 *  a space to Markdown, and no character a text has. */
const BREAK = "\f";

const SCHEME = "[a-zA-Z][a-zA-Z\\d+.-]{1,31}:";
/** Not where a link's own address starts. */
const WORDS = "(?<!\\]\\([ \\t\\n]*<?)";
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

/** A bare address, which holds no marks. */
const ADDRESS = new RegExp(
  `${WORDS}(?<![a-zA-Z\\d])(?:https?:\\/\\/|www\\.)[^\\s<[\\]\`]*[\\p{L}\\p{N}/]`,
  "uy"
);

const escaped = (text: string) => text.replace(/[!-/:-@[-`{-~]/g, "\\$&");
const sticky = ({ importRegExp, regExp }: TextMatchTransformer) => {
  const { source, flags } = importRegExp ?? regExp;
  return new RegExp(source, `${flags.replace(/[gy]/g, "")}y`);
};

/** `text` as Lexical reads it right: on one line, with what it would take for
 *  marks, and isn't, escaped. */
const prepared = (text: string, { formats, transformers, plain = [] }: Reading) => {
  const tokens = transformers.map(sticky);
  let ready = "";
  for (let at = 0; at < text.length; ) {
    const find = (each: RegExp) => {
      each.lastIndex = at;
      return each.exec(text);
    };
    const token = tokens.map(find).find((each) => each?.[0])?.[0];
    const typed = token
      ? undefined
      : (plain.find((word) => text.startsWith(word, at)) ??
        (formats.has("autolink") ? find(ADDRESS)?.[0] : undefined));
    const found = token || typed ? null : find(FIRST);
    const groups: Partial<Record<string, string>> = found?.groups ?? {};
    const { code, ticks, picture, tag, address, name, end } = groups;
    const taken = token ?? typed ?? found?.[0] ?? text[at];
    if (end) ready += BREAK;
    else if (ticks && formats.has("code")) ready += taken.replace(/\n[ \t]*/g, " ");
    else if (name) {
      const area = document.createElement("textarea");
      area.innerHTML = name;
      ready += area.value === name ? escaped(name) : `&#${area.value.codePointAt(0)};`;
    } else if (address && formats.has("link")) {
      const url = address.includes(":") ? address : `mailto:${address}`;
      ready += `[${escaped(address)}](<${url}>)`;
    } else ready += typed || code || picture || tag || address ? escaped(taken) : taken;
    at += taken.length;
  }
  return ready;
};

/** Put `text` in as it is, each of its line ends a break. */
export const $append = (parent: ElementNode, text: string) => {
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
const FENCE = /^( {0,3})(`{3,}(?=[^`]*$)|~{3,})[ \t]*(.*?)[ \t]*$/;
const QUOTE = /^ {0,3}>/;
const HTML = new RegExp(`^ {0,3}<(?!${SCHEME}|[^<>\\s]+@)[a-zA-Z/!?]`);
/** The HTML that ends a paragraph: a block's. Any other, as `<em>`, runs on in it. */
const HTML_BLOCK =
  /^ {0,3}<(?:[!?]|\/?(?:address|article|aside|base|basefont|blockquote|body|caption|center|col|colgroup|dd|details|dialog|dir|div|dl|dt|fieldset|figcaption|figure|footer|form|frame|frameset|h[1-6]|head|header|hr|html|iframe|legend|li|link|main|menu|menuitem|nav|noframes|ol|optgroup|option|p|param|pre|script|search|section|style|summary|table|tbody|td|textarea|tfoot|th|thead|title|tr|track|ul)(?=[\s/>]|$))/i;
const ITEM = /^( {0,3})([-+*]|(\d{1,9})([.)]))(?:([ \t]+)(.*))?$/;
const COLUMNS = /^ {0,3}(?=.*[|:])\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)*\|?[ \t]*$/;

/** What starts an item that is a box to tick. */
const TASK = /^\[([ xX])\](?:\s+|$)/;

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

interface Item {
  words: string;
  checked?: boolean;
  /** The lines of the lists in it. */
  lists: string[];
}

/** What a block is, and the words it holds. */
interface Found {
  kind: "paragraph" | "literal" | "bullet" | "number" | "quote" | "code" | "table" | HeadingTagType;
  words: string;
  end: number;
  items?: Item[];
  /** What a numbered list starts from. */
  start?: number;
  /** A quote's lines, without its marks. */
  lines?: string[];
  language?: string;
  /** A table's rows, its header first, and where its columns' words are. */
  rows?: string[][];
  aligns?: ColumnAlign[];
}

/** An item of other than one paragraph: its words, those of paragraphs after
 *  the first under an empty line, and the lists after them. Null for one that
 *  holds anything else. */
const findItem = (lines: string[], reading: Reading): Item | null => {
  const words: string[] = [];
  let lists: number | null = null;
  for (let at = 0; at < lines.length; ) {
    if (blank(lines[at])) {
      at += 1;
      continue;
    }
    const found = findBlock(lines, at, reading);
    if (found.kind === "bullet" || found.kind === "number") {
      // Words come first, or nothing does on the item's own line.
      if (!at) return null;
      lists ??= at;
    } else if (found.kind === "paragraph" && lists === null) words.push(found.words);
    else return null;
    at = found.end;
  }
  return { words: words.join("\n\\\n"), lists: lines.slice(lists ?? lines.length) };
};

/** The list at `at`: `literal` where it holds what the editor can't. */
const findList = (lines: string[], at: number, first: RegExpExecArray, reading: Reading): Found => {
  const nested = reading.formats.has("nestedList");
  const sign = first[4] ?? first[2];
  const start = first[3] ? Number(first[3]) : 1;
  const items: { lines: string[]; flat: boolean }[] = [];
  let end = at;
  let offset = 0;
  for (let pos = at; pos < lines.length; pos += 1) {
    const line = lines[pos].replace(/^[ \t]+/, (space) => space.replace(/\t/g, "    "));
    if (blank(line)) continue;
    const gap = pos > end;
    const indent = line.length - line.trimStart().length;
    const item = ITEM.exec(lines[pos]);
    const last = items.at(-1);
    const empty = !last?.lines.some(Boolean);
    if (last && indent >= offset && !(gap && empty)) {
      // Within the item: more of its text, or a block of its own.
      const inner = line.trimStart();
      if (gap || interrupts(inner) || UNDERLINE.test(inner)) last.flat = false;
      last.lines.push(...Array<string>(pos - end).fill(""), line.slice(offset));
    } else if (item && !RULE.test(line) && (item[4] ?? item[2]) === sign) {
      const text = item[6] ?? "";
      const spaces = (item[5] ?? " ").replace(/\t/g, "    ").length;
      const code = Boolean(text) && spaces > 4;
      offset = item[1].length + item[2].length + (text ? spaces : 1);
      items.push({
        lines: [code ? `    ${text}` : text],
        flat: !code && !(text && (interrupts(text) || ITEM.test(text))),
      });
    } else if (last && !gap && !empty && !interrupts(line)) {
      // A line of the item's that isn't indented with it.
      last.lines.push(line.trim());
    } else break;
    end = pos + 1;
  }
  const held = items.map((item): Item | null => {
    if (!item.flat) return nested ? findItem(item.lines, reading) : null;
    const words = item.lines.map((line) => line.trimStart()).join("\n");
    return { words: words.trim(), lists: [] };
  });
  if ((start !== 1 && !nested) || held.includes(null)) return { kind: "literal", words: "", end };
  return {
    kind: first[3] ? "number" : "bullet",
    words: "",
    end,
    start,
    items: held.flatMap((item) => {
      if (!item) return [];
      const task = reading.formats.has("checklist") ? TASK.exec(item.words) : null;
      if (!task) return [item];
      return [{ ...item, words: item.words.slice(task[0].length), checked: task[1] !== " " }];
    }),
  };
};

/** Whether a line after `lines` could be more of the last one. */
const endsInWords = (lines: string[], reading: Reading) => {
  let kind: Found["kind"] = "code";
  for (let at = 0; at < lines.length; ) {
    if (blank(lines[at])) {
      kind = "code";
      at += 1;
      continue;
    }
    const found = findBlock(lines, at, reading);
    kind = found.kind;
    at = found.end;
  }
  return kind !== "code" && kind !== "table" && !kind.startsWith("h") && !blank(lines.at(-1) ?? "");
};

const findBlock = (lines: string[], at: number, reading: Reading): Found => {
  const { formats, plain = [] } = reading;
  const line = lines[at];
  const until = (ends: (each: string) => boolean) => {
    const found = lines.findIndex((each, index) => index > at && ends(each));
    return found < 0 ? lines.length : found;
  };
  const literal = (end: number): Found => ({ kind: "literal", words: "", end });

  if (indented(line)) {
    const end = until((each) => !blank(each) && !indented(each));
    if (!formats.has("codeBlock")) return literal(end);
    const code = lines.slice(at, end).map((each) => each.replace(/^(?: {4}| {0,3}\t)/, ""));
    return { kind: "code", words: code.join("\n").trimEnd(), end };
  }
  const [, space = "", fence, language] = FENCE.exec(line) ?? [];
  if (fence) {
    const closes = new RegExp(`^ {0,3}${fence[0]}{${fence.length},}[ \\t]*$`);
    const last = until((each) => closes.test(each));
    const end = Math.min(lines.length, last + 1);
    if (!formats.has("codeBlock")) return literal(end);
    const code = lines
      .slice(at + 1, last)
      .map((each) => each.replace(new RegExp(`^ {0,${space.length}}`), ""));
    return { kind: "code", words: code.join("\n"), end, language };
  }
  const heading = HEADING.exec(line);
  if (heading) {
    const kind = `h${heading[1].length}` as HeadingTagType;
    return { kind, words: (heading[2] ?? "").trim(), end: at + 1 };
  }
  if (RULE.test(line)) return literal(at + 1);
  // A face that starts with `>` is a line's words.
  const face = plain.some((word) => word.startsWith(">") && line.trimStart().startsWith(word));
  if (QUOTE.test(line) && !face) {
    const end = until((each) => blank(each) || (!QUOTE.test(each) && interrupts(each)));
    if (!formats.has("quote")) return literal(end);
    const inner: string[] = [];
    for (const each of lines.slice(at, end)) {
      // A line without the mark is the quote's only where it runs on from words.
      if (!QUOTE.test(each) && (ITEM.test(each) || !endsInWords(inner, reading))) break;
      inner.push(each.replace(/^ {0,3}> ?/, ""));
    }
    return { kind: "quote", words: "", end: at + inner.length, lines: inner };
  }
  if (HTML.test(line)) return literal(until(blank));
  const item = ITEM.exec(line);
  if (item) return findList(lines, at, item, reading);
  if (line.includes("|") && COLUMNS.test(lines[at + 1] ?? "")) {
    const end = until((each) => blank(each) || interrupts(each));
    const aligns = readDivider(lines[at + 1]);
    const rows = [line, ...lines.slice(at + 2, end)].map(rowCells);
    // A cell past the header's would be left out of the table.
    const whole =
      rows[0].length === aligns.length && rows.every((row) => row.length <= aligns.length);
    return formats.has("table") && whole
      ? { kind: "table", words: "", end, rows, aligns }
      : literal(end);
  }
  const end = until((each) => blank(each) || interrupts(each) || UNDERLINE.test(each));
  const words = lines.slice(at, end).join("\n").trim();
  const under = UNDERLINE.exec(lines[end] ?? "")?.[1];
  return under
    ? { kind: under[0] === "=" ? "h1" : "h2", words, end: end + 1 }
    : { kind: "paragraph", words, end };
};

const $listNode = ({ kind, start, items = [] }: Found, reading: Reading): ListNode => {
  const tasks = items.length > 0 && items.every((item) => item.checked !== undefined);
  const type = kind === "number" ? "number" : tasks ? "check" : "bullet";
  const list = $createListNode(type, start);
  for (const { words, checked, lists } of items) {
    const item = $appendWords($createListItemNode(), words, reading);
    list.append(item);
    if (checked !== undefined) $setTaskListItemChecked(item, checked);
    // A list in an item is held by one of its own, after it.
    for (const { node } of $blocksIn(lists, reading)) {
      list.append($createListItemNode().append(node));
    }
  }
  return list;
};

const $nodeFor = (lines: string[], at: number, found: Found, reading: Reading): ElementNode => {
  const { kind, words, end, language } = found;
  const { formats } = reading;
  if (kind === "paragraph") return $appendWords($createParagraphNode(), words, reading);
  if (kind === "quote") {
    const quote = $createQuoteContainerNode();
    $appendBlocks(
      quote,
      $blocksIn(found.lines ?? [], reading).map(({ node }) => node)
    );
    return quote;
  }
  if (kind === "table") {
    const rows = (found.rows ?? []).map((row) =>
      row.map((cell) => $appendWords($createParagraphNode(), cell, reading))
    );
    return $createTable(rows, found.aligns);
  }
  if (kind === "code") {
    const code = $createCodeNode(language || undefined);
    $append(code, words);
    return code;
  }
  const listed = kind === "bullet" || kind === "number";
  if (kind !== "literal" && formats.has(listed ? "list" : "heading")) {
    return listed
      ? $listNode(found, reading)
      : $appendWords($createHeadingNode(kind), words, reading);
  }
  const node = formats.has("codeBlock") ? $createSourceNode() : $createParagraphNode();
  $append(node, lines.slice(at, end).join("\n"));
  return node;
};

/** The blocks `lines` hold, each as a node with where it is from. */
const $blocksIn = (lines: string[], reading: Reading) => {
  const blocks: { node: ElementNode; at: number; end: number }[] = [];
  for (let at = 0; at < lines.length; ) {
    if (blank(lines[at])) {
      at += 1;
      continue;
    }
    const found = findBlock(lines, at, reading);
    blocks.push({ node: $nodeFor(lines, at, found, reading), at, end: found.end });
    at = found.end;
  }
  return blocks;
};

/** Put `nodes` at the end of `parent`, which always holds something. */
export const $appendBlocks = (parent: ElementNode, nodes: readonly ElementNode[]) => {
  for (const node of nodes) {
    const last = parent.getLastChild();
    // The editor joins two lists of a kind in a row, without a line between.
    if ($isListNode(last) && $isListNode(node) && last.getListType() === node.getListType()) {
      parent.append($createParagraphNode());
    }
    parent.append(node);
  }
  if (!nodes.length) parent.append($createParagraphNode());
};

/** `markdown`'s lines, each but the last followed by what ends it. */
const withEnds = (markdown: string) => markdown.split(/(\r\n?|[\n\v\f])/);
const linesIn = (markdown: string) => withEnds(markdown).filter((_, at) => at % 2 === 0);

/** The blocks `markdown` holds, each as a node with the Markdown it is from. */
export const $readMarkdown = (markdown: string, reading: Reading) => {
  const parts = withEnds(markdown);
  return $blocksIn(linesIn(markdown), reading).map(({ node, at, end }) => ({
    node,
    source: parts.slice(at * 2, end * 2 - 1).join(""),
  }));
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

interface Written {
  node: LexicalNode;
  /** Its Markdown; a list's with its `other` mark where it follows one of its
   *  kind, which would run on into it. Empty for one holding nothing. */
  text: (other?: boolean) => string;
  /** What it was read from, where it still says that. */
  kept?: string;
}

/** What `blocks` are as one text. Two lists in a row are told apart by their
 *  marks. */
const joined = (blocks: readonly Written[], reading: Reading) => {
  const signOf = (list: string) => /^ {0,3}\d*([-+*.)])/.exec(list)?.[1];
  let before = "";
  return blocks
    .map(({ node, text, kept }, at) => {
      let written =
        kept !== undefined && (at === blocks.length - 1 || !runsOn(kept, reading)) ? kept : text();
      if ($isListNode(node)) {
        if (before && signOf(written) === signOf(before)) {
          written = text(signOf(text()) === signOf(before));
        }
        before = written;
      } else before = "";
      return written;
    })
    .join("\n\n");
};

/** What Lexical leaves that would read as something else. */
const MISREAD = [
  "\\\\[^]",
  "(?<code>(?<ticks>`+)(?!`)[^]*?[^`]\\k<ticks>(?!`))",
  "(?<name>&(?=[a-zA-Z][a-zA-Z\\d]{1,31};))",
  "(?<picture>!(?=\\[))",
];
/** A bare address as Lexical writes it, with its marks escaped, and those
 *  after it, which would read as part of it if they stayed so. */
const WRITTEN_ADDRESS =
  "(?<address>(?<![\\w[]|\\]\\(<?)(?:(?:https?:\\/\\/|www\\.)(?:\\\\[*_~]|[^\\s\\\\<*_~`[\\]])*[\\p{L}\\p{N}/]|[a-zA-Z\\d](?:\\\\_|[a-zA-Z\\d.+-])*@[a-zA-Z\\d-]+(?:\\.[a-zA-Z\\d-]+)+)(?:(?:\\\\[*_~])+(?=\\s|$))?)";

/** The editor's blocks as Markdown. */
const $writeBlocks = (reading: Reading): Written[] => {
  const { formats, transformers } = reading;
  // What the app wrote for its own nodes, left as it is.
  const own = new Set<string>();
  const misread = new RegExp(
    [...MISREAD, ...(formats.has("autolink") ? [WRITTEN_ADDRESS] : [])].join("|"),
    "gu"
  );
  const mended = (text: string) => {
    let rest = text;
    let done = "";
    while (rest) {
      const next = [...own]
        .map((each) => ({ each, at: rest.indexOf(each) }))
        .filter(({ at }) => at >= 0)
        .sort((a, b) => a.at - b.at || b.each.length - a.each.length)[0];
      done += rest.slice(0, next?.at).replace(misread, (found: string, ...more: unknown[]) => {
        const { name, picture, address } = more.at(-1) as Partial<Record<string, string>>;
        if (address) return found.replace(/\\([*_~])/g, "$1");
        return name || picture ? `\\${found}` : found;
      });
      done += next?.each ?? "";
      rest = next ? rest.slice(next.at + next.each.length) : "";
    }
    return done;
  };

  const $listText = (list: ListNode, $words: (node: ElementNode) => string): Written["text"] => {
    const items: { words: string; lists: Written[] }[] = [];
    for (const item of list.getChildren().filter($isListItemNode)) {
      const inner = item.getChildren().filter($isListNode);
      const last = items.at(-1);
      if (inner.length && last) {
        last.lists.push(...inner.map((each) => $written(each, $words)));
        continue;
      }
      const checked = $getTaskListItemChecked(item);
      const words = lined(mended($words(item)));
      if (checked !== undefined)
        items.push({ words: `[${checked ? "x" : " "}] ${words}`, lists: [] });
      else {
        const text = formats.has("checklist") ? words.replace(TASK, "\\$&") : words;
        items.push({ words: text, lists: [] });
      }
    }
    const numbered = list.getListType() === "number";
    const start = list.getStart();
    const texts = items.map(({ words, lists }) => {
      const under = joined(lists, reading);
      // A list runs on from words only where it starts as most do.
      const gap = !words || /^(?:[-*]|1[.)]) \S/.test(under) ? "\n" : "\n\n";
      return `${words.trimEnd()}${under && gap + under}`;
    });
    return (other = false) =>
      texts
        .map((text, index) => {
          const number = `${start + index}${other ? ")" : "."}`;
          const marker = numbered ? number : other ? "*" : "-";
          return `${marker} ${text}`
            .trimEnd()
            .replace(/\n(?=[^\n])/g, `\n${" ".repeat(marker.length + 1)}`);
        })
        .join("\n");
  };

  /** How `node` is written, its words by Lexical. */
  const $written = (node: LexicalNode, $words: (node: ElementNode) => string): Written => {
    if ($isListNode(node)) return { node, text: $listText(node, $words) };
    let text: string;
    if ($isQuoteContainerNode(node)) {
      const blocks = node.getChildren().map((each) => $written(each, $words));
      const inner = joined(
        blocks.filter((each) => each.text()),
        reading
      );
      text = inner ? inner.replace(/^/gm, "> ").replace(/^> $/gm, ">") : "";
    } else if ($isTableNode(node)) {
      const rows = $rowsOf(node);
      const [header = "", ...body] = rows.map((cells) => {
        const texts = cells.map((cell) =>
          cell
            .getChildren()
            .filter($isElementNode)
            .map((line) => edged(linesOf(mended($words(line))).join(" ")))
            .join(" ")
        );
        return `| ${texts.map(escapeCell).join(" | ")} |`;
      });
      const aligns = (rows[0] ?? []).map((cell) => {
        const align = cell.getFormatType();
        return align === "center" || align === "right" ? align : undefined;
      });
      text = header && [header, writeDivider(aligns), ...body].join("\n");
    } else if ($isSourceNode(node)) {
      text = node.getTextContent().replace(/^(?:[ \t]*\n)+|\s+$/g, "");
    } else if ($isCodeNode(node)) {
      const code = node.getTextContent();
      const runs = code.match(/`{3,}/g) ?? [];
      const fence = "`".repeat(Math.max(2, ...runs.map((run) => run.length)) + 1);
      const language = (node.getLanguage() ?? "").replaceAll("`", "");
      text = code && `${fence}${language}\n${code}\n${fence}`;
    } else {
      const words = $isElementNode(node) ? mended($words(node)) : node.getTextContent();
      const heading = $isHeadingNode(node) && `${"#".repeat(Number(node.getTag().slice(1)))} `;
      const line = edged(linesOf(words).join(coded("\n")));
      const closed = line.replace(/(?<=^|\s)#+$/, (signs) => "\\#".repeat(signs.length));
      text = heading ? closed && heading + closed : lined(words);
    }
    return { node, text: () => text };
  };

  const blocks: Written[] = [];
  const write: ElementTransformer = {
    type: "element",
    dependencies: [],
    regExp: /$^/,
    replace: () => false,
    export: (node, $words) => {
      blocks.push($written(node, $words));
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
const runsOn = (source: string, reading: Reading) => {
  const lines = linesIn(source);
  return findBlock([...lines, "", "a"], 0, reading).end > lines.length;
};

/** How the Markdown view shows Markdown, and what is said of what it shows: a
 *  name where only a person's number is kept, say. */
export interface MarkdownShown {
  show: (markdown: string) => string;
  read: (shown: string) => string;
}
const AS_IT_IS: MarkdownShown = { show: (markdown) => markdown, read: (shown) => shown };

/**
 * The Markdown an editor shows, and which of its blocks each of its nodes was
 * read from: a node that still says what it did is written as it was.
 */
export class RichTextDocument {
  private markdown = "";
  private blocks: readonly { key: NodeKey; source: string; says?: string }[] = [];

  /** What the Markdown view was shown. */
  private shown = "";

  constructor(
    private readonly reading: Reading,
    /** Whether it is its Markdown that is shown, to write in. */
    private raw = false,
    private readonly as = AS_IT_IS
  ) {}

  get isRaw() {
    return this.raw;
  }

  /** Show what is written as its Markdown, or as what that says again. */
  $turn(raw: boolean) {
    const markdown = this.$read();
    this.raw = raw;
    this.$show(markdown);
  }

  /** Keep the Markdown view to its one block, whatever was deleted. */
  $hold() {
    const blocks = $getRoot().getChildren();
    if (!this.raw || (blocks.length === 1 && $markdownNode())) return;
    const held = $createMarkdownNode();
    $append(held, blocks.map((block) => block.getTextContent()).join("\n"));
    $getRoot().clear().append(held);
    if ($getSelection()) held.selectEnd();
  }

  /** Show the Markdown view's text as it is shown by now, where nobody has
   *  written in it. */
  $showAgain() {
    const source = $markdownNode();
    if (!source || source.getTextContent() !== this.shown) return;
    const next = linesIn(this.as.show(this.markdown)).join("\n");
    if (next === this.shown) return;
    this.shown = next;
    $replaceInSource(source, 0, source.getTextContentSize(), next);
  }

  /** Show `markdown`, in place of what is there. */
  $show(markdown: string) {
    if (this.raw) {
      this.markdown = markdown;
      this.shown = linesIn(this.as.show(markdown)).join("\n");
      const source = $createMarkdownNode();
      $append(source, this.shown);
      $getRoot().clear().append(source);
      return;
    }
    const blocks = $readMarkdown(markdown, this.reading);
    $appendBlocks(
      $getRoot().clear(),
      blocks.map(({ node }) => node)
    );
    this.markdown = markdown;
    this.blocks = blocks.map(({ node, source }) => ({ key: node.getKey(), source }));
  }

  /** Take what the editor made of what it was shown as what that says. Read
   *  once it has settled: it joins neighbouring text of one look, say. */
  $settle() {
    if (this.raw) return;
    const says = new Map(
      $writeBlocks(this.reading).map(({ node, text }) => [node.getKey(), text()])
    );
    this.blocks = this.blocks.map((block) => ({ ...block, says: says.get(block.key) }));
  }

  /** The Markdown for what the editor holds: what it was shown, to the
   *  letter, while it says the same. */
  $read(): string {
    if (this.raw) {
      const text = $markdownNode()?.getTextContent() ?? "";
      const said = this.as.read(text);
      return said === this.as.read(this.shown) ? this.markdown : said;
    }
    const from = new Map(this.blocks.map((block) => [block.key, block]));
    const held = $writeBlocks(this.reading).flatMap(({ node, text }) => {
      const block = from.get(node.getKey());
      const kept = block?.says === text() ? block : undefined;
      return kept || text() ? [{ node, text, kept: kept?.source, block: kept }] : [];
    });
    if (
      held.length === this.blocks.length &&
      held.every(({ block }, at) => block === this.blocks[at])
    ) {
      return this.markdown;
    }
    return joined(held, this.reading);
  }
}
