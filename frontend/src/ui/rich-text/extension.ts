import { $createCodeNode, $isCodeNode, CodeNode } from "@lexical/code";
import { HistoryExtension } from "@lexical/history";
import { DOMImportExtension } from "@lexical/html";
import {
  $createLinkNode,
  $isAutoLinkNode,
  $isLinkNode,
  $toggleLink,
  AutoLinkNode,
  autoLinkEmailMatcher,
  autoLinkUrlMatcher,
  LinkNode,
  registerAutoLink,
} from "@lexical/link";
import {
  $getTaskListItemChecked,
  $insertList,
  $isListItemNode,
  $isListNode,
  $removeList,
  $setTaskListItemChecked,
  ListItemNode,
  ListNode,
  registerCheckList,
  registerList,
  registerListStrictIndentTransform,
} from "@lexical/list";
import {
  CODE,
  HEADING,
  ORDERED_LIST,
  QUOTE_CONTAINER,
  registerMarkdownShortcuts,
  type Transformer,
  UNORDERED_LIST,
} from "@lexical/markdown";
import {
  $createHeadingNode,
  $createQuoteContainerNode,
  $isHeadingNode,
  $isQuoteContainerNode,
  DRAG_DROP_PASTE,
  HeadingNode,
  type HeadingTagType,
  QuoteContainerNode,
  registerRichText,
} from "@lexical/rich-text";
import { $setBlocksType } from "@lexical/selection";
import { $isTableSelection } from "@lexical/table";
import { $findMatchingParent, IS_APPLE, mergeRegister } from "@lexical/utils";
import {
  $createParagraphNode,
  $createTextNode,
  $getRoot,
  $getSelection,
  $insertNodes,
  $isRangeSelection,
  $isRootNode,
  type AnyLexicalExtension,
  COMMAND_PRIORITY_CRITICAL,
  COMMAND_PRIORITY_HIGH,
  COMMAND_PRIORITY_LOW,
  COPY_COMMAND,
  CUT_COMMAND,
  configExtension,
  defineExtension,
  type ElementNode,
  FORMAT_ELEMENT_COMMAND,
  FORMAT_TEXT_COMMAND,
  INDENT_CONTENT_COMMAND,
  INSERT_LINE_BREAK_COMMAND,
  INSERT_PARAGRAPH_COMMAND,
  isHTMLElement,
  KEY_DOWN_COMMAND,
  type Klass,
  type LexicalEditor,
  type LexicalNode,
  OUTDENT_CONTENT_COMMAND,
  PASTE_COMMAND,
  ParagraphNode,
  RootNode,
  type TextFormatType,
  TextNode,
} from "lexical";

import {
  hasMark,
  indentLines,
  inFence,
  lineStyle,
  linkAt,
  type MarkdownEdit,
  outdentLines,
  removeLink,
  setHeading,
  setLink,
  toggleFence,
  toggleList,
  toggleQuote,
} from "@/ui/markdown/edits";
import { $editSource, $readSource, registerMarkdownSource } from "@/ui/markdown/source";
import {
  $append,
  $readMarkdown,
  $unlink,
  marksFor,
  type Reading,
  type RichTextDocument,
  type RichTextFormat,
} from "@/ui/rich-text/markdown";
import { $readPasted, importRules } from "@/ui/rich-text/paste";
import { $markdownNode, MarkdownNode, SourceNode } from "@/ui/rich-text/source";
import { $oneLine, registerTables, TABLE_NODES } from "@/ui/rich-text/table";
import { $selectedTable } from "@/ui/table-editing";

/** What the caret is in: a text style, or a list. */
export type BlockStyle = "paragraph" | `h${1 | 2 | 3 | 4 | 5 | 6}` | ListKind;
export type ListKind = "bullet" | "number" | "check";

/** Edit the Markdown, where that is what is written in. */
const $inMarkdown = (edit: MarkdownEdit): boolean => {
  const source = $markdownNode();
  if (source) $editSource(source, edit);
  return source !== null;
};

/** The style of the block the selection starts in. */
export const $blockStyle = (): BlockStyle => {
  const selection = $getSelection();
  if (!$isRangeSelection(selection)) return "paragraph";
  const node = $findMatchingParent(
    selection.anchor.getNode(),
    (each) => $isListNode(each) || $isHeadingNode(each)
  );
  if ($isListNode(node)) return node.getListType();
  return $isHeadingNode(node) ? node.getTag() : "paragraph";
};

/** Make the selection a list, or text again where it is that list. */
export const $toggleList = (type: ListKind) => {
  if ($inMarkdown(toggleList(type))) return;
  if ($blockStyle() === type) $removeList();
  else $insertList(type);
};

/** Make the selection a heading, or text again. */
export const $setTextStyle = (style: "paragraph" | HeadingTagType) => {
  if ($inMarkdown(setHeading(style === "paragraph" ? 0 : Number(style.slice(1))))) return;
  $setBlocksType($getSelection(), () =>
    style === "paragraph" ? $createParagraphNode() : $createHeadingNode(style)
  );
};

/** What the selection starts in that `is` finds. */
const $around = <T extends LexicalNode>(
  is: (node: LexicalNode | null | undefined) => node is T
): T | null => {
  const selection = $getSelection();
  return $isRangeSelection(selection) ? $findMatchingParent(selection.anchor.getNode(), is) : null;
};
export const $inQuote = () => $around($isQuoteContainerNode) !== null;
export const $inCode = () => $around($isCodeNode) !== null;

/** The blocks the selection is in, side by side: each the whole of what it
 *  holds, as a list is. */
const $blocksSelected = (): LexicalNode[] => {
  const tops = (nodes: readonly (LexicalNode | null)[]) => [
    ...new Map(nodes.flatMap((node) => (node ? [[node.getKey(), node]] : []))).values(),
  ];
  const nodes = $getSelection()?.getNodes() ?? [];
  const within = tops(nodes.map((node) => node.getTopLevelElement()));
  const together = within.every((node) => node.getParent()?.is(within[0].getParent()));
  if (together) return within;
  return tops(
    nodes.map((node) => $findMatchingParent(node, (each) => $isRootNode(each.getParent())))
  );
};

/** Quote the blocks selected, or take them out of their quote. */
export const $toggleQuote = () => {
  if ($inMarkdown(toggleQuote)) return;
  const quote = $around($isQuoteContainerNode);
  if (quote) {
    for (const child of quote.getChildren()) quote.insertBefore(child);
    quote.remove();
    return;
  }
  const blocks = $blocksSelected();
  const made = $createQuoteContainerNode();
  blocks[0]?.insertBefore(made);
  made.append(...blocks);
};

/** Enter in an empty line at a quote's end leaves the quote. */
const $leaveQuote = (): boolean => {
  const selection = $getSelection();
  if (!$isRangeSelection(selection) || !selection.isCollapsed()) return false;
  const line = selection.anchor.getNode();
  const quote = line.getParent();
  if (!(line instanceof ParagraphNode) || !line.isEmpty()) return false;
  if (!$isQuoteContainerNode(quote) || line.getNextSibling()) return false;
  quote.insertAfter(line);
  if (quote.isEmpty()) quote.remove();
  line.select();
  return true;
};

/** Make the blocks selected one of code, or the code text again. */
export const $toggleCode = () => {
  if ($inMarkdown(toggleFence) || $selectedTable()) return;
  const code = $around($isCodeNode);
  const blocks = code ? [code] : $blocksSelected();
  if (!blocks.length) return;
  const made = code ? $createParagraphNode() : $createCodeNode();
  $append(made, blocks.map((block) => block.getTextContent()).join("\n"));
  blocks[0].insertBefore(made);
  for (const block of blocks) block.remove();
  made.selectEnd();
};

/** What a block of text is, as the text style picker has it. */
export type TextStyle = "paragraph" | HeadingTagType | "quote" | "code";

/** The text style the selection starts in, of its `marks`: a heading in a quote
 *  is a heading. */
export const textStyleOf = ({ style, quote, codeBlock }: Marks): TextStyle => {
  if (codeBlock) return "code";
  if (/^h\d$/.test(style)) return style as HeadingTagType;
  return quote ? "quote" : "paragraph";
};

/** Make the blocks selected what `next` says. */
export const $pickTextStyle = (next: TextStyle) => {
  const before = $marks();
  if (!before || textStyleOf(before) === next) return;
  // Code is only code: out of it first, for anything else.
  if (before.codeBlock) $toggleCode();
  const now = $marks();
  if (!now) return;
  const isHeading = /^h\d$/.test(now.style);
  if (next === "code") {
    // In Markdown the marks are words, which the code would hold.
    if (isHeading) $setTextStyle("paragraph");
    if (now.quote && $markdownNode()) $toggleQuote();
    $toggleCode();
  } else if (next === "quote") {
    if (isHeading) $setTextStyle("paragraph");
    if (!now.quote) $toggleQuote();
  } else if (next !== "paragraph" || isHeading) $setTextStyle(next);
  else if (now.quote) $toggleQuote();
};

/** The link the selection starts in. */
export const $selectedLink = (): LinkNode | null => {
  const selection = $getSelection();
  return $isRangeSelection(selection)
    ? $findMatchingParent(selection.anchor.getNode(), $isLinkNode)
    : null;
};

/** Where the link the selection starts in goes; null outside one. */
export const $linkUrl = (): string | null => {
  const source = $markdownNode();
  const state = source && $readSource(source);
  return source ? ((state && linkAt(state)?.url) ?? null) : ($selectedLink()?.getURL() ?? null);
};

/** Have the link the selection starts in go to `url`, or link what is selected
 *  there. With nothing selected, `typed` stands for its words. */
export const $setLink = (url: string, typed: string) => {
  const source = $markdownNode();
  if (source) {
    if (!$readSource(source)) source.selectEnd();
    $editSource(source, setLink(url, typed));
    return;
  }
  if (!$getSelection()) {
    // Nobody has been in the text yet: the link goes at its end.
    $getRoot().selectEnd();
    $selectedLink()?.selectNext(0, 0);
  }
  const link = $selectedLink();
  const selection = $getSelection();
  if ($isAutoLinkNode(link)) {
    // A bare address says where it goes: to go elsewhere it is a link of its own.
    link.replace($createLinkNode(url), true);
  } else if (link) link.setURL(url);
  else if ($isRangeSelection(selection) && selection.isCollapsed()) {
    // No words to press yet: the address stands for them.
    $insertNodes([$createLinkNode(url).append($createTextNode(typed))]);
  } else $toggleLink(url, { rel: null });
};

/** Leave the words of the link the selection starts in. */
export const $removeLink = () => {
  if ($inMarkdown(removeLink)) return;
  const link = $selectedLink();
  if (link) $unlink(link);
};

/** What the selection is, for the buttons that change it. */
export interface Marks {
  bold: boolean;
  italic: boolean;
  strikethrough: boolean;
  code: boolean;
  quote: boolean;
  codeBlock: boolean;
  /** In a link that can be taken off: not a bare address, which is always one. */
  link: boolean;
  linked: boolean;
  table: boolean;
  style: BlockStyle;
}

/** Null where there is nothing to say it of. */
export const $marks = (): Marks | null => {
  const source = $markdownNode();
  if (source) {
    const state = $readSource(source);
    if (!state) return null;
    const { heading, list, quote } = lineStyle(state);
    const linked = linkAt(state) !== null;
    return {
      bold: hasMark(state, "bold"),
      italic: hasMark(state, "italic"),
      strikethrough: hasMark(state, "strikethrough"),
      code: hasMark(state, "code"),
      quote,
      codeBlock: inFence(state),
      link: linked,
      linked,
      table: false,
      style: list ?? (heading ? (`h${heading}` as HeadingTagType) : "paragraph"),
    };
  }
  const selection = $getSelection();
  if (!$isRangeSelection(selection) && !$isTableSelection(selection)) return null;
  const has = (format: TextFormatType) =>
    $isRangeSelection(selection) && selection.hasFormat(format);
  const link = $selectedLink();
  return {
    bold: has("bold"),
    italic: has("italic"),
    strikethrough: has("strikethrough"),
    code: has("code"),
    quote: $inQuote(),
    codeBlock: $inCode(),
    link: link !== null && !$isAutoLinkNode(link),
    linked: link !== null,
    table: $selectedTable() !== null,
    style: $blockStyle(),
  };
};

/** A list is as deep as its items: one inside another gives it its items. */
const $flatten = (list: ListNode) => {
  const item = list.getParent();
  if (!$isListItemNode(item)) return;
  let after: LexicalNode = item;
  for (const child of list.getChildren()) {
    after.insertAfter(child);
    after = child;
  }
  list.remove();
  if (item.isEmpty()) item.remove();
};

/** What Markdown typed at the caret turns into, in the formats offered. */
const shortcutsFor = (formats: ReadonlySet<RichTextFormat>): Transformer[] => [
  ...(formats.has("heading") ? [HEADING] : []),
  // Only from 1, where a numbered list starts: a year starting a line is text.
  ...(formats.has("list") ? [UNORDERED_LIST, { ...ORDERED_LIST, regExp: /^(\s*)(1)\.\s/ }] : []),
  ...(formats.has("quote") ? [QUOTE_CONTAINER] : []),
  ...(formats.has("codeBlock") ? [CODE] : []),
  ...marksFor(formats),
];

const TEXT_FORMATS = ["bold", "italic", "strikethrough", "code"] as const;
const isOffered = (format: TextFormatType, formats: ReadonlySet<RichTextFormat>) =>
  TEXT_FORMATS.some((each) => each === format && formats.has(each));

/** What the keys with Ctrl or ⌘ do, by where they are on the keyboard: the
 *  format each needs, whether Shift is held too, and the doing. */
const KEYS: Record<string, [RichTextFormat, boolean, (editor: LexicalEditor) => void]> = {
  Digit7: ["list", true, () => $toggleList("number")],
  Digit8: ["list", true, () => $toggleList("bullet")],
  Digit9: ["checklist", true, () => $toggleList("check")],
  KeyX: [
    "strikethrough",
    true,
    (editor) => editor.dispatchCommand(FORMAT_TEXT_COMMAND, "strikethrough"),
  ],
  KeyE: ["code", false, (editor) => editor.dispatchCommand(FORMAT_TEXT_COMMAND, "code")],
  BracketRight: [
    "nestedList",
    false,
    (editor) => editor.dispatchCommand(INDENT_CONTENT_COMMAND, undefined),
  ],
  BracketLeft: [
    "nestedList",
    false,
    (editor) => editor.dispatchCommand(OUTDENT_CONTENT_COMMAND, undefined),
  ],
};

/** `[ ] ` typed at the start of a list's item makes it a box to tick. */
const $typedBox = (node: TextNode) => {
  const item = node.getParent();
  const typed = /^\[([ xX]?)\] /.exec(node.getTextContent());
  const selection = $getSelection();
  if (
    !typed ||
    !$isListItemNode(item) ||
    !item.getFirstChild()?.is(node) ||
    $getTaskListItemChecked(item) !== undefined ||
    !$isRangeSelection(selection) ||
    !selection.isCollapsed() ||
    selection.anchor.key !== node.getKey() ||
    selection.anchor.offset !== typed[0].length
  ) {
    return;
  }
  node.spliceText(0, typed[0].length, "", true);
  $setTaskListItemChecked(item, typed[1].trim() !== "");
  const list = item.getParent();
  if ($isListNode(list) && list.getListType() === "bullet" && list.getChildrenSize() === 1) {
    list.setListType("check");
  }
};

/** Put `nodes` in where the caret is: one paragraph's words, in its line. */
const $insertBlocks = (nodes: readonly LexicalNode[]) => {
  const [only] = nodes;
  $insertNodes(
    nodes.length === 1 && only instanceof ParagraphNode ? only.getChildren() : [...nodes]
  );
};

/** Put in what `markdown` holds where the caret is, or last. */
export const $insertMarkdown = (markdown: string, reading: Reading) => {
  if (!$getSelection()) $getRoot().selectEnd();
  if ($markdownNode()) {
    if (markdown) $getSelection()?.insertRawText(markdown);
    return;
  }
  $insertBlocks($readMarkdown(markdown, reading).map(({ node }) => node));
};

/** Put in what is pasted of the formats offered: what a page's HTML holds,
 *  and plain text as the Markdown it may be where `asMarkdown`. The editor's
 *  own copies, and any other plain text, it takes itself. */
const $paste = (
  event: ClipboardEvent,
  editor: LexicalEditor,
  reading: Reading,
  singleLine: boolean,
  asMarkdown: boolean
): boolean => {
  const data = event.clipboardData;
  const selection = $getSelection();
  if (!data || !selection) return false;
  const html = data.getData("text/html");
  const plain = data.getData("text/plain");
  const source = $markdownNode();
  if ($inCode() && !source) {
    event.preventDefault();
    if (plain) selection.insertRawText(plain);
    return true;
  }
  // A picture copied from a page comes with its HTML too.
  const files = Array.from(data.files ?? []);
  if (files.length && !plain.trim() && editor.dispatchCommand(DRAG_DROP_PASTE, files)) {
    event.preventDefault();
    return true;
  }
  if (source) {
    event.preventDefault();
    if (plain) selection.insertRawText(plain.replace(/\r\n?/g, "\n"));
    return true;
  }
  const own = data.getData("application/x-lexical-editor");
  if (own && !singleLine) {
    try {
      if (JSON.parse(own).namespace === editor._config.namespace) return false;
    } catch {
      // No copy of this editor's.
    }
  }
  if (!html && !(plain && (singleLine || asMarkdown))) return false;
  if (!html && !singleLine) {
    event.preventDefault();
    $insertMarkdown(plain, reading);
    return true;
  }
  const nodes = html
    ? $readPasted(html, reading.formats)
    : [$createTextNode(plain.replace(/\s*\n\s*/g, " "))];
  if (!nodes.length) return false;
  event.preventDefault();
  $insertBlocks(singleLine ? [$oneLine(nodes)] : nodes);
  return true;
};

/** What is copied of the Markdown is its characters, and nothing else. */
const $copyMarkdown = (event: ClipboardEvent | KeyboardEvent | null, cut: boolean): boolean => {
  const source = $markdownNode();
  const selection = $getSelection();
  if (!source || !$isRangeSelection(selection) || selection.isCollapsed()) return false;
  if (!event || !("clipboardData" in event) || !event.clipboardData) return false;
  event.preventDefault();
  event.clipboardData.setData("text/plain", selection.getTextContent());
  if (cut) selection.removeText();
  return true;
};

/** A box to tick, drawn where the bullet would be. */
const BOX =
  "relative -ms-6 list-none ps-6 outline-none before:absolute before:start-0 before:top-0.5 before:size-4 before:cursor-pointer before:rounded before:border before:border-primary focus-visible:before:ring-2 focus-visible:before:ring-ring focus-visible:before:ring-offset-1 before:content-[''] after:cursor-pointer";

/**
 * An editor of paragraphs, and of the formats and the app's own nodes it is
 * given: only the formats offered have a node, and nothing
 * else typed, pasted or dropped stays.
 */
export const richTextExtension = ({
  document,
  markdown,
  reading,
  singleLine,
  editable,
  extension,
  pasteMarkdown = false,
}: {
  document: RichTextDocument;
  markdown: string;
  reading: Reading;
  singleLine: boolean;
  editable: boolean;
  extension?: AnyLexicalExtension;
  pasteMarkdown?: boolean;
}) => {
  const { formats, transformers } = reading;
  // A copy carries its nodes only to an editor that has them all.
  const namespace = ["rich-text", ...formats, extension && "app"].filter(Boolean).join("-");
  const headings: Klass<LexicalNode>[] = formats.has("heading") ? [HeadingNode] : [];
  const lists: Klass<LexicalNode>[] = formats.has("list") ? [ListNode, ListItemNode] : [];
  const links: Klass<LexicalNode>[] = formats.has("link") ? [LinkNode] : [];
  const more: Klass<LexicalNode>[] = [
    ...(formats.has("quote") ? [QuoteContainerNode] : []),
    ...(formats.has("codeBlock") ? [CodeNode, SourceNode] : []),
    ...(formats.has("autolink") ? [AutoLinkNode] : []),
    ...(formats.has("table") ? TABLE_NODES : []),
    MarkdownNode,
  ];
  const nested = formats.has("nestedList");

  const register = (editor: LexicalEditor) => {
    const $plain = (node: ElementNode) => {
      if (node.getFormat()) node.setFormat("");
      if (node.getIndent()) node.setIndent(0);
    };
    const blocks = [ParagraphNode, ...(headings.length ? [HeadingNode] : [])];
    return mergeRegister(
      registerRichText(editor),
      registerMarkdownSource(editor, $markdownNode),
      editor.registerNodeTransform(RootNode, () => document.$hold()),
      editor.registerCommand(
        COPY_COMMAND,
        (event) => $copyMarkdown(event, false),
        COMMAND_PRIORITY_HIGH
      ),
      editor.registerCommand(
        CUT_COMMAND,
        (event) => $copyMarkdown(event, true),
        COMMAND_PRIORITY_HIGH
      ),
      ...(formats.has("table") ? [registerTables(editor)] : []),
      registerMarkdownShortcuts(editor, [...transformers, ...shortcutsFor(formats)]),
      ...blocks.map((block) => editor.registerNodeTransform(block as Klass<ElementNode>, $plain)),
      editor.registerNodeTransform(TextNode, (node) => {
        const coded = $isCodeNode(node.getParent());
        for (const format of [
          ...TEXT_FORMATS,
          "underline",
          "subscript",
          "superscript",
          "highlight",
          "lowercase",
          "uppercase",
          "capitalize",
        ] as const) {
          if (node.hasFormat(format) && (coded || !isOffered(format, formats))) {
            node.toggleFormat(format);
          }
        }
        if (node.getStyle()) node.setStyle("");
      }),
      ...(links.length
        ? [
            editor.registerNodeTransform(LinkNode, (node) => {
              if (!reading.safe(node.getURL())) $unlink(node);
            }),
          ]
        : []),
      ...(lists.length
        ? [
            registerList(editor),
            editor.registerNodeTransform(ListNode, (node) => {
              if (node.getListType() === "check" && !formats.has("checklist")) {
                node.setListType("bullet");
              }
              if (nested) return;
              if (node.getStart() !== 1) node.setStart(1);
              $flatten(node);
            }),
            ...(nested ? [registerListStrictIndentTransform(editor)] : []),
            // Ticking a box opens no keyboard.
            ...(formats.has("checklist")
              ? [
                  registerCheckList(editor, { disableTakeFocusOnClick: true }),
                  editor.registerNodeTransform(TextNode, $typedBox),
                ]
              : []),
            editor.registerNodeTransform(ListItemNode, (node) => {
              // A list item's indent is the list in it, which is taken apart.
              if (node.getFormat()) node.setFormat("");
            }),
          ]
        : []),
      ...(formats.has("quote")
        ? [editor.registerCommand(INSERT_PARAGRAPH_COMMAND, $leaveQuote, COMMAND_PRIORITY_LOW)]
        : []),
      ...(formats.has("autolink")
        ? [
            registerAutoLink(editor, {
              matchers: [autoLinkUrlMatcher, autoLinkEmailMatcher],
              changeHandlers: [],
              excludeParents: [$isLinkNode, $isCodeNode],
              // What can go on an address isn't around one: it grows as it is typed.
              separatorRegex: /[^\p{L}\p{N}/?#&=%~+_@-]/u,
            }),
          ]
        : []),
      editor.registerCommand(
        KEY_DOWN_COMMAND,
        (event) => {
          const [format, shift, run] = KEYS[event.code] ?? [];
          const modifier = IS_APPLE ? event.metaKey : event.ctrlKey;
          if (!format || !formats.has(format) || !run) return false;
          if (!modifier || event.altKey || event.shiftKey !== shift) return false;
          event.preventDefault();
          run(editor);
          return true;
        },
        COMMAND_PRIORITY_HIGH
      ),
      // The browser's own keys for formats that aren't offered do nothing.
      editor.registerCommand(
        FORMAT_TEXT_COMMAND,
        (format) => !isOffered(format, formats) || ($inCode() && !$markdownNode()),
        COMMAND_PRIORITY_CRITICAL
      ),
      editor.registerCommand(FORMAT_ELEMENT_COMMAND, () => true, COMMAND_PRIORITY_CRITICAL),
      // Only a list's item goes in under another.
      editor.registerCommand(
        INDENT_CONTENT_COMMAND,
        () => $inMarkdown(indentLines) || !nested || $around($isListNode) === null,
        COMMAND_PRIORITY_CRITICAL
      ),
      editor.registerCommand(
        OUTDENT_CONTENT_COMMAND,
        () => $inMarkdown(outdentLines),
        COMMAND_PRIORITY_CRITICAL
      ),
      ...(singleLine
        ? [
            editor.registerCommand(INSERT_PARAGRAPH_COMMAND, () => true, COMMAND_PRIORITY_CRITICAL),
            editor.registerCommand(
              INSERT_LINE_BREAK_COMMAND,
              () => true,
              COMMAND_PRIORITY_CRITICAL
            ),
          ]
        : []),
      editor.registerCommand(
        PASTE_COMMAND,
        (event) =>
          "clipboardData" in event &&
          $paste(event as ClipboardEvent, editor, reading, singleLine, pasteMarkdown),
        COMMAND_PRIORITY_HIGH
      )
    );
  };

  return defineExtension({
    name: "@initiative/rich-text",
    namespace,
    editable,
    nodes: () => [...headings, ...lists, ...links, ...more],
    dependencies: [
      HistoryExtension,
      configExtension(DOMImportExtension, { rules: importRules(formats) }),
      ...(extension ? [extension] : []),
    ],
    $initialEditorState: () => document.$show(markdown),
    theme: {
      paragraph: "not-first:mt-2",
      heading: {
        h1: "not-first:mt-4 font-semibold text-xl",
        h2: "not-first:mt-4 font-semibold text-lg",
        h3: "not-first:mt-3 font-semibold text-base",
        h4: "not-first:mt-3 font-semibold text-sm",
        h5: "not-first:mt-3 font-semibold text-sm",
        h6: "not-first:mt-3 font-semibold text-sm",
      },
      list: {
        ul: "not-first:mt-2 list-disc pl-6",
        ol: "not-first:mt-2 list-decimal pl-6",
        listitem: "not-first:mt-1",
        listitemChecked: `${BOX} before:bg-primary after:absolute after:start-1.5 after:top-1 after:h-2 after:w-1 after:rotate-45 after:border-primary-foreground after:border-r-2 after:border-b-2`,
        listitemUnchecked: BOX,
        // What holds a list in an item is no item to look at.
        nested: { listitem: "list-none before:hidden after:hidden [&>ol]:mt-1 [&>ul]:mt-1" },
      },
      link: "text-primary underline underline-offset-4",
      quote: "not-first:mt-2 border-muted-foreground/30 border-l-2 pl-3 text-muted-foreground",
      code: "not-first:mt-2 block whitespace-pre-wrap rounded bg-muted p-2 font-mono text-xs",
      table: "border-collapse",
      tableScrollableWrapper: "not-first:mt-2 overflow-x-auto",
      tableCell: "min-w-16 border border-border px-2 py-1 text-start align-top",
      tableCellHeader: "font-semibold",
      tableCellSelected: "bg-muted",
      tableSelection: "[&_*::selection]:bg-transparent",
      text: {
        bold: "font-semibold",
        italic: "italic",
        strikethrough: "line-through",
        code: "rounded bg-muted px-1 py-0.5 font-mono text-xs",
      },
    },
    register,
  });
};

/** Whether `node` is where the text itself is, and not a control beside it. */
export const inText = (node: EventTarget | null) =>
  isHTMLElement(node) && node.closest("[data-lexical-editor]") !== null;
