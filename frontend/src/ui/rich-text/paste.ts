import { $createCodeNode } from "@lexical/code";
import { $createLinkNode } from "@lexical/link";
import { $createListItemNode, $createListNode, $setTaskListItemChecked } from "@lexical/list";
import {
  $createHeadingNode,
  $createQuoteContainerNode,
  type HeadingTagType,
} from "@lexical/rich-text";
import {
  $createLineBreakNode,
  $createParagraphNode,
  $createTextNode,
  type ElementNode,
} from "lexical";

import type { ColumnAlign } from "@/ui/markdown/table";
import { $append, $appendBlocks, type Reading } from "@/ui/rich-text/markdown";
import { $createTable } from "@/ui/rich-text/table";

const MARKS = ["bold", "italic", "strikethrough", "code"] as const;
type Mark = (typeof MARKS)[number];

/** Text of one look. A line break in it is `\n`. */
interface Run {
  text: string;
  marks: readonly Mark[];
  url?: string;
}

interface Item {
  runs: Run[];
  checked?: boolean;
  lists: ListBlock[];
}
interface ListBlock {
  kind: "bullet" | "number";
  items: Item[];
}

/** What was pasted of one kind. */
export type Block =
  | { kind: "paragraph" | HeadingTagType; runs: Run[] }
  | ListBlock
  | { kind: "quote"; blocks: Block[] }
  | { kind: "code"; text: string }
  | { kind: "table"; rows: Run[][][]; aligns: ColumnAlign[] };

const UNREAD = new Set(["HEAD", "SCRIPT", "STYLE", "TEMPLATE", "TITLE"]);
const BLOCKS =
  /^(?:ADDRESS|ARTICLE|ASIDE|BLOCKQUOTE|BODY|CAPTION|DD|DETAILS|DIV|DL|DT|FIELDSET|FIGCAPTION|FIGURE|FOOTER|FORM|H[1-6]|HEADER|HR|LI|MAIN|NAV|OL|P|PRE|SECTION|SUMMARY|TABLE|TBODY|TFOOT|THEAD|TR|UL)$/;
const MARK_TAGS: Partial<Record<string, Mark>> = {
  B: "bold",
  STRONG: "bold",
  I: "italic",
  EM: "italic",
  S: "strikethrough",
  DEL: "strikethrough",
  STRIKE: "strikethrough",
  CODE: "code",
};

interface Look {
  marks: readonly Mark[];
  url?: string;
  /** Spaces and line breaks are kept as they are. */
  spaced: boolean;
}

const lookOf = (element: HTMLElement, look: Look, { formats, safe }: Reading): Look => {
  const { tagName, style } = element;
  const weight = style.fontWeight;
  const said: Partial<Record<Mark, boolean>> = {
    bold: weight ? weight === "bold" || weight === "bolder" || Number(weight) >= 600 : undefined,
    italic: style.fontStyle ? style.fontStyle !== "normal" : undefined,
    strikethrough: /line-through/.test(style.textDecoration) || undefined,
  };
  const href = tagName === "A" ? element.getAttribute("href") : null;
  return {
    marks: MARKS.filter(
      (mark) =>
        formats.has(mark) &&
        (said[mark] ?? (look.marks.includes(mark) || MARK_TAGS[tagName] === mark))
    ),
    url: formats.has("link") && href && safe(href) ? href : look.url,
    spaced: look.spaced || tagName === "PRE" || /^(?:pre|break-spaces)/.test(style.whiteSpace),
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

const $withRuns = <T extends ElementNode>(parent: T, runs: readonly Run[]): T => {
  for (const { text, marks, url } of runs) {
    const into = url ? $createLinkNode(url) : parent;
    for (const [at, line] of text.split("\n").entries()) {
      if (at > 0) into.append($createLineBreakNode());
      if (!line) continue;
      const node = $createTextNode(line);
      for (const mark of marks) node.toggleFormat(mark);
      into.append(node);
    }
    if (into !== parent) parent.append(into);
  }
  return parent;
};

const $listOf = ({ kind, items }: ListBlock): ElementNode => {
  const tasks = items.length > 0 && items.every((item) => item.checked !== undefined);
  const list = $createListNode(tasks && kind === "bullet" ? "check" : kind);
  for (const { runs, checked, lists } of items) {
    const item = $withRuns($createListItemNode(), runs);
    list.append(item);
    if (checked !== undefined) $setTaskListItemChecked(item, checked);
    for (const inner of lists) list.append($createListItemNode().append($listOf(inner)));
  }
  return list;
};

/** The editor's nodes for `blocks`. */
export const $nodesOf = (blocks: readonly Block[]): ElementNode[] =>
  blocks.map((block) => {
    switch (block.kind) {
      case "bullet":
      case "number":
        return $listOf(block);
      case "quote": {
        const quote = $createQuoteContainerNode();
        $appendBlocks(quote, $nodesOf(block.blocks));
        return quote;
      }
      case "code": {
        const code = $createCodeNode();
        $append(code, block.text);
        return code;
      }
      case "table":
        return $createTable(
          block.rows.map((row) => row.map((runs) => $withRuns($createParagraphNode(), runs))),
          block.aligns
        );
      case "paragraph":
        return $withRuns($createParagraphNode(), block.runs);
      default:
        return $withRuns($createHeadingNode(block.kind), block.runs);
    }
  });

const runsOf = (block: Block): Run[][] => {
  if (block.kind === "code") return [[{ text: block.text, marks: [] }]];
  if (block.kind === "quote") return block.blocks.flatMap(runsOf);
  if (block.kind === "table") return block.rows.flat();
  if (!("items" in block)) return [block.runs];
  return block.items.flatMap((item) => [item.runs, ...item.lists.flatMap(runsOf)]);
};

/** The blocks as one line of text, a space where each ended. */
export const inOneLine = (blocks: readonly Block[]): Block[] =>
  blocks.length
    ? [
        {
          kind: "paragraph",
          runs: blocks
            .flatMap(runsOf)
            .flatMap((runs, at) => [
              ...(at ? [{ text: " ", marks: [] }] : []),
              ...runs.map((run) => ({ ...run, text: run.text.replace(/\s*\n\s*/g, " ") })),
            ]),
        },
      ]
    : [];

/** What `element` shows as text, its line breaks kept. */
const plainText = (element: HTMLElement) => {
  const copy = element.cloneNode(true) as HTMLElement;
  for (const end of copy.querySelectorAll("br")) end.replaceWith("\n");
  return (copy.textContent ?? "").replace(/\r\n?/g, "\n").replace(/^\n|\n$/g, "");
};

/** Whether a list's item is a box that is ticked; undefined for no box. */
const tickOf = (item: HTMLElement): boolean | undefined => {
  if (item.getAttribute("role") === "checkbox") return item.getAttribute("aria-checked") === "true";
  const box = item.querySelector<HTMLInputElement>('input[type="checkbox"]');
  return box?.closest("li") === item ? box.hasAttribute("checked") : undefined;
};

/**
 * The blocks a pasted page's HTML holds, in the formats offered. Everything
 * else is its plain words: where they aren't offered, a table's rows are lines,
 * a list in a list is more of its items, and code and quotes are text.
 */
export const readPasted = (html: string, reading: Reading): Block[] => {
  const { formats } = reading;
  let blocks: Block[] = [];
  let runs: Run[] = [];
  // The list whose item is being read, and the item.
  let list: { block: ListBlock; item: Item } | null = null;

  const finish = (kind: "paragraph" | HeadingTagType = "paragraph") => {
    const words = trimmed(runs);
    runs = [];
    if (!words.length) return;
    if (!list) {
      blocks.push({ kind, runs: words });
      return;
    }
    // What a list's item holds on lines of its own stays on them.
    const { item, block } = list;
    if (item.runs.length) item.runs.push({ text: "\n", marks: [] });
    else if (!block.items.includes(item)) block.items.push(item);
    item.runs.push(...words);
  };

  const read = (node: Node, look: Look) => {
    if (node.nodeType === Node.TEXT_NODE) {
      const text = node.nodeValue ?? "";
      const { marks, url, spaced } = look;
      runs.push({
        text: spaced ? text.replace(/\r\n?/g, "\n") : text.replace(/[ \t\r\n]+/g, " "),
        marks,
        url,
      });
      return;
    }
    if (!(node instanceof HTMLElement) || UNREAD.has(node.tagName)) return;
    const { tagName } = node;
    if (tagName === "BR") {
      runs.push({ text: "\n", marks: [] });
      return;
    }
    const within = lookOf(node, look, reading);
    const children = () => {
      for (const child of node.childNodes) read(child, within);
    };
    if (!BLOCKS.test(tagName)) {
      children();
      // A table's cells, side by side on a line.
      if (tagName === "TD" || tagName === "TH") runs.push({ text: " ", marks: [] });
      return;
    }
    finish();
    const outer = list;
    if (tagName === "PRE" && formats.has("codeBlock") && !outer) {
      const text = plainText(node);
      if (text) blocks.push({ kind: "code", text });
      return;
    }
    if (tagName === "BLOCKQUOTE" && formats.has("quote") && !outer) {
      const around = blocks;
      blocks = [];
      children();
      finish();
      const quoted = blocks;
      blocks = around;
      if (quoted.length) blocks.push({ kind: "quote", blocks: quoted });
      return;
    }
    if (node instanceof HTMLTableElement && formats.has("table") && !outer) {
      const cells = [...node.rows].map((row) => [...row.cells]);
      // One cell is a page's layout, not a table.
      if (cells.flat().length > 1) {
        const around = blocks;
        const rows = cells.map((row) =>
          row.flatMap((cell) => {
            blocks = [];
            const look = lookOf(cell, within, reading);
            for (const child of cell.childNodes) read(child, look);
            finish();
            const [line] = inOneLine(blocks);
            const words = line && "runs" in line ? line.runs : [];
            // One across several columns leaves the rest of them empty.
            return [words, ...Array.from({ length: cell.colSpan - 1 }, () => [])];
          })
        );
        const aligns = cells[0].flatMap((cell): ColumnAlign[] => {
          const align = cell.style.textAlign || cell.getAttribute("align");
          const side = align === "center" || align === "right" ? align : undefined;
          return Array.from({ length: cell.colSpan }, () => side);
        });
        blocks = around;
        blocks.push({ kind: "table", rows, aligns });
        return;
      }
    }
    const nested = formats.has("nestedList") && Boolean(outer?.block.items.length);
    if ((tagName === "UL" || tagName === "OL") && formats.has("list") && (!outer || nested)) {
      const block: ListBlock = { kind: tagName === "OL" ? "number" : "bullet", items: [] };
      // A list may be in the item, or beside it in its list.
      const holder = outer?.block.items.at(-1);
      list = { block, item: { runs: [], lists: [] } };
      children();
      finish();
      list = outer;
      if (!block.items.length) return;
      if (holder) holder.lists.push(block);
      else blocks.push(block);
      return;
    }
    if (tagName === "LI" && outer) {
      const around = outer.item;
      outer.item = {
        runs: [],
        checked: formats.has("checklist") ? tickOf(node) : undefined,
        lists: [],
      };
      children();
      finish();
      // What follows a list in an item is the item's own.
      outer.item = around;
      return;
    }
    children();
    if (/^H[1-6]$/.test(tagName) && formats.has("heading") && !list) {
      // A heading is drawn bold, which its words are not.
      runs = runs.map((run) => ({ ...run, marks: run.marks.filter((mark) => mark !== "bold") }));
      finish(tagName.toLowerCase() as HeadingTagType);
    } else {
      finish();
    }
  };

  const page = new DOMParser().parseFromString(html, "text/html");
  read(page.body, { marks: [], spaced: false });
  finish();
  return blocks;
};
