import { $createLinkNode } from "@lexical/link";
import { $createListItemNode, $createListNode } from "@lexical/list";
import { $createHeadingNode, type HeadingTagType } from "@lexical/rich-text";
import {
  $createLineBreakNode,
  $createParagraphNode,
  $createTextNode,
  type ElementNode,
} from "lexical";

import type { Reading } from "@/ui/rich-text/markdown";

/** Text of one look. A line break in it is `\n`. */
interface Run {
  text: string;
  bold: boolean;
  italic: boolean;
  url?: string;
}

/** What was pasted of one kind: a list's items, or the one thing any other holds. */
export interface Block {
  kind: "paragraph" | "bullet" | "number" | HeadingTagType;
  items: Run[][];
}

const UNREAD = new Set(["HEAD", "SCRIPT", "STYLE", "TEMPLATE", "TITLE"]);
const BLOCKS =
  /^(?:ADDRESS|ARTICLE|ASIDE|BLOCKQUOTE|BODY|CAPTION|DD|DETAILS|DIV|DL|DT|FIELDSET|FIGCAPTION|FIGURE|FOOTER|FORM|H[1-6]|HEADER|HR|LI|MAIN|NAV|OL|P|PRE|SECTION|SUMMARY|TABLE|TBODY|TFOOT|THEAD|TR|UL)$/;

interface Look {
  bold: boolean;
  italic: boolean;
  url?: string;
  /** Spaces and line breaks are kept as they are. */
  spaced: boolean;
}

const lookOf = (element: HTMLElement, look: Look, { formats, safe }: Reading): Look => {
  const { tagName, style } = element;
  const weight = style.fontWeight;
  const bold = weight
    ? weight === "bold" || weight === "bolder" || Number(weight) >= 600
    : look.bold || tagName === "B" || tagName === "STRONG";
  const italic = style.fontStyle
    ? style.fontStyle !== "normal"
    : look.italic || tagName === "I" || tagName === "EM";
  const href = tagName === "A" ? element.getAttribute("href") : null;
  const url = formats.has("link") && href && safe(href) ? href : look.url;
  const spaced = look.spaced || tagName === "PRE" || /^(?:pre|break-spaces)/.test(style.whiteSpace);
  return {
    bold: bold && formats.has("bold"),
    italic: italic && formats.has("italic"),
    url,
    spaced,
  };
};

/** `runs` without the spaces at the ends of their lines, or the empty lines
 *  around them all. */
const trimmed = (runs: readonly Run[]): Run[] => {
  const kept: Run[] = [];
  for (const run of runs) {
    const starts = /\s$/.test(kept.at(-1)?.text ?? "");
    const leading = kept.length ? (starts ? /^ +/ : /^$/) : /^[ \n]+/;
    const text = run.text.replace(/ *\n */g, "\n").replace(leading, "");
    if (text.startsWith("\n") && kept.length) {
      kept[kept.length - 1].text = (kept.at(-1)?.text ?? "").replace(/ +$/, "");
    }
    if (text) kept.push({ ...run, text });
  }
  while (kept.length) {
    const last = kept[kept.length - 1];
    last.text = last.text.trimEnd();
    if (last.text) break;
    kept.pop();
  }
  return kept;
};

const $append = (parent: ElementNode, runs: readonly Run[]) => {
  for (const { text, bold, italic, url } of runs) {
    const into = url ? $createLinkNode(url) : parent;
    for (const [at, line] of text.split("\n").entries()) {
      if (at > 0) into.append($createLineBreakNode());
      if (!line) continue;
      const node = $createTextNode(line);
      if (bold) node.toggleFormat("bold");
      if (italic) node.toggleFormat("italic");
      into.append(node);
    }
    if (into !== parent) parent.append(into);
  }
  return parent;
};

/** The editor's nodes for `blocks`. */
export const $nodesOf = (blocks: readonly Block[]): ElementNode[] =>
  blocks.map(({ kind, items }) => {
    if (kind === "bullet" || kind === "number") {
      return $createListNode(kind).append(
        ...items.map((item) => $append($createListItemNode(), item))
      );
    }
    const node = kind === "paragraph" ? $createParagraphNode() : $createHeadingNode(kind);
    return $append(node, items[0]);
  });

/**
 * The blocks a pasted page's HTML holds, in the formats offered. Everything
 * else is its plain words: a table's rows are lines, a list in a list is
 * more of its items, and code and quotes are text.
 */
export const readPasted = (html: string, reading: Reading): Block[] => {
  const { formats } = reading;
  const blocks: Block[] = [];
  let runs: Run[] = [];
  // The list whose item is being read, and the item.
  let list: { block: Block; item: Run[] } | null = null;

  const finish = (kind: Block["kind"] = "paragraph") => {
    const words = trimmed(runs);
    runs = [];
    if (!words.length) return;
    if (!list) {
      blocks.push({ kind, items: [words] });
      return;
    }
    // What a list's item holds on lines of its own stays on them.
    if (list.item.length) list.item.push({ text: "\n", bold: false, italic: false });
    else list.block.items.push(list.item);
    list.item.push(...words);
  };

  const read = (node: Node, look: Look) => {
    if (node.nodeType === Node.TEXT_NODE) {
      const text = node.nodeValue ?? "";
      const { bold, italic, url, spaced } = look;
      runs.push({
        text: spaced ? text.replace(/\r\n?/g, "\n") : text.replace(/[ \t\r\n]+/g, " "),
        bold,
        italic,
        url,
      });
      return;
    }
    if (!(node instanceof HTMLElement) || UNREAD.has(node.tagName)) return;
    const { tagName } = node;
    if (tagName === "BR") {
      runs.push({ text: "\n", bold: false, italic: false });
      return;
    }
    const within = lookOf(node, look, reading);
    const children = () => {
      for (const child of node.childNodes) read(child, within);
    };
    if (!BLOCKS.test(tagName)) {
      children();
      // A table's cells, side by side on a line.
      if (tagName === "TD" || tagName === "TH")
        runs.push({ text: " ", bold: false, italic: false });
      return;
    }
    finish();
    const outer = list;
    if ((tagName === "UL" || tagName === "OL") && formats.has("list") && !outer) {
      const block: Block = { kind: tagName === "OL" ? "number" : "bullet", items: [] };
      list = { block, item: [] };
      children();
      finish();
      list = null;
      if (block.items.length) blocks.push(block);
      return;
    }
    if (tagName === "LI" && outer) {
      const around = outer.item;
      outer.item = [];
      children();
      finish();
      // What follows a list in an item is the item's own.
      outer.item = around;
      return;
    }
    children();
    if (/^H[1-6]$/.test(tagName) && formats.has("heading") && !list) {
      // A heading is drawn bold, which its words are not.
      runs = runs.map((run) => ({ ...run, bold: false }));
      finish(tagName.toLowerCase() as HeadingTagType);
    } else {
      finish();
    }
  };

  const page = new DOMParser().parseFromString(html, "text/html");
  read(page.body, { bold: false, italic: false, spaced: false });
  finish();
  return blocks;
};
