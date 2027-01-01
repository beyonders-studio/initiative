import { HistoryExtension } from "@lexical/history";
import { $isLinkNode, LinkNode } from "@lexical/link";
import {
  $insertList,
  $isListItemNode,
  $isListNode,
  $removeList,
  ListItemNode,
  ListNode,
  registerList,
} from "@lexical/list";
import {
  HEADING,
  ORDERED_LIST,
  registerMarkdownShortcuts,
  type Transformer,
  UNORDERED_LIST,
} from "@lexical/markdown";
import { $isHeadingNode, HeadingNode, registerRichText } from "@lexical/rich-text";
import { $findMatchingParent, IS_APPLE, mergeRegister } from "@lexical/utils";
import {
  $getSelection,
  $insertNodes,
  $isRangeSelection,
  type AnyLexicalExtension,
  COMMAND_PRIORITY_CRITICAL,
  COMMAND_PRIORITY_HIGH,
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
  PASTE_COMMAND,
  ParagraphNode,
  TextNode,
} from "lexical";

import {
  $unlink,
  marksFor,
  type Reading,
  type RichTextDocument,
  type RichTextFormat,
} from "@/ui/rich-text/markdown";
import { $nodesOf, type Block, readPasted } from "@/ui/rich-text/paste";

/** What the caret is in: a text style, or a list. */
export type BlockStyle = "paragraph" | `h${1 | 2 | 3 | 4 | 5 | 6}` | "bullet" | "number";

/** The style of the block the selection starts in. */
export const $blockStyle = (): BlockStyle => {
  const selection = $getSelection();
  if (!$isRangeSelection(selection)) return "paragraph";
  const node = $findMatchingParent(
    selection.anchor.getNode(),
    (each) => $isListNode(each) || $isHeadingNode(each)
  );
  if ($isListNode(node)) return node.getListType() === "number" ? "number" : "bullet";
  return $isHeadingNode(node) ? node.getTag() : "paragraph";
};

/** Make the selection a list, or text again where it is that list. */
export const $toggleList = (type: "bullet" | "number") =>
  $blockStyle() === type ? $removeList() : $insertList(type);

/** The link the selection starts in. */
export const $selectedLink = (): LinkNode | null => {
  const selection = $getSelection();
  return $isRangeSelection(selection)
    ? $findMatchingParent(selection.anchor.getNode(), $isLinkNode)
    : null;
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
  ...marksFor(formats),
];

const LIST_KEYS = { Digit7: "number", Digit8: "bullet" } as const;

/** The blocks as one line of text, a space where each ended. */
const inOneLine = (blocks: readonly Block[]): Block => ({
  kind: "paragraph",
  items: [
    blocks
      .flatMap((block) => block.items)
      .flatMap((runs, at) => [
        ...(at ? [{ text: " ", bold: false, italic: false }] : []),
        ...runs.map((run) => ({ ...run, text: run.text.replace(/\s*\n\s*/g, " ") })),
      ]),
  ],
});

/** Put in what a page's HTML holds of the formats offered. The editor's own
 *  copies, and plain text, it takes itself. */
const $paste = (
  event: ClipboardEvent,
  namespace: string,
  reading: Reading,
  singleLine: boolean
): boolean => {
  const data = event.clipboardData;
  if (!data || !$getSelection()) return false;
  const own = data.getData("application/x-lexical-editor");
  if (own && !singleLine) {
    try {
      if (JSON.parse(own).namespace === namespace) return false;
    } catch {
      // No copy of this editor's.
    }
  }
  const html = data.getData("text/html");
  const plain = data.getData("text/plain");
  if (!html && !(singleLine && plain)) return false;
  let blocks: Block[] = html
    ? readPasted(html, reading)
    : [{ kind: "paragraph", items: [[{ text: plain, bold: false, italic: false }]] }];
  if (!blocks.length) return false;
  if (singleLine) blocks = [inOneLine(blocks)];
  event.preventDefault();
  const nodes = $nodesOf(blocks);
  const [only] = nodes;
  // One paragraph's words go in where the caret is.
  $insertNodes(nodes.length === 1 && blocks[0].kind === "paragraph" ? only.getChildren() : nodes);
  return true;
};

/**
 * An editor of paragraphs, headings, flat lists, links, bold and italic, and
 * of the app's own nodes: only the formats offered have a node, and nothing
 * else typed, pasted or dropped stays.
 */
export const richTextExtension = ({
  document,
  markdown,
  reading,
  singleLine,
  editable,
  extension,
}: {
  document: RichTextDocument;
  markdown: string;
  reading: Reading;
  singleLine: boolean;
  editable: boolean;
  extension?: AnyLexicalExtension;
}) => {
  const { formats, transformers } = reading;
  // A copy carries its nodes only to an editor that has them all.
  const namespace = ["rich-text", ...formats, extension && "app"].filter(Boolean).join("-");
  const headings: Klass<LexicalNode>[] = formats.has("heading") ? [HeadingNode] : [];
  const lists: Klass<LexicalNode>[] = formats.has("list") ? [ListNode, ListItemNode] : [];
  const links: Klass<LexicalNode>[] = formats.has("link") ? [LinkNode] : [];

  const register = (editor: LexicalEditor) => {
    const $plain = (node: ElementNode) => {
      if (node.getFormat()) node.setFormat("");
      if (node.getIndent()) node.setIndent(0);
    };
    const blocks = [ParagraphNode, ...(headings.length ? [HeadingNode] : [])];
    return mergeRegister(
      registerRichText(editor),
      registerMarkdownShortcuts(editor, [...transformers, ...shortcutsFor(formats)]),
      ...blocks.map((block) => editor.registerNodeTransform(block as Klass<ElementNode>, $plain)),
      editor.registerNodeTransform(TextNode, (node) => {
        for (const format of [
          "underline",
          "strikethrough",
          "code",
          "subscript",
          "superscript",
          "highlight",
          "lowercase",
          "uppercase",
          "capitalize",
        ] as const) {
          if (node.hasFormat(format)) node.toggleFormat(format);
        }
        for (const format of ["bold", "italic"] as const) {
          if (!formats.has(format) && node.hasFormat(format)) node.toggleFormat(format);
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
              if (node.getListType() === "check") node.setListType("bullet");
              if (node.getStart() !== 1) node.setStart(1);
              $flatten(node);
            }),
            editor.registerNodeTransform(ListItemNode, (node) => {
              // A list item's indent is the list in it, which is taken apart.
              if (node.getFormat()) node.setFormat("");
            }),
            editor.registerCommand(
              KEY_DOWN_COMMAND,
              (event) => {
                const type = LIST_KEYS[event.code as keyof typeof LIST_KEYS];
                const modifier = IS_APPLE ? event.metaKey : event.ctrlKey;
                if (!type || !modifier || !event.shiftKey || event.altKey) return false;
                event.preventDefault();
                $toggleList(type);
                return true;
              },
              COMMAND_PRIORITY_HIGH
            ),
          ]
        : []),
      // The browser's own keys for formats that aren't offered do nothing.
      editor.registerCommand(
        FORMAT_TEXT_COMMAND,
        (format) => !((format === "bold" || format === "italic") && formats.has(format)),
        COMMAND_PRIORITY_CRITICAL
      ),
      editor.registerCommand(FORMAT_ELEMENT_COMMAND, () => true, COMMAND_PRIORITY_CRITICAL),
      editor.registerCommand(INDENT_CONTENT_COMMAND, () => true, COMMAND_PRIORITY_CRITICAL),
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
          $paste(event as ClipboardEvent, namespace, reading, singleLine),
        COMMAND_PRIORITY_HIGH
      )
    );
  };

  return defineExtension({
    name: "@initiative/rich-text",
    namespace,
    editable,
    nodes: () => [...headings, ...lists, ...links],
    dependencies: [HistoryExtension, ...(extension ? [extension] : [])],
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
      },
      link: "text-primary underline underline-offset-4",
      text: { bold: "font-semibold", italic: "italic" },
    },
    register,
  });
};

/** Whether `node` is where the text itself is, and not a control beside it. */
export const inText = (node: EventTarget | null) =>
  isHTMLElement(node) && node.closest("[data-lexical-editor]") !== null;
