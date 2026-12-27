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

const REFERENCE = /\[\^([^\]\s]+)\]/;
const DEFINITION = /^\[\^([^\]\s]+)\]:[ \t]*(.*)$/;
const INDENT = /^(?: {4}|\t)/;

/** `markdown` without the words of its footnotes, and those by their name. One
 *  that nothing refers to stays in the text. */
function takeNotes(markdown: string): [body: string, notes: Map<string, string>] {
  const body: string[] = [];
  const notes = new Map<string, string>();
  const lines = markdown.split("\n");
  let fence: string | undefined;
  for (let at = 0; at < lines.length; at++) {
    const mark = /^ {0,3}(`{3,}|~{3,})/.exec(lines[at])?.[1];
    if (mark && !fence) fence = mark;
    else if (mark && fence && mark.startsWith(fence)) fence = undefined;
    const [, name, first] = (!fence && DEFINITION.exec(lines[at])) || [];
    if (name === undefined || markdown.split(`[^${name}]`).length < 3) {
      body.push(lines[at]);
      continue;
    }
    const words = [first];
    for (let next = at + 1; next < lines.length; next++) {
      const blank = !lines[next].trim();
      const goesOn = INDENT.test(lines[next]);
      // A line right under goes on with it, as a paragraph's does.
      const under = next === at + 1 + words.length - 1 && words[words.length - 1].trim();
      if (!blank && !goesOn && (!under || DEFINITION.test(lines[next]))) break;
      words.push(lines[next].replace(INDENT, ""));
    }
    at += words.length - 1;
    notes.set(name, words.join("\n").trim());
    // What came before it and what comes after stay apart.
    body.push("");
  }
  return [body.join("\n"), notes];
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
    const match = REFERENCE.exec(node.getTextContent());
    const words = match && notes.get(match[1]);
    if (!match || words === undefined || words === null) return;
    const end = match.index + match[0].length;
    const pieces = node.splitText(match.index, end);
    const reference = pieces[match.index ? 1 : 0];
    const footnote = $createFootnoteNode();
    reference.replace(footnote);
    const note = $noteOf(footnote);
    if (words && note) $convertFromMarkdownString(words, transformers, note);
    const rest = pieces[match.index ? 2 : 1];
    if (rest) $place(rest);
  };
  for (const node of notes.size ? $read(body) : $read(markdown)) if (notes.size) $place(node);
}
