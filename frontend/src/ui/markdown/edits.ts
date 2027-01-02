/**
 * The edits a toolbar and its keys make to Markdown written as text.
 *
 * Each is a pure function from what is written and what is selected in it to
 * the same, or null where it has nothing to do. Whatever holds the text
 * applies them: `$editSource` does in an editor's Markdown source, a
 * document's or a comment's.
 *
 * Each toggles: bold on a bold word takes it off, and quote on a quoted block
 * unquotes it.
 */

import { writeDivider } from "@/ui/markdown/table";

/** What is written, and what is selected in it. */
export interface MarkdownSelection {
  value: string;
  start: number;
  end: number;
}

export type MarkdownEdit = (state: MarkdownSelection) => MarkdownSelection | null;

/** Start of the line `index` sits on. */
const lineStart = (value: string, index: number) =>
  index === 0 ? 0 : value.lastIndexOf("\n", index - 1) + 1;

/** End of the line `index` sits on, without the newline itself. */
const lineEnd = (value: string, index: number) => {
  const next = value.indexOf("\n", index);
  return next < 0 ? value.length : next;
};

/** The lines the selection spans. One that takes a line's newline with it ends
 *  at the start of the next line, which nobody selected. */
const blockOf = ({ value, start, end }: MarkdownSelection) => {
  const last = end > start && value[end - 1] === "\n" ? end - 1 : end;
  return { from: lineStart(value, start), to: lineEnd(value, last) };
};

/**
 * Rewrite the lines the selection spans. A selection is then the rewritten
 * lines; a caret keeps its distance from their end, so it is after a marker
 * just put in and what is typed next goes on with the line.
 */
const replaceBlock = (
  state: MarkdownSelection,
  rewrite: (lines: string[]) => string[]
): MarkdownSelection => {
  const { value, start, end } = state;
  const { from, to } = blockOf(state);
  const next = rewrite(value.slice(from, to).split("\n")).join("\n");
  const result = value.slice(0, from) + next + value.slice(to);
  if (start !== end) return { value: result, start: from, end: from + next.length };
  const caret = Math.max(from, from + next.length - (to - start));
  return { value: result, start: caret, end: caret };
};

// Marks within a line.

/** What each mark is written with first, and may be written with. */
const MARKERS = {
  bold: ["**", "__"],
  italic: ["_", "*"],
  strikethrough: ["~~"],
  code: ["`"],
} as const;
export type MarkdownMark = keyof typeof MARKERS;

/** Whether `marker` is in the run of its character that `text` starts or ends
 *  with: `***` is bold and italic, `**` is only bold. */
const runHolds = (text: string, marker: string, side: "start" | "end") => {
  const line = side === "start" ? text : [...text].reverse().join("");
  let run = 0;
  while (line[run] === marker[0]) run += 1;
  return marker.length === 1 ? run % 2 === 1 : run >= marker.length;
};

/** The marker the selection has around it, just outside it or just inside. */
const markerAround = ({ value, start, end }: MarkdownSelection, mark: MarkdownMark) => {
  // Marks are as long as what runs on around them: more of it says nothing.
  const before = value.slice(Math.max(0, start - 8), start);
  const after = value.slice(end, end + 8);
  const selected = value.slice(start, end);
  for (const marker of MARKERS[mark]) {
    if (runHolds(before, marker, "end") && runHolds(after, marker, "start")) {
      return { marker, outside: true };
    }
    if (
      selected.length >= marker.length * 2 &&
      runHolds(selected, marker, "start") &&
      runHolds(selected, marker, "end")
    ) {
      return { marker, outside: false };
    }
  }
  return null;
};

export const hasMark = (state: MarkdownSelection, mark: MarkdownMark) =>
  markerAround(state, mark) !== null;

/** How long the marker is that closes, right after the caret, what was marked
 *  on its line before it. */
const closesAt = ({ value, start, end }: MarkdownSelection, mark: MarkdownMark) => {
  if (start !== end) return 0;
  const before = value.slice(lineStart(value, start), start);
  const after = value.slice(end, end + 8);
  const marker = MARKERS[mark].find(
    (each) => runHolds(after, each, "start") && before.split(each).length % 2 === 0
  );
  return marker?.length ?? 0;
};

/** Mark the selection, or take its mark off. With nothing selected the marks
 *  go in with the caret between them, and at the end of marked words the caret
 *  goes past their mark, so that what is typed next is plain. */
export const toggleMark =
  (mark: MarkdownMark): MarkdownEdit =>
  (state) => {
    const { value, start, end } = state;
    const selected = value.slice(start, end);
    const found = markerAround(state, mark);
    if (!found) {
      const closing = closesAt(state, mark);
      if (closing) return { value, start: start + closing, end: end + closing };
      const marker = MARKERS[mark][0];
      return {
        value: value.slice(0, start) + marker + selected + marker + value.slice(end),
        start: start + marker.length,
        end: end + marker.length,
      };
    }
    const { length } = found.marker;
    return found.outside
      ? {
          value: value.slice(0, start - length) + selected + value.slice(end + length),
          start: start - length,
          end: end - length,
        }
      : {
          value: value.slice(0, start) + selected.slice(length, -length) + value.slice(end),
          start,
          end: end - length * 2,
        };
  };

// Code.

const FENCE = /^ {0,3}(`{3,}|~{3,})/;

/** The fenced code `index` is in, its fences' lines included. */
const fenceAt = (value: string, index: number) => {
  let open: { from: number; inner: number; fence: string } | null = null;
  for (let from = 0; from <= value.length; ) {
    const to = lineEnd(value, from);
    const line = value.slice(from, to);
    const fence = FENCE.exec(line)?.[1];
    if (!open) {
      if (from > index) return null;
      if (fence) open = { from, inner: Math.min(value.length, to + 1), fence };
    } else if (fence?.startsWith(open.fence) && line.trim() === fence) {
      if (index <= to) return { ...open, innerEnd: Math.max(open.inner, from - 1), to };
      open = null;
    }
    from = to + 1;
  }
  return open && { ...open, innerEnd: value.length, to: value.length };
};

export const inFence = ({ value, start }: MarkdownSelection) => fenceAt(value, start) !== null;

/** Fence the selected lines, or take the fences off the code they are in. */
export const toggleFence: MarkdownEdit = (state) => {
  const { value, start, end } = state;
  const around = fenceAt(value, start);
  if (around && end <= around.to) {
    const inner = value.slice(around.inner, around.innerEnd);
    const moved = (at: number) =>
      around.from + Math.min(inner.length, Math.max(0, at - around.inner));
    return {
      value: value.slice(0, around.from) + inner + value.slice(around.to),
      start: start === end ? moved(start) : around.from,
      end: start === end ? moved(end) : around.from + inner.length,
    };
  }
  const { from, to } = blockOf(state);
  const block = value.slice(from, to);
  const runs = block.match(/`{3,}/g) ?? [];
  const fence = "`".repeat(Math.max(2, ...runs.map((run) => run.length)) + 1);
  const fenced = `${fence}\n${block}\n${fence}`;
  const caret = start + fence.length + 1;
  return {
    value: value.slice(0, from) + fenced + value.slice(to),
    start: start === end ? caret : from,
    end: start === end ? caret : from + fenced.length,
  };
};

/** Code, at the size of what is selected: a mark within a line, and fences
 *  around lines. */
export const toggleCode: MarkdownEdit = (state) =>
  state.value.slice(state.start, state.end).includes("\n")
    ? toggleFence(state)
    : toggleMark("code")(state);

// Lines.

/** How a line of a kind starts. */
interface LinePrefix {
  /** The prefix of the nth line: a numbered list counts. */
  prefix: (index: number) => string;
  match: RegExp;
}

const QUOTE: LinePrefix = { prefix: () => "> ", match: /^ *> ?/ };
/** The most specific first: a checklist's item starts as a bullet does. */
const LISTS = {
  check: { prefix: () => "- [ ] ", match: /^ *[-*+] \[[ xX]\] / },
  bullet: { prefix: () => "- ", match: /^ *[-*+] / },
  number: { prefix: (index) => `${index + 1}. `, match: /^ *\d+[.)] / },
} satisfies Record<string, LinePrefix>;
export type MarkdownList = keyof typeof LISTS;
const LIST_KINDS = Object.keys(LISTS) as MarkdownList[];

const listOf = (line: string) => LIST_KINDS.find((kind) => LISTS[kind].match.test(line));
const unlisted = (line: string) => {
  const kind = listOf(line);
  return kind ? line.replace(LISTS[kind].match, "") : line;
};

/** Put a prefix on the lines selected, or take it off where all have it. */
const togglePrefix =
  ({ prefix }: LinePrefix, has: (line: string) => boolean, bare: (line: string) => string) =>
  (state: MarkdownSelection) =>
    replaceBlock(state, (lines) => {
      const written = lines.filter((line) => line.trim());
      if (written.length && written.every(has)) return lines.map(bare);
      let index = 0;
      // An empty line among others keeps them apart; on its own it starts one.
      return lines.map((line) =>
        !line.trim() && lines.length > 1 ? line : prefix(index++) + bare(line)
      );
    });

/** Make the lines a list, text again where they are that list, or this one
 *  where they are another. */
export const toggleList = (kind: MarkdownList): MarkdownEdit =>
  togglePrefix(LISTS[kind], (line) => listOf(line) === kind, unlisted);

export const toggleQuote: MarkdownEdit = togglePrefix(
  QUOTE,
  (line) => QUOTE.match.test(line),
  (line) => line.replace(QUOTE.match, "")
);

/** Take the lines out of whatever list they are in. */
export const removeList: MarkdownEdit = (state) =>
  replaceBlock(state, (lines) => lines.map(unlisted));

const HEADING = /^ {0,3}(#{1,6})(?:[ \t]+|$)/;

/** Make the lines headings of a level from 1 to 6, or text at 0. */
export const setHeading =
  (level: number): MarkdownEdit =>
  (state) =>
    replaceBlock(state, (lines) =>
      lines.map((line) => {
        if (!line.trim() && lines.length > 1) return line;
        const bare = line.replace(HEADING, "");
        return level ? `${"#".repeat(level)} ${bare}` : bare;
      })
    );

/** What the line the selection starts in is. */
export const lineStyle = ({ value, start }: MarkdownSelection) => {
  const line = value.slice(lineStart(value, start), lineEnd(value, start));
  return {
    /** From 1 to 6, or 0 for text. */
    heading: HEADING.exec(line)?.[1].length ?? 0,
    list: listOf(line),
    quote: QUOTE.match.test(line),
  };
};

const indentOf = (line: string) => line.length - line.trimStart().length;

/** Put the lines under the item above them: as far in as its words are. */
export const indentLines: MarkdownEdit = (state) => {
  const { from } = blockOf(state);
  const above = state.value.slice(lineStart(state.value, Math.max(0, from - 1)), from);
  const marker = from > 0 ? /^\s*(?:[-*+]|\d+[.)]) /.exec(above)?.[0] : undefined;
  return replaceBlock(state, (lines) => {
    const now = indentOf(lines[0]);
    const by = marker && marker.length > now ? marker.length - now : 2;
    return lines.map((line) => (line.trim() ? " ".repeat(by) + line : line));
  });
};

/** Bring the lines out to where the nearest line above that is further out is. */
export const outdentLines: MarkdownEdit = (state) => {
  const { from } = blockOf(state);
  const above = state.value.slice(0, from).split("\n").slice(0, -1).reverse();
  return replaceBlock(state, (lines) => {
    const now = indentOf(lines[0]);
    const to = above.find((line) => line.trim() && indentOf(line) < now);
    const by = now - (to === undefined ? 0 : indentOf(to));
    return lines.map((line) => line.slice(Math.min(by, indentOf(line))));
  });
};

/** A line that carries a marker on to the next: its indent, marker and rest. */
const CARRIES = /^(\s*)([-*+] \[[ xX]\] |[-*+] |\d+[.)] |> ?)(.*)$/;

/**
 * Enter. In a list or a quote it carries the marker on, a number one up and a
 * box unticked; on an item with nothing in it, it ends the list. Anywhere else
 * the next line starts as far in as this one.
 */
export const breakLine: MarkdownEdit = (state) => {
  const { value, start, end } = state;
  const from = lineStart(value, start);
  const line = value.slice(from, lineEnd(value, start));
  const [, indent = "", marker, rest = ""] = (!inFence(state) && CARRIES.exec(line)) || [];
  const words = from + indent.length + (marker?.length ?? 0);
  const carries = marker !== undefined && start === end && start >= words;
  if (carries && !rest.trim()) {
    return { value: value.slice(0, from) + value.slice(words), start: from, end: from };
  }
  const next = carries
    ? indent +
      marker
        .replace(/\[[xX]\]/, "[ ]")
        .replace(/^\d+/, (number) => String(Number.parseInt(number, 10) + 1))
    : (/^[ \t]*/.exec(line.slice(0, start - from))?.[0] ?? "");
  const caret = start + 1 + next.length;
  return {
    value: `${value.slice(0, start)}\n${next}${value.slice(end)}`,
    start: caret,
    end: caret,
  };
};

// Links.

/** A link, its words and its address. Not a picture, nor a mention of an
 *  app's, `@[Ada](4)` or `#task[Water](3)`. */
const LINK =
  /(?<![!@\\]|#[\w-]+)\[((?:\\.|[^\]\\\n])*)\]\([ \t]*(<[^<>\n]*>|(?:\\.|[^\s()\\]|\([^\s()]*\))*)([^)\n]*)\)/g;

const unescaped = (text: string) => text.replace(/\\([!-/:-@[-`{-~])/g, "$1");
const target = (url: string) => (/[\s()<>]/.test(url) ? `<${url.replace(/[<>]/g, "\\$&")}>` : url);

/** The link the selection is in: where it is, and what it says. */
export const linkAt = ({ value, start, end }: MarkdownSelection) => {
  const from = lineStart(value, start);
  for (const found of value.slice(from, lineEnd(value, start)).matchAll(LINK)) {
    const at = from + found.index;
    const to = at + found[0].length;
    if (at > start || to < end) continue;
    const [, words, address, title] = found;
    return { from: at, to, words, title, url: unescaped(address.replace(/^<|>$/g, "")) };
  }
  return null;
};

/** Have the link the selection is in go to `url`, or link what is selected
 *  there. With nothing selected, `words` go in, selected to be typed over. */
export const setLink =
  (url: string, words: string): MarkdownEdit =>
  (state) => {
    const { value, start, end } = state;
    const now = linkAt(state);
    const from = now?.from ?? start;
    const to = now?.to ?? end;
    const held = now?.words ?? (value.slice(start, end) || words.replace(/[\\[\]]/g, "\\$&"));
    const link = `[${held}](${target(url)}${now?.title ?? ""})`;
    const typeOver = !now && start === end;
    return {
      value: value.slice(0, from) + link + value.slice(to),
      start: typeOver ? from + 1 : from + link.length,
      end: typeOver ? from + 1 + held.length : from + link.length,
    };
  };

/** Leave the words of the link the selection is in. */
export const removeLink: MarkdownEdit = (state) => {
  const link = linkAt(state);
  if (!link) return null;
  const { value, start, end } = state;
  const moved = (at: number) =>
    link.from + Math.min(link.words.length, Math.max(0, at - link.from - 1));
  return {
    value: value.slice(0, link.from) + link.words + value.slice(link.to),
    start: moved(start),
    end: moved(end),
  };
};

// Blocks.

/** Put a table with a header in, under the line the caret is in, which is in
 *  its first cell then. */
export const insertTable =
  (rows: number, columns: number): MarkdownEdit =>
  ({ value, end }) => {
    const row = `|${"  |".repeat(columns)}`;
    const table = [
      row,
      writeDivider(Array(columns).fill(undefined)),
      ...Array(Math.max(0, rows - 1)).fill(row),
    ];
    const empty = !value.slice(lineStart(value, end), lineEnd(value, end)).trim();
    const before = value.slice(0, empty ? lineStart(value, end) : lineEnd(value, end)).trimEnd();
    const after = value.slice(lineEnd(value, end)).trimStart();
    const lead = before && `${before}\n\n`;
    const caret = lead.length + 2;
    return {
      value: `${lead}${table.join("\n")}${after && `\n\n${after}`}`,
      start: caret,
      end: caret,
    };
  };
