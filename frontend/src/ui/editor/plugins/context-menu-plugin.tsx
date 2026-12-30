import { $isLinkNode, TOGGLE_LINK_COMMAND } from "@lexical/link";
import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import {
  NodeContextMenuOption,
  NodeContextMenuPlugin,
  NodeContextMenuSeparator,
} from "@lexical/react/LexicalNodeContextMenuPlugin";
import { useExtensionDependency } from "@lexical/react/useExtensionComponent";
import { IS_ANDROID } from "@lexical/utils";
import {
  $createTextNode,
  $getNearestNodeFromDOMNode,
  $getNodeByKey,
  $getSelection,
  $isDecoratorNode,
  $isNodeSelection,
  $isRangeSelection,
  $isTextNode,
  COPY_COMMAND,
  CUT_COMMAND,
  type LexicalNode,
  type NodeKey,
  PASTE_COMMAND,
} from "lexical";
import {
  Check,
  Clipboard,
  ClipboardType,
  Copy,
  Layers,
  Link2Off,
  MessageSquarePlus,
  ScanText,
  Scissors,
  SpellCheck,
  Trash2,
} from "lucide-react";
import type { JSX } from "react";
import { useCallback, useEffect, useMemo, useRef } from "react";
import { useTranslation } from "react-i18next";

import { LayersExtension } from "@/ui/editor/extensions/layers-extension";
import { $isObjectNode, $press, $selectedObjects, $selectObjects } from "@/ui/editor/layers";
import { WRAP_MODES } from "@/ui/editor/nodes/format-state";
import {
  $arrangeActions,
  $tableActions,
  $wrapActions,
  ARRANGE_ACTIONS,
  type EditorAction,
  TABLE_ACTION_GROUPS,
} from "@/ui/editor/plugins/toolbar/toolbar-actions";
import { $suggestText } from "@/ui/editor/suggestions/suggestion";
import {
  COMMENT_ON_SELECTION_COMMAND,
  SuggestionsExtension,
} from "@/ui/editor/suggestions/suggestions-extension";
import {
  checkWord,
  getSuggestions,
  initSpellCheck,
  isSpellCheckReady,
} from "@/ui/editor/utils/spell-check";

interface WordAtCursor {
  word: string;
  startOffset: number;
  endOffset: number;
}

function getWordAtCursor(): WordAtCursor | null {
  const selection = $getSelection();
  if (!$isRangeSelection(selection)) return null;

  const anchor = selection.anchor;
  const node = anchor.getNode();

  if (!$isTextNode(node)) return null;

  const textContent = node.getTextContent();
  const offset = anchor.offset;

  // Find word boundaries
  let start = offset;
  let end = offset;

  // Move start backwards to find word start
  while (start > 0 && /\w/.test(textContent[start - 1])) {
    start--;
  }

  // Move end forward to find word end
  while (end < textContent.length && /\w/.test(textContent[end])) {
    end++;
  }

  if (start === end) return null;

  const word = textContent.slice(start, end);
  // Skip if the word contains numbers or is too short
  if (/\d/.test(word) || word.length < 2) return null;

  return { word, startOffset: start, endOffset: end };
}

// Maximum number of spell suggestions to show
const MAX_SUGGESTIONS = 5;

export function ContextMenuPlugin(): JSX.Element {
  const [editor] = useLexicalComposerContext();
  const { t } = useTranslation("editor");
  const { panel } = useExtensionDependency(LayersExtension).output;
  const marks = useExtensionDependency(SuggestionsExtension).output;
  // Suggesting carries words alone: the menu keeps Comment, the clipboard and
  // spelling, which it suggests, and leaves out what changes anything else.
  const suggesting = useCallback(() => marks.mode.peek() === "suggesting", [marks]);

  // Use refs to store spell data so it's available synchronously in $showOn
  const spellDataRef = useRef<{
    suggestions: string[];
    wordInfo: WordAtCursor | null;
  }>({ suggestions: [], wordInfo: null });

  // A right-click on an inline decorator (a chip or mention) leaves the
  // selection where it was, so remember which one the menu was opened on.
  const decoratorKeyRef = useRef<NodeKey | null>(null);

  // The commands of the table the menu opens in, by id, read as it opens. A
  // header switch, which this menu cannot show ticked, stays in the table's
  // own menus.
  const tableActionsRef = useRef(new Map<string, EditorAction>());

  // How text wraps around the picture or shape the menu opens on, read as
  // it opens.
  const wrapActionsRef = useRef(new Map<string, EditorAction>());

  // What puts it over or under the others, and in a group with them.
  const arrangeActionsRef = useRef(new Map<string, EditorAction>());

  // Initialize spell checker on mount
  useEffect(() => {
    initSpellCheck().catch(() => {
      // Spell check failed to load, continue without it
    });
  }, []);

  // Update spell data when context menu is about to show
  // This is called synchronously by NodeContextMenuPlugin's onContextMenu
  const updateSpellData = useCallback(() => {
    if (!isSpellCheckReady()) {
      spellDataRef.current = { suggestions: [], wordInfo: null };
      return;
    }

    const wordInfo = getWordAtCursor();
    if (wordInfo && !checkWord(wordInfo.word)) {
      const suggestions = getSuggestions(wordInfo.word, MAX_SUGGESTIONS);
      spellDataRef.current = { suggestions, wordInfo };
    } else {
      spellDataRef.current = { suggestions: [], wordInfo: null };
    }
  }, []);

  // Listen for context menu events to update spell data before menu renders
  useEffect(() => {
    const rootElement = editor.getRootElement();
    if (!rootElement) return;

    const handler = (event: MouseEvent) => {
      // Android's own menu opens on text: its Paste works, and this menu's
      // can't, as an Android web view lets no page read the clipboard. What
      // isn't text, such as a picture, is marked as not editable.
      if (
        IS_ANDROID &&
        event.target instanceof Element &&
        event.target.closest("[contenteditable]")?.getAttribute("contenteditable") !== "false"
      ) {
        event.stopPropagation();
        return;
      }
      // Pressed on a picture or a shape that is not selected, the menu is that
      // one's, or its group's.
      editor.update(
        () => {
          const node = event.target instanceof Node && $getNearestNodeFromDOMNode(event.target);
          if (
            !suggesting() &&
            $isObjectNode(node || null) &&
            !$selectedObjects().some((each) => node && each.is(node))
          ) {
            $press(editor, event);
          }
        },
        { discrete: true }
      );
      editor.read(() => {
        updateSpellData();
        const node = event.target instanceof Node ? $getNearestNodeFromDOMNode(event.target) : null;
        decoratorKeyRef.current = $isDecoratorNode(node) ? node.getKey() : null;
        tableActionsRef.current = new Map(
          (suggesting() ? [] : ($tableActions(editor, t) ?? []))
            .flat()
            .filter((action) => action.active === undefined)
            .map((action) => [action.id, action])
        );
        wrapActionsRef.current = new Map(
          (decoratorKeyRef.current && !suggesting()
            ? ($wrapActions(editor, t, decoratorKeyRef.current) ?? [])
            : []
          ).map((action) => [action.id, action])
        );
        arrangeActionsRef.current = new Map(
          (decoratorKeyRef.current && !suggesting() ? ($arrangeActions(editor, t) ?? []) : [])
            .filter(({ disabled }) => !disabled)
            .map((action) => [action.id, action])
        );
      });
    };

    // Use capture phase to run before NodeContextMenuPlugin's handler
    rootElement.addEventListener("contextmenu", handler, true);
    return () => {
      rootElement.removeEventListener("contextmenu", handler, true);
    };
  }, [editor, updateSpellData, t, suggesting]);

  // Store spell option refs for title mutation
  const spellOptionsRef = useRef<NodeContextMenuOption[]>([]);

  // Create menu items - includes spell placeholders that show/hide via $showOn
  const items = useMemo(() => {
    const $editedObject = (node: LexicalNode) => !suggesting() && $isObjectNode(node);
    // Create spell suggestion items for each slot
    const spellItems: (NodeContextMenuOption | NodeContextMenuSeparator)[] = [];
    spellOptionsRef.current = [];

    for (let i = 0; i < MAX_SUGGESTIONS; i++) {
      const option = new NodeContextMenuOption(`spell-suggestion-${i}`, {
        $onSelect: () => {
          const { suggestions, wordInfo } = spellDataRef.current;
          const suggestion = suggestions[i];
          if (!suggestion || !wordInfo) return;

          editor.update(() => {
            const selection = $getSelection();
            if (!$isRangeSelection(selection)) return;

            const node = selection.anchor.getNode();
            if (!$isTextNode(node)) return;

            const by = marks.by.peek();
            if (suggesting()) {
              if (by === null) return;
              node.select(wordInfo.startOffset, wordInfo.endOffset);
              $suggestText(suggestion, by);
              return;
            }

            const textContent = node.getTextContent();
            const before = textContent.slice(0, wordInfo.startOffset);
            const after = textContent.slice(wordInfo.endOffset);
            const newText = before + suggestion + after;

            // Replace the text content
            const textNode = $createTextNode(newText);
            node.replace(textNode);

            // Position cursor after the replacement
            textNode.select(
              wordInfo.startOffset + suggestion.length,
              wordInfo.startOffset + suggestion.length
            );
          });
        },
        $showOn: () => {
          // Show this item only if we have a suggestion at this index
          const { suggestions } = spellDataRef.current;
          if (suggestions.length > i) {
            // Update the title dynamically when showing
            option.title = suggestions[i];
            return true;
          }
          return false;
        },
        disabled: false,
        icon: <SpellCheck className="h-4 w-4" />,
      });
      spellOptionsRef.current.push(option);
      spellItems.push(option);
    }

    // Add separator after spell suggestions (only shows if there are suggestions)
    spellItems.push(
      new NodeContextMenuSeparator({
        $showOn: () => spellDataRef.current.suggestions.length > 0,
      })
    );

    const baseItems = [
      new NodeContextMenuOption(t("contextMenu.removeLink"), {
        $onSelect: () => {
          editor.dispatchCommand(TOGGLE_LINK_COMMAND, null);
        },
        $showOn: (node: LexicalNode) => !suggesting() && $isLinkNode(node.getParent()),
        disabled: false,
        icon: <Link2Off className="h-4 w-4" />,
      }),
      new NodeContextMenuSeparator({
        $showOn: (node: LexicalNode) => !suggesting() && $isLinkNode(node.getParent()),
      }),
      new NodeContextMenuOption(t("wordComments.insert"), {
        $onSelect: () => {
          editor.dispatchCommand(COMMENT_ON_SELECTION_COMMAND, undefined);
        },
        $showOn: () => {
          const selection = $getSelection();
          return (
            marks.canSuggest.peek() &&
            marks.mode.peek() !== "viewing" &&
            $isRangeSelection(selection) &&
            !selection.isCollapsed()
          );
        },
        disabled: false,
        icon: <MessageSquarePlus className="h-4 w-4" />,
      }),
      new NodeContextMenuOption(t("contextMenu.cut"), {
        $onSelect: () => {
          editor.dispatchCommand(CUT_COMMAND, null);
        },
        disabled: false,
        icon: <Scissors className="h-4 w-4" />,
      }),
      new NodeContextMenuOption(t("contextMenu.copy"), {
        $onSelect: () => {
          editor.dispatchCommand(COPY_COMMAND, null);
        },
        disabled: false,
        icon: <Copy className="h-4 w-4" />,
      }),
      new NodeContextMenuOption(t("contextMenu.paste"), {
        $onSelect: () => {
          navigator.clipboard.read().then(async () => {
            const data = new DataTransfer();

            const readClipboardItems = await navigator.clipboard.read();
            const item = readClipboardItems[0];

            const permission = await navigator.permissions.query({
              // @ts-expect-error These types are incorrect.
              name: "clipboard-read",
            });
            if (permission.state === "denied") {
              alert(t("contextMenu.pasteNotAllowed"));
              return;
            }

            for (const type of item.types) {
              const dataString = await (await item.getType(type)).text();
              data.setData(type, dataString);
            }

            const event = new ClipboardEvent("paste", {
              clipboardData: data,
            });

            editor.dispatchCommand(PASTE_COMMAND, event);
          });
        },
        disabled: false,
        icon: <Clipboard className="h-4 w-4" />,
      }),
      new NodeContextMenuOption(t("contextMenu.pasteAsPlainText"), {
        $onSelect: () => {
          navigator.clipboard.read().then(async () => {
            const permission = await navigator.permissions.query({
              // @ts-expect-error These types are incorrect.
              name: "clipboard-read",
            });

            if (permission.state === "denied") {
              alert(t("contextMenu.pasteNotAllowed"));
              return;
            }

            const data = new DataTransfer();
            const clipboardText = await navigator.clipboard.readText();
            data.setData("text/plain", clipboardText);

            const event = new ClipboardEvent("paste", {
              clipboardData: data,
            });
            editor.dispatchCommand(PASTE_COMMAND, event);
          });
        },
        disabled: false,
        icon: <ClipboardType className="h-4 w-4" />,
      }),
      new NodeContextMenuSeparator({ $showOn: $editedObject }),
      new NodeContextMenuOption(t("contextMenu.editAltText"), {
        $onSelect: () => {
          // One's own words: not its group's, nor all that is selected.
          if (decoratorKeyRef.current) $selectObjects([decoratorKeyRef.current]);
          // After the click: the menu hands focus back as it closes, which the
          // alt text field would lose.
          setTimeout(() => {
            panel.value = "altText";
          });
        },
        $showOn: $editedObject,
        disabled: false,
        icon: <ScanText className="h-4 w-4" />,
      }),
      new NodeContextMenuSeparator({ $showOn: () => !suggesting() }),
      new NodeContextMenuOption(t("contextMenu.deleteNode"), {
        $showOn: () => !suggesting(),
        $onSelect: () => {
          const decorator = decoratorKeyRef.current && $getNodeByKey(decoratorKeyRef.current);
          if (decorator) {
            decorator.remove();
            return;
          }
          const selection = $getSelection();
          if ($isRangeSelection(selection)) {
            const currentNode = selection.anchor.getNode();
            const ancestorNodeWithRootAsParent = currentNode.getParents().at(-2);

            ancestorNodeWithRootAsParent?.remove();
          } else if ($isNodeSelection(selection)) {
            const selectedNodes = selection.getNodes();
            selectedNodes.forEach((node) => {
              if ($isDecoratorNode(node)) {
                node.remove();
              }
            });
          }
        },
        disabled: false,
        icon: <Trash2 className="h-4 w-4" />,
      }),
    ];

    // Each table command keeps a place, shown with its words when the table
    // offers it.
    const tableItems = TABLE_ACTION_GROUPS.flatMap((ids) => [
      new NodeContextMenuSeparator({
        $showOn: () => ids.some((id) => tableActionsRef.current.has(id)),
      }),
      ...ids.map((id) => {
        const option: NodeContextMenuOption = new NodeContextMenuOption(id, {
          $onSelect: () => tableActionsRef.current.get(id)?.run(),
          $showOn: () => {
            const action = tableActionsRef.current.get(id);
            if (!action) return false;
            option.title = action.label;
            option.icon = action.icon as JSX.Element;
            return true;
          },
          disabled: false,
        });
        return option;
      }),
    ]);

    // The layouts, the one in force ticked; where it can only be in line,
    // greyed out below the reason.
    const wrapping = () => [...wrapActionsRef.current.values()];
    const wrapItems = [
      new NodeContextMenuSeparator({ $showOn: () => wrapping().length > 0 }),
      new NodeContextMenuOption(t("wrap.nested"), {
        $onSelect: () => {},
        $showOn: () => wrapping().some((action) => action.disabled),
        disabled: true,
      }),
      ...WRAP_MODES.map((mode) => {
        const option: NodeContextMenuOption = new NodeContextMenuOption(mode, {
          $onSelect: () => wrapActionsRef.current.get(mode)?.run(),
          $showOn: () => {
            const action = wrapActionsRef.current.get(mode);
            if (!action) return false;
            option.title = action.label;
            option.icon = action.active ? (
              <Check className="h-4 w-4" />
            ) : (
              (action.icon as JSX.Element)
            );
            option.disabled = Boolean(action.disabled);
            return true;
          },
          disabled: false,
        });
        return option;
      }),
    ];

    const arrangeItems = [
      new NodeContextMenuSeparator({ $showOn: () => arrangeActionsRef.current.size > 0 }),
      ...ARRANGE_ACTIONS.map((id) => {
        const option: NodeContextMenuOption = new NodeContextMenuOption(`arrange.${id}`, {
          $onSelect: () => arrangeActionsRef.current.get(id)?.run(),
          $showOn: () => {
            const action = arrangeActionsRef.current.get(id);
            if (!action) return false;
            option.title = action.label;
            option.icon = action.icon as JSX.Element;
            return true;
          },
          disabled: false,
        });
        return option;
      }),
      new NodeContextMenuOption(t("arrange.layers"), {
        $onSelect: () => {
          panel.value = "layers";
        },
        $showOn: $editedObject,
        disabled: false,
        icon: <Layers className="h-4 w-4" />,
      }),
    ];

    return [...spellItems, ...baseItems, ...tableItems, ...wrapItems, ...arrangeItems];
  }, [editor, t, panel, marks, suggesting]);

  return (
    <NodeContextMenuPlugin
      className="EditorContextMenu overflow-hidden rounded-md border bg-popover text-popover-foreground shadow-md outline-none"
      itemClassName="relative w-full flex cursor-default items-center gap-2 rounded-sm px-2 py-1.5 text-sm outline-none select-none hover:bg-accent hover:text-accent-foreground focus:bg-accent focus:text-accent-foreground data-[disabled=true]:pointer-events-none data-[disabled=true]:opacity-50"
      separatorClassName="bg-border -mx-1 h-px"
      items={items}
    />
  );
}
