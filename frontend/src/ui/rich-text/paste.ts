import { $createCodeNode } from "@lexical/code";
import {
  $generateNodesFromDOMViaExtension,
  type AnyDOMImportRule,
  CoreImportRules,
  defineImportRule,
  sel,
} from "@lexical/html";
import { LinkImportRules } from "@lexical/link";
import { $isListItemNode, $setTaskListItemChecked, ListImportRules } from "@lexical/list";
import { QuoteContainerRule, RichTextImportRules } from "@lexical/rich-text";
import { $isTableCellNode, TableImportRules } from "@lexical/table";
import { $isElementNode, isInlineDomNode, type LexicalNode } from "lexical";

import { $append, type RichTextFormat } from "@/ui/rich-text/markdown";

/** A heading is drawn bold, which its words are not. */
const PlainHeadingRule = defineImportRule({
  name: "@initiative/heading",
  match: sel.tag("h1", "h2", "h3", "h4", "h5", "h6"),
  $import: (_context, _element, $next) => {
    const made = $next();
    for (const text of made.flatMap((node) =>
      $isElementNode(node) ? node.getAllTextNodes() : []
    )) {
      if (text.hasFormat("bold")) text.toggleFormat("bold");
    }
    return made;
  },
});

const CodeRule = defineImportRule({
  name: "@initiative/code",
  match: sel.tag("pre"),
  $import: (_context, element) => {
    for (const end of element.querySelectorAll("br")) end.replaceWith("\n");
    const text = (element.textContent ?? "").replace(/\r\n?/g, "\n").replace(/^\n|\n$/g, "");
    const code = $createCodeNode();
    $append(code, text);
    return text ? [code] : [];
  },
});

/** A column's side is its cells', which Lexical gives to their words. */
const CellRule = defineImportRule({
  name: "@initiative/cell",
  match: sel.tag("td", "th"),
  $import: (_context, element, $next) => {
    const made = $next();
    const side = element.style.textAlign || element.align;
    for (const cell of made.filter($isTableCellNode)) {
      cell.setFormat(side === "center" || side === "right" ? side : "");
    }
    return made;
  },
});

/** On an item with a box in a list where not every one has. */
const TICK = "data-tick";
const BoxRule = defineImportRule({
  name: "@initiative/box",
  match: sel.tag("li"),
  $import: (_context, element, $next) => {
    const made = $next();
    const tick = element.getAttribute(TICK);
    if (tick) {
      for (const item of made.filter($isListItemNode)) {
        $setTaskListItemChecked(item, tick === "true");
      }
    }
    return made;
  },
});

/** Whether a list's item is ticked; null where it has no box. */
const tickOf = (item: Element): boolean | null => {
  const said = item.getAttribute("aria-checked");
  if (said) return said === "true";
  const box = item.querySelector('input[type="checkbox"]');
  return box?.closest("li") === item ? box.hasAttribute("checked") : null;
};

/** How a page's HTML is read, by the formats offered. What has no rule is the
 *  words in it. */
export const importRules = (formats: ReadonlySet<RichTextFormat>): AnyDOMImportRule[] => [
  ...(formats.has("heading") ? [PlainHeadingRule] : []),
  ...(formats.has("quote") ? [QuoteContainerRule] : []),
  ...(formats.has("heading")
    ? RichTextImportRules.filter(({ name }) => name !== "@lexical/rich-text/blockquote")
    : []),
  ...(formats.has("codeBlock") ? [CodeRule] : []),
  ...(formats.has("list") ? [BoxRule, ...ListImportRules] : []),
  ...(formats.has("link") ? LinkImportRules : []),
  ...(formats.has("table") ? [CellRule, ...TableImportRules] : []),
  ...CoreImportRules,
];

/** What a pasted page's HTML holds. */
export const $readPasted = (html: string, formats: ReadonlySet<RichTextFormat>): LexicalNode[] => {
  const page = new DOMParser().parseFromString(html, "text/html");
  for (const list of page.querySelectorAll("ul, ol")) {
    const items = [...list.children].filter((item) => item.tagName === "LI");
    const ticks = items.map(tickOf);
    // Lexical gives each item a box where one has it.
    const all = ticks.every((tick) => tick !== null);
    for (const [at, item] of items.entries()) {
      item.removeAttribute("aria-checked");
      const tick = formats.has("checklist") ? ticks[at] : null;
      if (tick !== null) item.setAttribute(all ? "aria-checked" : TICK, String(tick));
    }
  }
  for (const table of page.querySelectorAll("table")) {
    // One cell is a page's layout. That, and a table there is no place for, is a
    // line for each row.
    const cells = table.querySelectorAll("td, th").length;
    if (formats.has("table") && cells > 1 && !table.closest("li")) continue;
    for (const row of table.rows) {
      const line = page.createElement("div");
      for (const cell of row.cells) line.append(...cell.childNodes, " ");
      table.before(line);
    }
    table.remove();
  }
  // An item holds lines, not blocks.
  for (const quote of page.querySelectorAll("li blockquote")) {
    const lines = page.createElement("div");
    lines.append(...quote.childNodes);
    quote.replaceWith(lines);
  }
  // The list goes below its item, and the words on its two sides together.
  for (const list of page.querySelectorAll("li > ul, li > ol")) {
    const next = list.nextSibling;
    if (next && isInlineDomNode(next) && next.textContent?.trim())
      list.after(page.createElement("br"));
  }
  return $generateNodesFromDOMViaExtension(page);
};
