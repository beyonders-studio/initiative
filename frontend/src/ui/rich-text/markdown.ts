/**
 * The Markdown a rich text holds: paragraphs, headings, flat lists, links,
 * bold and italic, and the formats an app asks for beyond those.
 *
 * It is read by the parser the pages that show it use, so that what the editor
 * draws is what they do. What is within a line is written by Lexical, and the
 * blocks here.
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
import { $createLinkNode, type LinkNode } from "@lexical/link";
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
  type TextMatchTransformer,
  type Transformer,
} from "@lexical/markdown";
import {
  $createHeadingNode,
  $createQuoteContainerNode,
  $isHeadingNode,
  $isQuoteContainerNode,
} from "@lexical/rich-text";
import { $isTableNode } from "@lexical/table";
import {
  $createLineBreakNode,
  $createParagraphNode,
  $createTabNode,
  $createTextNode,
  $getRoot,
  $getSelection,
  $isElementNode,
  $isTextNode,
  type ElementNode,
  type LexicalNode,
  type NodeKey,
} from "lexical";
import { fromMarkdown } from "mdast-util-from-markdown";
import { gfmFromMarkdown } from "mdast-util-gfm";
import { gfm } from "micromark-extension-gfm";

import { $replaceInSource } from "@/ui/markdown/source";
import { escapeCell, writeDivider } from "@/ui/markdown/table";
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

/** The marks for the formats offered, the longest first. */
export const marksFor = (formats: ReadonlySet<RichTextFormat>): Transformer[] => [
  ...(formats.has("bold") && formats.has("italic")
    ? [BOLD_ITALIC_STAR, BOLD_ITALIC_UNDERSCORE]
    : []),
  ...(formats.has("bold") ? [BOLD_STAR, BOLD_UNDERSCORE] : []),
  // The first of a format's is what it is written with.
  ...(formats.has("italic") ? [ITALIC_UNDERSCORE, ITALIC_STAR] : []),
  ...(formats.has("strikethrough") ? [STRIKETHROUGH] : []),
  ...(formats.has("code") ? [INLINE_CODE] : []),
  ...(formats.has("link") ? [LINK] : []),
];

// Reading.

type Root = ReturnType<typeof fromMarkdown>;
type Parsed = Root["children"][number];
type Of<T extends Parsed["type"]> = Extract<Parsed, { type: T }>;

/** What the parser would read and no editor offers: a footnote, an address
 *  kept elsewhere, and a box, which `TASK` finds where there are no words. */
const UNREAD = [
  "definition",
  "gfmFootnoteCall",
  "gfmFootnoteDefinition",
  "gfmPotentialFootnoteCall",
  "tasklistCheck",
];
const ADDRESSES = ["emailAutolink", "protocolAutolink", "wwwAutolink"];

/** `text` as the pages that show it read it. */
const parse = (text: string, formats: Reading["formats"]) =>
  fromMarkdown(text, {
    extensions: [
      gfm(),
      {
        disable: {
          null: [
            ...UNREAD,
            ...(formats.has("autolink") ? [] : ADDRESSES),
            ...(formats.has("strikethrough") ? [] : ["strikethrough"]),
          ],
        },
      },
    ],
    // Its transforms make nodes that don't say where they are from.
    mdastExtensions: gfmFromMarkdown().map((each) => ({ ...each, transforms: [] })),
  });

const MARKS = { strong: "bold", emphasis: "italic", delete: "strikethrough" } as const;
type Mark = (typeof MARKS)[keyof typeof MARKS] | "code";
const markOf = (type: string): Mark | undefined => MARKS[type as keyof typeof MARKS];

/** What starts an item that is a box to tick. */
const TASK = /^\[([ xX])\](?:\s+|$)/;

/** What stands for an app's own words while Markdown is read: as long as they
 *  are, and a symbol at either end, as a mark beside them sees them. */
const HIDDEN = /\uFFFC([\uE000-\uF8FF])\uFDD0*\uFFFC/;

/** `markdown` with what the app writes for its own nodes, and the words that
 *  are as they were typed, hidden from the parser. */
const hide = (markdown: string, { transformers, plain = [] }: Reading) => {
  const tokens = transformers.map(({ importRegExp, regExp }) => {
    const { source, flags } = importRegExp ?? regExp;
    return new RegExp(source, `${flags.replace(/[gy]/g, "")}y`);
  });
  const held: string[] = [];
  let text = "";
  for (let at = 0; at < markdown.length; ) {
    const found =
      plain.find((word) => markdown.startsWith(word, at)) ??
      tokens
        .map((token) => {
          token.lastIndex = at;
          return token.exec(markdown)?.[0];
        })
        .find(Boolean);
    if (found && found.length > 2 && !/[\r\n]/.test(found)) {
      if (!held.includes(found)) held.push(found);
      const sign = String.fromCharCode(0xe000 + held.indexOf(found));
      text += `\uFFFC${sign.padEnd(found.length - 2, "\uFDD0")}\uFFFC`;
      at += found.length;
    } else {
      const length = markdown[at] === "\\" ? 2 : 1;
      text += markdown.slice(at, at + length);
      at += length;
    }
  }
  return { text, heldAs: (sign: string) => held[sign.charCodeAt(0) - 0xe000] ?? "" };
};

const withLf = (text: string) => text.replace(/\r\n?/g, "\n");

/** Put `text` in as it is, each of its line ends a break. */
export const $append = (parent: ElementNode, text: string, marks: readonly Mark[] = []) => {
  for (const part of text.split(/(\n|\t)/)) {
    if (part === "\n") parent.append($createLineBreakNode());
    else if (part === "\t") parent.append($createTabNode());
    else if (part) {
      const words = $createTextNode(part);
      for (const mark of marks) words.toggleFormat(mark);
      parent.append(words);
    }
  }
};

/** Leave a link's words where it was. */
export const $unlink = (link: LinkNode) => {
  for (const child of link.getChildren()) link.insertBefore(child);
  link.remove();
};

/** The blocks `markdown` holds, each as a node with the Markdown it is from. */
export const $readMarkdown = (markdown: string, reading: Reading) => {
  const { formats, transformers, plain = [], safe } = reading;
  const nested = formats.has("nestedList");
  const { text, heldAs } = hide(markdown, reading);
  // What is read now: how many quotes it is in, and whether it is a cell's.
  let quotes = 0;
  let inCell = false;

  const shown = (words: string) =>
    words
      .split(HIDDEN)
      .map((part, at) => (at % 2 ? heldAs(part) : part))
      .join("");
  const startOf = (node: Parsed) => node.position?.start.offset ?? 0;
  const endOf = (node: Parsed) => node.position?.end.offset ?? 0;
  /** What is written from `from` to `to`, without the marks of its quotes. */
  const written = (from: number, to: number) => {
    const marks = new RegExp(`\n(?: {0,3}> ?){0,${quotes}}`, "g");
    return withLf(markdown.slice(from, to)).replace(marks, "\n");
  };

  const $words = <T extends ElementNode>(
    parent: T,
    nodes: readonly Parsed[],
    marks: readonly Mark[] = []
  ): T => {
    const $asWritten = (from: number, to: number) => {
      const words = written(from, to).replace(/\n[ \t]+/g, "\n");
      $append(parent, inCell ? words.replace(/\\\|/g, "|") : words, marks);
    };
    const $own = (token: string) => {
      const [line] = plain.includes(token)
        ? []
        : $generateNodesFromMarkdownString(token, [...transformers]);
      const made = $isElementNode(line) ? line.getChildren() : [];
      if (made.every($isTextNode)) $append(parent, token, marks);
      else parent.append(...made);
    };
    for (const node of nodes) {
      const mark = markOf(node.type);
      if (node.type === "text") {
        for (const [at, part] of node.value.split(HIDDEN).entries()) {
          if (at % 2 === 0) $append(parent, part, marks);
          else $own(inCell ? heldAs(part).replace(/\\\|/g, "|") : heldAs(part));
        }
        continue;
      }
      if (node.type === "break") {
        parent.append($createLineBreakNode());
        continue;
      }
      if (node.type === "inlineCode" && formats.has("code")) {
        $append(parent, shown(node.value).replace(/\r\n?|\n/g, " "), [...marks, "code"]);
        continue;
      }
      if (node.type === "image") {
        $own(written(startOf(node), endOf(node)));
        continue;
      }
      if (mark && formats.has(mark) && "children" in node) {
        $words(parent, node.children, [...marks, mark]);
        continue;
      }
      const url = node.type === "link" ? shown(node.url) : "";
      // A bare address stays one.
      if (node.type === "link" && /[[<]/.test(markdown[startOf(node)])) {
        const link = $createLinkNode(url, { title: node.title && shown(node.title) });
        $words(link, node.children, marks);
        if (formats.has("link") && safe(url) && link.getTextContent().trim()) {
          parent.append(link);
          continue;
        }
      }
      // Anything else is as it is written, around what it holds.
      const held: readonly Parsed[] = "children" in node ? node.children : [];
      const [first, last] = [held[0], held.at(-1)];
      $asWritten(startOf(node), first ? startOf(first) : endOf(node));
      $words(parent, held, marks);
      if (last) $asWritten(endOf(last), endOf(node));
    }
    return parent;
  };

  /** Whether the editor can hold a list: in each item its words, and then the
   *  lists in it. */
  const canHold = (list: Of<"list">): boolean =>
    (nested || (list.start ?? 1) === 1) &&
    list.children.every((item) => {
      const lists = item.children.filter((each) => each.type === "list");
      const words = item.children.slice(0, item.children.length - lists.length);
      if (!words.every((each) => each.type === "paragraph")) return false;
      if (!nested) return !lists.length && words.length < 2;
      const under = lists.every(canHold);
      // One that starts on its item's own line is more than an empty item.
      const ownLine = lists[0]?.position?.start.line === item.position?.start.line;
      return under && (words.length > 0 || !ownLine);
    });

  const $list = ({ children, ordered, start }: Of<"list">): ListNode => {
    const items = children.map((item) => {
      const words = item.children.filter((each) => each.type === "paragraph");
      const [first] = words;
      const task =
        first && formats.has("checklist") ? TASK.exec(markdown.slice(startOf(first))) : null;
      const box = task && first.children[0];
      if (box?.type === "text") box.value = box.value.replace(TASK, "");
      return {
        words,
        checked: task ? task[1] !== " " : undefined,
        lists: item.children.filter((each) => each.type === "list"),
      };
    });
    const tasks = items.length > 0 && items.every(({ checked }) => checked !== undefined);
    const list = $createListNode(ordered ? "number" : tasks ? "check" : "bullet", start ?? 1);
    for (const { words, checked, lists } of items) {
      const item = $createListItemNode();
      for (const [at, each] of words.entries()) {
        if (at > 0) item.append($createLineBreakNode(), $createLineBreakNode());
        $words(item, each.children);
      }
      list.append(item);
      if (checked !== undefined) $setTaskListItemChecked(item, checked);
      // A list in an item is held by one of its own, after it.
      for (const inner of lists) list.append($createListItemNode().append($list(inner)));
    }
    return list;
  };

  const $block = (node: Parsed): ElementNode => {
    if (node.type === "paragraph") return $words($createParagraphNode(), node.children);
    if (node.type === "heading" && formats.has("heading")) {
      return $words($createHeadingNode(`h${node.depth}`), node.children);
    }
    if (node.type === "list" && formats.has("list") && canHold(node)) return $list(node);
    if (node.type === "blockquote" && formats.has("quote")) {
      const quote = $createQuoteContainerNode();
      quotes += 1;
      $appendBlocks(quote, node.children.map($block));
      quotes -= 1;
      return quote;
    }
    if (node.type === "code" && formats.has("codeBlock")) {
      const code = $createCodeNode([node.lang, node.meta].filter(Boolean).join(" ") || undefined);
      $append(code, shown(node.value));
      return code;
    }
    // A cell past the header's would be left out of the table.
    if (
      node.type === "table" &&
      formats.has("table") &&
      node.children.every((row) => row.children.length <= node.children[0].children.length)
    ) {
      inCell = true;
      const rows = node.children.map((row) =>
        row.children.map((cell) => $words($createParagraphNode(), cell.children))
      );
      inCell = false;
      return $createTable(
        rows,
        node.align?.map((side) => (side === "center" || side === "right" ? side : undefined))
      );
    }
    const literal = formats.has("codeBlock") ? $createSourceNode() : $createParagraphNode();
    const line = quotes ? 0 : (node.position?.start.column ?? 1) - 1;
    $append(literal, written(startOf(node) - line, endOf(node)));
    return literal;
  };

  // Each line but the last is followed by what ends it.
  const lines = markdown.split(/(\r\n?|\n)/);
  return parse(text, formats).children.map((node) => {
    const { start, end } = node.position ?? { start: { line: 1 }, end: { line: 1 } };
    return {
      node: $block(node),
      source: lines.slice((start.line - 1) * 2, end.line * 2 - 1).join(""),
    };
  });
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
  const [first] = parse(`${source}\n\na`, reading.formats).children;
  return (first?.position?.end.offset ?? 0) > source.length;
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
    const next = withLf(this.as.show(this.markdown));
    if (next === this.shown) return;
    this.shown = next;
    $replaceInSource(source, 0, source.getTextContentSize(), next);
  }

  /** Show `markdown`, in place of what is there. */
  $show(markdown: string) {
    if (this.raw) {
      this.markdown = markdown;
      this.shown = withLf(this.as.show(markdown));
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
