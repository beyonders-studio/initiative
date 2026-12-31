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
  $isElementNode,
  $isRangeSelection,
  COMMAND_PRIORITY_CRITICAL,
  COMMAND_PRIORITY_NORMAL,
  defineExtension,
  INDENT_CONTENT_COMMAND,
  isHTMLElement,
  KEY_DOWN_COMMAND,
} from "lexical";

import { type ImagesConfig, ImagesExtension } from "@/ui/editor/extensions/images-extension";
import { $bullet, $numberFormat } from "@/ui/editor/nodes/list-markers";
import {
  $editFormatting,
  SuggestionsExtension,
} from "@/ui/editor/suggestions/suggestions-extension";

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

/** The list the selection starts in. */
export const $selectedList = (): ListNode | null => {
  const selection = $getSelection();
  return $isRangeSelection(selection)
    ? $findMatchingParent(selection.anchor.getNode(), $isListNode)
    : null;
};

/** The bulleted list the selection starts in, made of what is selected where
 *  that is in none. */
export const $selectedBulletList = (): ListNode | null => {
  if ($selectedList()?.getListType() !== "bullet") $insertList("bullet");
  return $selectedList();
};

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
      effect(() =>
        mode.value === "viewing"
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
                $editFormatting(() => {
                  if ($selectedList()?.getListType() === type) $removeList();
                  else $insertList(type);
                });
                return true;
              },
              COMMAND_PRIORITY_NORMAL
            )
      )
    );
  },
});
