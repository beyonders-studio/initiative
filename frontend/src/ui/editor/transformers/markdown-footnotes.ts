import { $isCodeNode } from "@lexical/code";
import {
  $convertFromMarkdownString,
  $convertToMarkdownString,
  type TextMatchTransformer,
  type Transformer,
} from "@lexical/markdown";
import {
  $getNodeByKey,
  $isElementNode,
  $isTextNode,
  type ElementNode,
  type LexicalNode,
} from "lexical";

import {
  $createFootnoteNode,
  $isFootnoteNode,
  $noteOf,
  FootnoteNode,
} from "@/ui/editor/extensions/footnote-extension";

/*
 * Footnotes as Markdown writes them (GitHub, Pandoc, Obsidian): a reference in
 * the text, and its words on their own, what goes on past their first line
 * indented:
 *
 *   A word[^1] and more.
 *
 *   [^1]: Its words.
 */

/** A footnote while a document is being written: numbered once all of it is. */
const HELD = /\[\^\uE000(\w+)\]/g;

export const FOOTNOTE: TextMatchTransformer = {
  dependencies: [FootnoteNode],
  type: "text-match",
  // Read with its words (`$readFootnotes`), never as it is typed.
  regExp: /(?!)/,
  export: (node) => ($isFootnoteNode(node) ? `[^\uE000${node.getKey()}]` : null),
};

/** `container` as Markdown, its footnotes' words after the rest. */
export function $writeMarkdown(transformers: Transformer[], container: ElementNode): string {
  const notes: string[] = [];
  const text = $convertToMarkdownString(transformers, container).replace(HELD, (_, key) => {
    const node = $getNodeByKey(key);
    const words = $isFootnoteNode(node) ? $noteOf(node) : null;
    const written = words ? $convertToMarkdownString(transformers, words) : "";
    const number = notes.length + 1;
    notes.push(`[^${number}]: ${written.replace(/\n(?!\n|$)/g, "\n    ")}`.trimEnd());
    return `[^${number}]`;
  });
  return [text, ...notes].join("\n\n");
}

const REFERENCE = /\[\^([^\]\s]+)\]/g;
const DEFINITION = /^\[\^([^\]\s]+)\]:[ \t]*(.*)$/;
const INDENT = /^(?: {4}|\t)/;
/** Opens a definition that stays in the text, so it isn't read as a reference. */
const KEPT = "[\uE000^";
const FENCE = /^ {0,3}(`{3,}|~{3,})/;
const INLINE_CODE = /(`+)(?!`).*?[^`]\1(?!`)/g;
/** What starts a block of its own right under a paragraph: a heading, quote,
 *  table, columns, list, code or rule. */
const BLOCK =
  /^ {0,3}(?:#{1,6}\s|[>|]|:{3}|(?:[-*+]|\d+[.)])\s|`{3}|~{3}|([-*_])(?:\s*\1){2,}\s*$)/;

/** `markdown` without the words of its footnotes, and those by their name. One
 *  that nothing refers to stays in the text, as does a second of one name. */
function takeNotes(markdown: string): [body: string, notes: Map<string, string>] {
  const body: { text: string; name?: string; again?: boolean }[] = [];
  const notes = new Map<string, string>();
  const referred = new Set<string>();
  const lines = markdown.split("\n");
  let fence: string | undefined;
  for (let at = 0; at < lines.length; at++) {
    const mark = FENCE.exec(lines[at])?.[1];
    if (mark && !fence) fence = mark;
    else if (mark && fence && mark.startsWith(fence)) fence = undefined;
    const [, name, first] = (!fence && DEFINITION.exec(lines[at])) || [];
    if (name === undefined || notes.has(name)) {
      body.push({ text: lines[at], name, again: true });
      if (!fence) {
        const prose = (first ?? lines[at]).replace(INLINE_CODE, "");
        for (const [, to] of prose.matchAll(REFERENCE)) referred.add(to);
      }
      continue;
    }
    const words = [first];
    for (let next = at + 1; next < lines.length; next++) {
      const blank = !lines[next].trim();
      const goesOn = INDENT.test(lines[next]);
      // Plain words right under go on with it, as a paragraph's do.
      const under = words[words.length - 1].trim();
      const apart = DEFINITION.test(lines[next]) || BLOCK.test(lines[next]);
      if (!blank && !goesOn && (!under || apart)) break;
      words.push(lines[next].replace(INDENT, ""));
    }
    body.push({ text: lines.slice(at, at + words.length).join("\n"), name });
    at += words.length - 1;
    notes.set(name, words.join("\n").trim());
  }
  for (const name of notes.keys()) if (!referred.has(name)) notes.delete(name);
  // What came before a footnote's words and what comes after stay apart.
  const left = body.map(({ text, name, again }) => {
    if (name === undefined || !notes.has(name)) return text;
    return again ? text.replace("[^", KEPT) : "";
  });
  return [left.join("\n"), notes];
}

/** Read `markdown` through `$read`, which is given it without its footnotes'
 *  words, and put each footnote where the nodes read refer to it. */
export function $readFootnotes(
  markdown: string,
  transformers: Transformer[],
  $read: (markdown: string) => readonly LexicalNode[]
): void {
  const [body, notes] = takeNotes(markdown);
  const $place = (node: LexicalNode) => {
    if ($isElementNode(node)) {
      if (!$isCodeNode(node)) for (const child of node.getChildren()) $place(child);
      return;
    }
    if (!$isTextNode(node) || node.hasFormat("code")) return;
    const text = node.getTextContent();
    const references = [...text.matchAll(REFERENCE)];
    const match = references.find(([, name]) => notes.has(name));
    if (!match) {
      if (text.includes(KEPT)) node.setTextContent(text.replaceAll(KEPT, "[^"));
      return;
    }
    const words = notes.get(match[1]);
    const end = match.index + match[0].length;
    const pieces = node.splitText(match.index, end);
    const reference = pieces[match.index ? 1 : 0];
    if (match.index) $place(pieces[0]);
    const footnote = $createFootnoteNode();
    reference.replace(footnote);
    const note = $noteOf(footnote);
    if (words && note) $convertFromMarkdownString(words, transformers, note);
    const rest = pieces[match.index ? 2 : 1];
    if (rest) $place(rest);
  };
  for (const node of notes.size ? $read(body) : $read(markdown)) if (notes.size) $place(node);
}
