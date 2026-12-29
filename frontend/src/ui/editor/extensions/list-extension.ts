import { effect, getExtensionDependencyFromEditor } from "@lexical/extension";
import {
  $getListDepth,
  $insertList,
  $isListItemNode,
  $isListNode,
  $removeList,
  ListNode,
  type ListType,
} from "@lexical/list";
import { $findMatchingParent, IS_APPLE, mergeRegister } from "@lexical/utils";
import type { ElementNode, RangeSelection } from "lexical";
import {
  $getNodeByKey,
  $getSelection,
  $getState,
  $isElementNode,
  $isRangeSelection,
  $setState,
  COMMAND_PRIORITY_CRITICAL,
  COMMAND_PRIORITY_NORMAL,
  createState,
  defineExtension,
  INDENT_CONTENT_COMMAND,
  isHTMLElement,
  KEY_DOWN_COMMAND,
} from "lexical";

import { type ImagesConfig, ImagesExtension } from "@/ui/editor/extensions/images-extension";
import { SuggestionsExtension } from "@/ui/editor/suggestions/suggestions-extension";
import { BLOCKED_URL, sanitizeUrl } from "@/ui/lib/safeUrl";

const MAX_DEPTH = 7;

function getElementNodesInSelection(selection: RangeSelection): Set<ElementNode> {
  const nodesInSelection = selection.getNodes();

  if (nodesInSelection.length === 0) {
    return new Set([
      selection.anchor.getNode().getParentOrThrow(),
      selection.focus.getNode().getParentOrThrow(),
    ]);
  }

  return new Set(nodesInSelection.map((n) => ($isElementNode(n) ? n : n.getParentOrThrow())));
}

function $shouldPreventIndent(maxDepth: number): boolean {
  const selection = $getSelection();

  if (!$isRangeSelection(selection)) {
    return false;
  }

  const elementNodesInSelection = getElementNodesInSelection(selection);
  let totalDepth = 0;

  for (const elementNode of Array.from(elementNodesInSelection)) {
    if ($isListNode(elementNode)) {
      totalDepth = Math.max($getListDepth(elementNode) + 1, totalDepth);
    } else if ($isListItemNode(elementNode)) {
      const parent = elementNode.getParent();
      if (!$isListNode(parent)) {
        throw new Error("DocumentListExtension: A ListItemNode must have a ListNode for a parent.");
      }
      totalDepth = Math.max($getListDepth(parent) + 1, totalDepth);
    }
  }

  return totalDepth > maxDepth;
}

/** The digit that makes each list with Ctrl+Shift (⇧⌘ on a Mac): Google
 *  Docs' keys. */
export const LIST_SHORTCUT_KEYS = {
  number: "7",
  bullet: "8",
  check: "9",
} as const satisfies Record<ListType, string>;

/** How a numbered list's level can count, as CSS names it: Word's numbering
 *  library. */
export const NUMBER_FORMATS = [
  "decimal",
  "lower-alpha",
  "upper-alpha",
  "lower-roman",
  "upper-roman",
] as const;
export type NumberFormat = (typeof NUMBER_FORMATS)[number];

/** A list level's chosen format, kept on its list; without one it counts as
 *  the theme has its depth count. */
const numberFormatState = createState("numberFormat", {
  parse: (value): NumberFormat | undefined => NUMBER_FORMATS.find((format) => format === value),
});

/** What a bulleted list's level is marked with: a character, or a picture. */
export type Bullet = string | { src: string };

/** A saved bullet, or none where it is no bullet this draws. */
export const parseBullet = (value: unknown): Bullet | undefined => {
  if (typeof value === "string") return /^[^\s\p{C}]$/u.test(value) ? value : undefined;
  const src = (value as { src?: unknown } | null | undefined)?.src;
  return typeof src === "string" && sanitizeUrl(src) !== BLOCKED_URL ? { src } : undefined;
};

/** A list level's chosen bullet, kept on its list; without one it has the
 *  theme's disc. */
const bulletState = createState("bullet", {
  parse: parseBullet,
  isEqual: (a, b) => a === b || (typeof a === "object" && typeof b === "object" && a.src === b.src),
});

/** The list the selection starts in. */
export const $selectedList = (): ListNode | null => {
  const selection = $getSelection();
  return $isRangeSelection(selection)
    ? $findMatchingParent(selection.anchor.getNode(), $isListNode)
    : null;
};

export const $setNumberFormat = (list: ListNode, format: NumberFormat) =>
  $setState(list, numberFormatState, format);

/** The format a list counts in, which only a numbered list does. */
const $numberFormat = (list: ListNode) =>
  list.getListType() === "number" ? $getState(list, numberFormatState) : undefined;

/** The bulleted list the selection starts in, made of what is selected where
 *  that is in none. */
export const $selectedBulletList = (): ListNode | null => {
  if ($selectedList()?.getListType() !== "bullet") $insertList("bullet");
  return $selectedList();
};

/** Mark a list with `bullet`, or with the theme's again. */
export const $setBullet = (list: ListNode, bullet: Bullet | undefined) =>
  $setState(list, bulletState, bullet);

/** The bullet a list chose, which only a bulleted list has. */
export const $bullet = (list: ListNode) =>
  list.getListType() === "bullet" ? $getState(list, bulletState) : undefined;

/** Draw a list's own numbers or bullets over the ones the theme gives its
 *  depth, which are marked important. A picture is drawn by the theme, at the
 *  height of the text: CSS's `list-style-image` can't be sized. */
function $drawMarkers(
  element: HTMLElement,
  list: ListNode,
  resolveSrc: ImagesConfig["resolveSrc"]
) {
  const bullet = $bullet(list);
  const { style } = element;
  // The spaces stand in for the gap a disc has.
  const type =
    typeof bullet === "string"
      ? `"${bullet.replace(/["\\]/, "\\$&")}\u00a0\u00a0"`
      : $numberFormat(list);
  if (type) style.setProperty("list-style-type", type, "important");
  else style.removeProperty("list-style-type");

  const picture = typeof bullet === "object" ? resolveSrc(bullet.src, "display") : null;
  element.toggleAttribute("data-picture-bullet", picture !== null);
  if (picture === null) style.removeProperty("--picture-bullet");
  else {
    const address = picture.replace(/["\\\p{Cc}]/gu, encodeURIComponent);
    style.setProperty("--picture-bullet", `url("${address}")`);
  }
}

/** Lists as a word processor has them: no deeper than {@link MAX_DEPTH}, made
 *  and ended from the keyboard, and each level counting its own way or with a
 *  bullet of its own, drawn and copied out. */
export const DocumentListExtension = defineExtension({
  name: "@initiative/lists",
  dependencies: [ImagesExtension, SuggestionsExtension],
  html: {
    export: new Map([
      [
        ListNode,
        (editor, node) => {
          const output = (node as ListNode).exportDOM(editor);
          if (isHTMLElement(output.element)) {
            const { resolveSrc } = getExtensionDependencyFromEditor(editor, ImagesExtension).config;
            $drawMarkers(output.element, node as ListNode, resolveSrc);
          }
          return output;
        },
      ],
    ]),
  },
  register: (editor, _config, state) => {
    const { mode } = state.getDependency(SuggestionsExtension).output;
    const { resolveSrc } = state.getDependency(ImagesExtension).config;
    return mergeRegister(
      editor.registerCommand(
        INDENT_CONTENT_COMMAND,
        () => $shouldPreventIndent(MAX_DEPTH),
        COMMAND_PRIORITY_CRITICAL
      ),
      editor.registerMutationListener(
        ListNode,
        (mutations) =>
          editor.getEditorState().read(() => {
            for (const [key, mutation] of mutations) {
              const list = $getNodeByKey(key);
              const dom = editor.getElementByKey(key);
              if (mutation !== "destroyed" && $isListNode(list) && dom) {
                $drawMarkers(dom, list, resolveSrc);
              }
            }
          }),
        { skipInitialization: false }
      ),
      // A list is structure, which is edited, never suggested.
      effect(() =>
        mode.value !== "editing"
          ? undefined
          : editor.registerCommand(
              KEY_DOWN_COMMAND,
              (event) => {
                const type = (Object.keys(LIST_SHORTCUT_KEYS) as ListType[]).find(
                  (list) => event.code === `Digit${LIST_SHORTCUT_KEYS[list]}`
                );
                const modifier = IS_APPLE ? event.metaKey : event.ctrlKey;
                if (!type || !modifier || !event.shiftKey || event.altKey) return false;
                event.preventDefault();
                // In that list already, the keys end it, as its button does.
                if ($selectedList()?.getListType() === type) $removeList();
                else $insertList(type);
                return true;
              },
              COMMAND_PRIORITY_NORMAL
            )
      )
    );
  },
});
