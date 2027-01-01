import {
  INSERT_CHECK_LIST_COMMAND,
  INSERT_ORDERED_LIST_COMMAND,
  INSERT_UNORDERED_LIST_COMMAND,
  REMOVE_LIST_COMMAND,
} from "@lexical/list";
import { INSERT_TABLE_COMMAND } from "@lexical/table";
import { mergeRegister } from "@lexical/utils";
import {
  $createRangeSelection,
  $getSelection,
  $isRangeSelection,
  $isTextNode,
  $setSelection,
  COMMAND_PRIORITY_BEFORE_HIGH,
  COMMAND_PRIORITY_HIGH,
  type ElementNode,
  FORMAT_TEXT_COMMAND,
  INSERT_PARAGRAPH_COMMAND,
  type LexicalEditor,
  type PointType,
} from "lexical";

import {
  breakLine,
  insertTable,
  type MarkdownEdit,
  type MarkdownSelection,
  removeList,
  toggleCode,
  toggleList,
  toggleMark,
} from "@/ui/markdown/edits";

/** How far into what `source` says a point is; null for one outside it. */
const $offsetOf = (source: ElementNode, point: PointType): number | null => {
  const node = point.getNode();
  const children = source.getChildren();
  const index = node.is(source) ? point.offset : children.findIndex((child) => child.is(node));
  if (index < 0) return null;
  const before = children
    .slice(0, index)
    .reduce((size, child) => size + child.getTextContentSize(), 0);
  return node.is(source) ? before : before + point.offset;
};

const $setPoint = (source: ElementNode, point: PointType, offset: number) => {
  let left = offset;
  for (const [index, child] of source.getChildren().entries()) {
    const size = child.getTextContentSize();
    if ($isTextNode(child) ? left <= size : left < size) {
      if ($isTextNode(child)) point.set(child.getKey(), left, "text");
      else point.set(source.getKey(), index, "element");
      return;
    }
    left -= size;
  }
  point.set(source.getKey(), source.getChildrenSize(), "element");
};

/** Select from `start` to `end` of what `source` says. */
export const $selectSource = (source: ElementNode, start: number, end = start) => {
  const selection = $createRangeSelection();
  $setPoint(source, selection.anchor, start);
  $setPoint(source, selection.focus, end);
  $setSelection(selection);
  return selection;
};

/** What `source` says and what is selected in it; null for a selection that
 *  isn't all in it. */
export const $readSource = (source: ElementNode): MarkdownSelection | null => {
  const selection = $getSelection();
  if (!$isRangeSelection(selection)) return null;
  const anchor = $offsetOf(source, selection.anchor);
  const focus = $offsetOf(source, selection.focus);
  if (anchor === null || focus === null) return null;
  return {
    value: source.getTextContent(),
    start: Math.min(anchor, focus),
    end: Math.max(anchor, focus),
  };
};

/** Have `source` say `next`. Only what differs is written, so that the rest
 *  stays whose it is where others write in it too. */
export const $writeSource = (source: ElementNode, next: string) => {
  const now = source.getTextContent();
  const most = Math.min(now.length, next.length);
  let start = 0;
  while (start < most && now[start] === next[start]) start += 1;
  let same = 0;
  while (same < most - start && now.at(-1 - same) === next.at(-1 - same)) same += 1;
  if (start === now.length && start === next.length) return;
  const selection = $selectSource(source, start, now.length - same);
  const text = next.slice(start, next.length - same);
  if (text) selection.insertRawText(text);
  else selection.removeText();
};

/** Write `words` in place of what is from `start` to `end`, the selection
 *  staying on what it was on. */
export const $replaceInSource = (
  source: ElementNode,
  start: number,
  end: number,
  words: string
) => {
  const now = $readSource(source);
  const text = source.getTextContent();
  $writeSource(source, text.slice(0, start) + words + text.slice(end));
  if (!now) {
    $setSelection(null);
    return;
  }
  const moved = (at: number) => {
    if (at <= start) return at;
    return at >= end ? at + words.length - (end - start) : start + words.length;
  };
  $selectSource(source, moved(now.start), moved(now.end));
};

/** Make an edit to the Markdown `source` holds, where the selection is. */
export const $editSource = (source: ElementNode, edit: MarkdownEdit): boolean => {
  const now = $readSource(source);
  const next = now && edit(now);
  if (!next) return false;
  $writeSource(source, next.value);
  $selectSource(source, next.start, next.end);
  return true;
};

/**
 * Has the keys and buttons that format text write Markdown where the text is
 * its Markdown: `$source` finds the block that holds it, or null where there
 * is none. Enter goes on with a list. The documents' Markdown source and the
 * Markdown view of a rich text are both this.
 */
export const registerMarkdownSource = (
  editor: LexicalEditor,
  $source: () => ElementNode | null
): (() => void) => {
  const $edit = (edit: MarkdownEdit) => {
    const source = $source();
    return source !== null && $editSource(source, edit);
  };
  return mergeRegister(
    editor.registerCommand(
      FORMAT_TEXT_COMMAND,
      (format) => {
        if (format === "code") return $edit(toggleCode);
        if (format === "bold" || format === "italic" || format === "strikethrough") {
          return $edit(toggleMark(format));
        }
        return false;
      },
      COMMAND_PRIORITY_BEFORE_HIGH
    ),
    editor.registerCommand(
      INSERT_UNORDERED_LIST_COMMAND,
      () => $edit(toggleList("bullet")),
      COMMAND_PRIORITY_BEFORE_HIGH
    ),
    editor.registerCommand(
      INSERT_ORDERED_LIST_COMMAND,
      () => $edit(toggleList("number")),
      COMMAND_PRIORITY_BEFORE_HIGH
    ),
    editor.registerCommand(
      INSERT_CHECK_LIST_COMMAND,
      () => $edit(toggleList("check")),
      COMMAND_PRIORITY_BEFORE_HIGH
    ),
    editor.registerCommand(
      REMOVE_LIST_COMMAND,
      () => $edit(removeList),
      COMMAND_PRIORITY_BEFORE_HIGH
    ),
    editor.registerCommand(
      INSERT_TABLE_COMMAND,
      ({ rows, columns }) => $edit(insertTable(Number(rows), Number(columns))),
      COMMAND_PRIORITY_BEFORE_HIGH
    ),
    editor.registerCommand(INSERT_PARAGRAPH_COMMAND, () => $edit(breakLine), COMMAND_PRIORITY_HIGH)
  );
};
