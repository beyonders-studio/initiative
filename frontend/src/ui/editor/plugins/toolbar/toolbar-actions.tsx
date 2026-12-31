import { $createCodeNode, $isCodeNode } from "@lexical/code";
import { CODE_LANGUAGE_FRIENDLY_NAME_MAP } from "@lexical/code-prism";
import { $isLinkNode, TOGGLE_LINK_COMMAND } from "@lexical/link";
import {
  $isListNode,
  INSERT_CHECK_LIST_COMMAND,
  INSERT_ORDERED_LIST_COMMAND,
  INSERT_UNORDERED_LIST_COMMAND,
} from "@lexical/list";
import { INSERT_EMBED_COMMAND } from "@lexical/react/LexicalAutoEmbedPlugin";
import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { $isDecoratorBlockNode } from "@lexical/react/LexicalDecoratorBlockNode";
import { useExtensionDependency } from "@lexical/react/useExtensionComponent";
import { useExtensionSignalValue } from "@lexical/react/useExtensionSignalValue";
import {
  $createHeadingNode,
  $createQuoteNode,
  $isHeadingNode,
  $isQuoteNode,
} from "@lexical/rich-text";
import { $patchStyleText, $setBlocksType } from "@lexical/selection";
import {
  $computeTableMapSkipCellCheck,
  $deleteTableColumnAtSelection,
  $deleteTableRowAtSelection,
  $insertTableColumnAtSelection,
  $insertTableRowAtSelection,
  $isSimpleTable,
  $isTableSelection,
  $mergeCells,
  $moveTableColumn,
  $moveTableRow,
  $setTableColumnIsHeader,
  $setTableRowIsHeader,
  $unmergeCell,
  TableCellHeaderStates,
} from "@lexical/table";
import {
  $findMatchingParent,
  $getNearestBlockElementAncestorOrThrow,
  IS_APPLE,
  mergeRegister,
} from "@lexical/utils";
import type { TFunction } from "i18next";
import {
  $createParagraphNode,
  $getNodeByKey,
  $getSelection,
  $isRangeSelection,
  $isRootOrShadowRoot,
  $isTextNode,
  CAN_REDO_COMMAND,
  CAN_UNDO_COMMAND,
  COMMAND_PRIORITY_CRITICAL,
  type ElementNode,
  FORMAT_ELEMENT_COMMAND,
  FORMAT_TEXT_COMMAND,
  INDENT_CONTENT_COMMAND,
  type LexicalEditor,
  type NodeKey,
  OUTDENT_CONTENT_COMMAND,
  REDO_COMMAND,
  type TextFormatType,
  UNDO_COMMAND,
} from "lexical";
import {
  AlignCenterHorizontal,
  AlignCenterIcon,
  AlignCenterVertical,
  AlignEndHorizontal,
  AlignEndVertical,
  AlignHorizontalDistributeCenterIcon,
  AlignJustifyIcon,
  AlignLeftIcon,
  AlignRightIcon,
  AlignStartHorizontal,
  AlignStartVertical,
  AlignVerticalDistributeCenterIcon,
  ArrowDownAZIcon,
  ArrowDownIcon,
  ArrowDownToLine,
  ArrowDownZAIcon,
  ArrowLeftIcon,
  ArrowLeftToLine,
  ArrowRightIcon,
  ArrowRightToLine,
  ArrowUpIcon,
  ArrowUpToLine,
  BoldIcon,
  BringToFrontIcon,
  ChevronsDownIcon,
  ChevronsUpIcon,
  GroupIcon,
  ImageIcon,
  IndentDecreaseIcon,
  IndentIncreaseIcon,
  ItalicIcon,
  type LucideIcon,
  MergeIcon,
  PanelLeftIcon,
  PanelTopIcon,
  SendToBackIcon,
  SplitIcon,
  StrikethroughIcon,
  SubscriptIcon,
  SuperscriptIcon,
  TableIcon,
  Trash2Icon,
  UnderlineIcon,
  UngroupIcon,
} from "lucide-react";
import { type ReactNode, useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { DropdownMenuItem } from "@/ui/dropdown-menu";
import { useToolbarContext } from "@/ui/editor/context/toolbar-context";
import type { ShowModal } from "@/ui/editor/editor-hooks/use-modal";
import { useUpdateToolbarHandler } from "@/ui/editor/editor-hooks/use-update-toolbar";
import { WrapIcon } from "@/ui/editor/editor-ui/format-controls";
import { ImagesExtension } from "@/ui/editor/extensions/images-extension";
import { LayersExtension } from "@/ui/editor/extensions/layers-extension";
import { $removeColumns } from "@/ui/editor/extensions/layout-extension";
import { $selectedList, LIST_SHORTCUT_KEYS } from "@/ui/editor/extensions/list-extension";
import {
  $selectedTextBlocks,
  $setSpacing,
} from "@/ui/editor/extensions/paragraph-spacing-extension";
import {
  $distributeColumns,
  $distributeRows,
  $selectedTable,
  $sortTable,
} from "@/ui/editor/extensions/table-commands-extension";
import {
  $arrange,
  $canAlign,
  $canArrange,
  $canGroup,
  $distribute,
  $group,
  $isObjectNode,
  $lineUp,
  $placeOf,
  $selectedObjects,
  $ungroup,
  $wrapAs,
  type ObjectNode,
} from "@/ui/editor/layers";
import { $canWrap, $getFormat, WRAP_MODES } from "@/ui/editor/nodes/format-state";
import { $isLayoutContainerNode } from "@/ui/editor/nodes/layout-container-node";
import { $setNumberFormat, NUMBER_FORMATS } from "@/ui/editor/nodes/list-markers";
import {
  $createSubtitleNode,
  $createTitleNode,
  $isTitleOrSubtitleNode,
} from "@/ui/editor/nodes/title-node";
import { EmbedConfigs } from "@/ui/editor/plugins/embeds/auto-embed-plugin";
import {
  COLUMN_LAYOUTS,
  INSERT_LAYOUT_COMMAND,
  UPDATE_LAYOUT_COMMAND,
} from "@/ui/editor/plugins/layout-plugin";
import { MERMAID_LANGUAGE } from "@/ui/editor/plugins/mermaid-preview-plugin";
import { InsertTableDialog, TableSizeGrid } from "@/ui/editor/plugins/table-plugin";
import { useBlockTypeToBlockName } from "@/ui/editor/plugins/toolbar/block-format/block-format-data";
import { $editFormatting } from "@/ui/editor/suggestions/suggestions-extension";
import { getSelectedNode } from "@/ui/editor/utils/get-selected-node";
import { isPresetColor } from "@/ui/lib/colors";
import { sanitizeUrl } from "@/ui/lib/safeUrl";
import { isThemeColor, themeVariable } from "@/ui/lib/theme-colors";
import type { RibbonChoice } from "@/ui/ribbon";

/**
 * One thing the toolbar can do, as data rather than as a rendered control, so
 * a group of buttons and a menu's entries are drawn from the same list.
 */
export interface EditorAction extends RibbonChoice {
  /** Its name with its keyboard shortcut, for the button's tooltip. */
  title?: string;
  /** Its keyboard shortcut alone, for a menu entry's end. */
  shortcut?: string;
  /** What a menu shows beside it, in place of running it. */
  submenu?: ReactNode;
  /** Its choices, where a submenu lists them in place of running it. */
  choices?: EditorAction[];
}

/** A picker in the row drawn flat, like the buttons beside it. */
export const TOOLBAR_SELECT =
  "h-8 w-auto gap-1 border-transparent px-2 shadow-none hover:bg-accent";

/** A shortcut on the modifier this platform uses: ⌘B on a Mac, Ctrl+B elsewhere. */
export const shortcutOf = (key: string) => `${IS_APPLE ? "⌘" : "Ctrl+"}${key}`;

/** A name with its shortcut, as a tooltip spells it. */
export const withShortcut = (label: string, key: string) => `${label} (${shortcutOf(key)})`;

/** A shortcut on the modifier with Shift: ⇧⌘7 on a Mac, Ctrl+Shift+7 elsewhere. */
const shiftShortcutOf = (key: string) => (IS_APPLE ? `⇧⌘${key}` : `Ctrl+Shift+${key}`);

export const UNDO_SHORTCUT = shortcutOf("Z");
export const REDO_SHORTCUT = IS_APPLE ? shiftShortcutOf("Z") : "Ctrl+Y";

/** Something the host adds to the toolbar, done in the editor the selection
 *  is in. */
export interface HostAction extends Omit<EditorAction, "run" | "active" | "choices"> {
  run: (editor: LexicalEditor, showModal: ShowModal) => void;
  choices?: HostAction[];
  /** It works on the words selected, so there have to be some. */
  onSelection?: boolean;
}

/** What the host adds, as the toolbar's own actions. */
export const useHostActions = (actions: readonly HostAction[]): EditorAction[] => {
  const { activeEditor, showModal } = useToolbarContext();
  const action = ({ run, choices, onSelection: _, ...rest }: HostAction): EditorAction => ({
    ...rest,
    run: () => run(activeEditor, showModal),
    choices: choices?.map(action),
  });
  return actions.map(action);
};

/** The text styles a block can be set to, in the order the picker offers them:
 *  Google Docs' paragraph styles, then the quote and the code block. */
export const BLOCK_FORMAT_ORDER = [
  "paragraph",
  "title",
  "subtitle",
  "h1",
  "h2",
  "h3",
  "h4",
  "h5",
  "h6",
  "quote",
  "code",
] as const;

/** The lists, which have buttons of their own beside the paragraph's alignment. */
export const LIST_TYPES = ["bullet", "number", "check"] as const;

export type BlockFormatType = (typeof BLOCK_FORMAT_ORDER)[number] | (typeof LIST_TYPES)[number];

export const useBlockFormatActions = (types: readonly BlockFormatType[]): EditorAction[] => {
  const names = useBlockTypeToBlockName();
  const { activeEditor, blockType, setBlockType } = useToolbarContext();

  const toParagraph = useCallback(() => {
    activeEditor.update(() => {
      const selection = $getSelection();
      if ($isRangeSelection(selection)) {
        $editFormatting(() => $setBlocksType($getSelection(), () => $createParagraphNode()));
      }
    });
  }, [activeEditor]);

  const apply = (type: BlockFormatType) => {
    if (type === blockType) {
      // Pressing the list a block already is turns it off, as a word
      // processor's list buttons do. The text style picker never asks for the
      // style a block has: there, picking it keeps it, and Normal text undoes it.
      if (type !== "paragraph") toParagraph();
      return;
    }
    setBlockType(type);
    const toBlock = (create: () => ElementNode) =>
      activeEditor.update(() => $editFormatting(() => $setBlocksType($getSelection(), create)));
    switch (type) {
      case "paragraph":
        toParagraph();
        return;
      case "title":
        toBlock($createTitleNode);
        return;
      case "subtitle":
        toBlock($createSubtitleNode);
        return;
      case "h1":
      case "h2":
      case "h3":
      case "h4":
      case "h5":
      case "h6":
        toBlock(() => $createHeadingNode(type));
        return;
      case "number":
        activeEditor.dispatchCommand(INSERT_ORDERED_LIST_COMMAND, undefined);
        return;
      case "bullet":
        activeEditor.dispatchCommand(INSERT_UNORDERED_LIST_COMMAND, undefined);
        return;
      case "check":
        activeEditor.dispatchCommand(INSERT_CHECK_LIST_COMMAND, undefined);
        return;
      case "quote":
        toBlock(() => $createQuoteNode());
        return;
      case "code":
        activeEditor.update(() => {
          let selection = $getSelection();
          if (selection === null) return;
          if (selection.isCollapsed()) {
            $setBlocksType(selection, () => $createCodeNode());
            return;
          }
          const textContent = selection.getTextContent();
          selection.insertNodes([$createCodeNode()]);
          selection = $getSelection();
          if ($isRangeSelection(selection)) selection.insertRawText(textContent);
        });
        return;
    }
  };

  return types.map((type) => {
    const key = (LIST_SHORTCUT_KEYS as Partial<Record<string, string>>)[type];
    return {
      id: type,
      label: names[type].label,
      title: key ? `${names[type].label} (${shiftShortcutOf(key)})` : undefined,
      shortcut: key ? shiftShortcutOf(key) : undefined,
      icon: names[type].icon,
      active: blockType === type,
      run: () => apply(type),
    };
  });
};

/** How the numbered list the caret is in can count, with the way it counts
 *  now, which is the theme's for its depth until one is chosen. */
export const useNumberFormatActions = (): EditorAction[] => {
  const { activeEditor, blockType } = useToolbarContext();
  const { t } = useTranslation("editor");
  const [current, setCurrent] = useState<string | null>(null);
  useUpdateToolbarHandler(() => {
    const list = $selectedList();
    const dom = list?.getListType() === "number" && activeEditor.getElementByKey(list.getKey());
    setCurrent(dom ? getComputedStyle(dom).listStyleType : null);
  });

  if (blockType !== "number") return [];
  return NUMBER_FORMATS.map((format) => ({
    id: format,
    label: t(`numberFormats.${format}`),
    icon: null,
    active: current === format,
    run: () =>
      activeEditor.update(() => {
        const list = $selectedList();
        if (list) $editFormatting(() => $setNumberFormat(list, format));
      }),
  }));
};

const TEXT_FORMATS = [
  { id: "bold", labelKey: "bold", Icon: BoldIcon, key: "B" },
  { id: "italic", labelKey: "italic", Icon: ItalicIcon, key: "I" },
  { id: "underline", labelKey: "underline", Icon: UnderlineIcon, key: "U" },
  { id: "strikethrough", labelKey: "strikethrough", Icon: StrikethroughIcon, key: null },
] as const;

const TEXT_FORMAT_IDS = TEXT_FORMATS.map((format) => format.id);
const SUB_SUPER_IDS: TextFormatType[] = ["subscript", "superscript"];

/** Which of `ids` the selection carries, kept up as it moves. */
const useSelectionFormats = (ids: readonly TextFormatType[]): TextFormatType[] => {
  const [active, setActive] = useState<TextFormatType[]>([]);
  useUpdateToolbarHandler((selection) => {
    if (!($isRangeSelection(selection) || $isTableSelection(selection))) return;
    const formats = ids.filter((format) => selection.hasFormat(format));
    setActive((prev) =>
      prev.length === formats.length && formats.every((f) => prev.includes(f)) ? prev : formats
    );
  });
  return active;
};

/** Bold, italic, underline and strikethrough, with what the selection has. */
export const useTextFormatActions = (): EditorAction[] => {
  const { activeEditor } = useToolbarContext();
  const { t } = useTranslation("editor");
  const activeFormats = useSelectionFormats(TEXT_FORMAT_IDS);

  return TEXT_FORMATS.map(({ id, labelKey, Icon, key }) => ({
    id,
    label: t(labelKey),
    title: key ? withShortcut(t(labelKey), key) : t(labelKey),
    shortcut: key ? shortcutOf(key) : undefined,
    icon: <Icon className="size-4" />,
    active: activeFormats.includes(id),
    run: () => activeEditor.dispatchCommand(FORMAT_TEXT_COMMAND, id as TextFormatType),
  }));
};

export const useSubSuperActions = (): EditorAction[] => {
  const { activeEditor } = useToolbarContext();
  const { t } = useTranslation("editor");
  const activeFormats = useSelectionFormats(SUB_SUPER_IDS);

  return [
    {
      id: "subscript",
      label: t("subscript"),
      icon: <SubscriptIcon className="size-4" />,
      active: activeFormats.includes("subscript"),
      run: () => activeEditor.dispatchCommand(FORMAT_TEXT_COMMAND, "subscript"),
    },
    {
      id: "superscript",
      label: t("superscript"),
      icon: <SuperscriptIcon className="size-4" />,
      active: activeFormats.includes("superscript"),
      run: () => activeEditor.dispatchCommand(FORMAT_TEXT_COMMAND, "superscript"),
    },
  ];
};

/** Strip every style and format from the selection, its paragraphs' spacing
 *  and indents included, back to plain body text. */
const $clearFormatting = () => {
  const selection = $getSelection();
  if (!($isRangeSelection(selection) || $isTableSelection(selection))) return;

  const anchor = selection.anchor;
  const focus = selection.focus;
  const nodes = selection.getNodes();
  const extractedNodes = selection.extract();

  if (anchor.key === focus.key && anchor.offset === focus.offset) return;

  // Every paragraph it touches, an empty one between them included.
  for (const block of $selectedTextBlocks()) {
    $setSpacing(block, {
      lineSpacing: undefined,
      spaceBefore: undefined,
      spaceAfter: undefined,
      indentLeft: undefined,
      indentRight: undefined,
    });
  }

  nodes.forEach((node, index) => {
    // Split the first and last node at the selection so unselected text
    // inside them keeps what it had.
    if ($isTextNode(node)) {
      let textNode = node;
      if (index === 0 && anchor.offset !== 0) {
        textNode = textNode.splitText(anchor.offset)[1] || textNode;
      }
      if (index === nodes.length - 1) {
        textNode = textNode.splitText(focus.offset)[0] || textNode;
      }
      const extractedTextNode = extractedNodes[0];
      if (nodes.length === 1 && $isTextNode(extractedTextNode)) {
        textNode = extractedTextNode;
      }

      if (textNode.__style !== "") textNode.setStyle("");
      if (textNode.__format !== 0) {
        textNode.setFormat(0);
        $getNearestBlockElementAncestorOrThrow(textNode).setFormat("");
      }
    } else if ($isHeadingNode(node) || $isTitleOrSubtitleNode(node) || $isQuoteNode(node)) {
      node.replace($createParagraphNode(), true);
    } else if ($isDecoratorBlockNode(node)) {
      node.setFormat("");
    }
  });
};

export const useClearFormatting = () => {
  const { activeEditor } = useToolbarContext();

  return useCallback(() => {
    activeEditor.update(() => $editFormatting($clearFormatting));
  }, [activeEditor]);
};

const ALIGNMENTS = [
  { id: "left", labelKey: "alignLeft", Icon: AlignLeftIcon },
  { id: "center", labelKey: "alignCenter", Icon: AlignCenterIcon },
  { id: "right", labelKey: "alignRight", Icon: AlignRightIcon },
  { id: "justify", labelKey: "alignJustify", Icon: AlignJustifyIcon },
] as const;

export type AlignmentType = (typeof ALIGNMENTS)[number]["id"];

/** The alignment options, and the icon standing for whichever is in force. */
export const useAlignmentActions = (current: AlignmentType): EditorAction[] => {
  const { activeEditor } = useToolbarContext();
  const { t } = useTranslation("editor");

  return ALIGNMENTS.map(({ id, labelKey, Icon }) => ({
    id,
    label: t(labelKey),
    icon: <Icon className="size-4" />,
    active: current === id,
    run: () => activeEditor.dispatchCommand(FORMAT_ELEMENT_COMMAND, id),
  }));
};

export const useIndentActions = (): EditorAction[] => {
  const { activeEditor } = useToolbarContext();
  const { t } = useTranslation("editor");

  return [
    {
      id: "indent",
      label: t("indent"),
      icon: <IndentIncreaseIcon className="size-4" />,
      run: () => activeEditor.dispatchCommand(INDENT_CONTENT_COMMAND, undefined),
    },
    {
      id: "outdent",
      label: t("outdent"),
      icon: <IndentDecreaseIcon className="size-4" />,
      run: () => activeEditor.dispatchCommand(OUTDENT_CONTENT_COMMAND, undefined),
    },
  ];
};

/** Asks for a table of any size. */
export const useInsertTableDialog = () => {
  const { activeEditor, showModal } = useToolbarContext();
  const { t } = useTranslation("editor");

  return () =>
    showModal(t("insertTable"), (onClose) => (
      <InsertTableDialog activeEditor={activeEditor} onClose={onClose} />
    ));
};

/** The videos and posts that can be put in, each shown in full. */
export const useEmbedActions = (): EditorAction[] => {
  const { activeEditor } = useToolbarContext();
  const { t } = useTranslation("editor");

  return EmbedConfigs.map((embed) => ({
    id: embed.type,
    label: embed.contentNameKey ? (t(embed.contentNameKey as never) as string) : embed.contentName,
    icon: embed.icon,
    run: () => activeEditor.dispatchCommand(INSERT_EMBED_COMMAND, embed.type),
  }));
};

/** Everything a notice's Insert menu offers: the core's, then the host's. */
export const useBlockInsertActions = (hostActions: readonly HostAction[]): EditorAction[] => {
  const { activeEditor, showModal } = useToolbarContext();
  const { t } = useTranslation("editor");
  const insertImage = useExtensionDependency(ImagesExtension).config.insert;
  const insertTable = useInsertTableDialog();
  const embeds = useEmbedActions();
  const ofHost = useHostActions(hostActions);

  const actions: EditorAction[] = [];
  if (insertImage) {
    actions.push({
      id: "image",
      label: t("image"),
      icon: <ImageIcon className="size-4" />,
      run: () => insertImage(activeEditor, showModal),
    });
  }
  actions.push({
    id: "table",
    label: t("table"),
    icon: <TableIcon className="size-4" />,
    run: insertTable,
    // A grid to pick the size on, then any size at all: Word's and Google
    // Docs' Insert › Table.
    submenu: (
      <>
        <TableSizeGrid editor={activeEditor} />
        <DropdownMenuItem onSelect={insertTable}>{t("tableGrid.custom")}</DropdownMenuItem>
      </>
    ),
  });
  return [...actions, ...embeds, ...ofHost];
};

/** What a kept color writes into a text's style: a preset as its variable,
 *  so it follows the reader's theme, and its pale version for a highlight; a
 *  file theme's color as its variable, so it follows the file's theme; a hex
 *  as it is. */
export const colorStyle = (value: string, highlight = false): string =>
  isPresetColor(value)
    ? `var(--preset-${value}${highlight ? "-soft" : ""})`
    : (themeVariable(value) ?? value);

/** The kept color a text's style reads back as: a preset's variable, or its
 *  pale version, as the preset's name; a theme color's variable as the theme
 *  color; anything else as it is. */
export const colorOfStyle = (style: string): string => {
  const prefix = "var(--preset-";
  const inner =
    style.startsWith(prefix) && style.endsWith(")") ? style.slice(prefix.length, -1) : "";
  const name = inner.endsWith("-soft") ? inner.slice(0, -"-soft".length) : inner;
  if (isPresetColor(name)) return name;
  const theme = style.startsWith("var(--theme-") && style.endsWith(")");
  const color = theme ? `theme:${style.slice("var(--theme-".length, -1)}` : "";
  return isThemeColor(color) ? color : style;
};

/** Paint a style property across the selection, or clear it on an empty value. */
export const useApplyStyle = () => {
  const { activeEditor } = useToolbarContext();

  return useCallback(
    (property: "color" | "background-color" | "font-family", value: string) => {
      activeEditor.update(() => {
        const selection = $getSelection();
        if (selection === null) return;
        $editFormatting(() => $patchStyleText(selection, { [property]: value || null }));
      });
    },
    [activeEditor]
  );
};

/** The languages a code block can be written in, and how to set one. */
export const useCodeLanguageActions = (): EditorAction[] => {
  const { activeEditor } = useToolbarContext();

  // Mermaid has no highlighting of its own, so it is not in Lexical's list;
  // it is offered because a block written in it is drawn as its diagram.
  const languages: Array<[string, string]> = [
    ...Object.entries(CODE_LANGUAGE_FRIENDLY_NAME_MAP),
    [MERMAID_LANGUAGE, "Mermaid"],
  ];
  return languages.map(([language, friendlyName]) => ({
    id: language,
    label: friendlyName,
    icon: null,
    run: () => {
      activeEditor.update(() => {
        const selection = $getSelection();
        if (!$isRangeSelection(selection)) return;
        const anchorNode = selection.anchor.getNode();
        const element =
          anchorNode.getKey() === "root"
            ? anchorNode
            : ($findMatchingParent(anchorNode, (node) => {
                const parent = node.getParent();
                return parent !== null && $isRootOrShadowRoot(parent);
              }) ?? anchorNode.getTopLevelElementOrThrow());
        if (!$isListNode(element) && $isCodeNode(element)) element.setLanguage(language);
      });
    },
  }));
};

/** Undo and redo, and whether there is anything to undo or redo. */
export const useHistoryActions = () => {
  const [editor] = useLexicalComposerContext();
  const { activeEditor } = useToolbarContext();
  const [isEditable, setIsEditable] = useState(editor.isEditable());
  const [canUndo, setCanUndo] = useState(false);
  const [canRedo, setCanRedo] = useState(false);

  useEffect(() => {
    return mergeRegister(
      editor.registerEditableListener(setIsEditable),
      activeEditor.registerCommand<boolean>(
        CAN_UNDO_COMMAND,
        (payload) => {
          setCanUndo(payload);
          return false;
        },
        COMMAND_PRIORITY_CRITICAL
      ),
      activeEditor.registerCommand<boolean>(
        CAN_REDO_COMMAND,
        (payload) => {
          setCanRedo(payload);
          return false;
        },
        COMMAND_PRIORITY_CRITICAL
      )
    );
  }, [activeEditor, editor]);

  return {
    undo: () => activeEditor.dispatchCommand(UNDO_COMMAND, undefined),
    redo: () => activeEditor.dispatchCommand(REDO_COMMAND, undefined),
    canUndo: canUndo && isEditable,
    canRedo: canRedo && isEditable,
  };
};

/**
 * Turn the selection into a link, or unlink it.
 *
 * Reads whether it is already a link at the moment it runs, so the same
 * callback serves the row's toggle, the menu entry and the keyboard shortcut.
 */
export const useToggleLink = (setIsLinkEditMode: (value: boolean) => void) => {
  const { activeEditor } = useToolbarContext();

  return useCallback(() => {
    let isLink = false;
    activeEditor.getEditorState().read(() => {
      const selection = $getSelection();
      if (!$isRangeSelection(selection)) return;
      const node = getSelectedNode(selection);
      isLink = $isLinkNode(node) || $isLinkNode(node.getParent());
    });

    setIsLinkEditMode(!isLink);
    activeEditor.dispatchCommand(TOGGLE_LINK_COMMAND, isLink ? null : sanitizeUrl("https://"));
  }, [activeEditor, setIsLinkEditMode]);
};

export const MIN_FONT_SIZE = 1;
export const MAX_FONT_SIZE = 72;
export const DEFAULT_FONT_SIZE = 16;

/** Set the selection's font size, clamped to what the editor accepts. */
export const useApplyFontSize = () => {
  const { activeEditor } = useToolbarContext();

  return useCallback(
    (size: number) => {
      const clamped = Math.min(Math.max(size, MIN_FONT_SIZE), MAX_FONT_SIZE);
      activeEditor.update(() => {
        const selection = $getSelection();
        if (selection === null) return;
        $editFormatting(() => $patchStyleText(selection, { "font-size": `${clamped}px` }));
      });
      return clamped;
    },
    [activeEditor]
  );
};

/** The table's commands by group, in the order every menu shows them. Each
 *  is also its words' key under `tableCommands`. */
export const TABLE_ACTION_GROUPS = [
  ["insertRowsAbove", "insertRowsBelow", "insertColumnsLeft", "insertColumnsRight"],
  ["deleteRows", "deleteColumns", "deleteTable"],
  ["mergeCells", "unmergeCells"],
  ["headerRow", "headerColumn"],
  ["sortAscending", "sortDescending"],
  ["distributeRows", "distributeColumns"],
  ["moveRowUp", "moveRowDown", "moveColumnLeft", "moveColumnRight"],
] as const;

export type TableActionId = (typeof TABLE_ACTION_GROUPS)[number][number];
type SelectedTable = NonNullable<ReturnType<typeof $selectedTable>>;

/**
 * What can be done to the table the selection is in, by group, for as many
 * rows and columns as it covers; null outside a table. Each runs on the
 * selection as it is when chosen, and a command that cannot apply is left
 * out: merging one cell, moving the first row up, or sorting and moving in a
 * table whose merged cells a reorder would tear.
 */
export function $tableActions(
  editor: LexicalEditor,
  t: TFunction<"editor">
): EditorAction[][] | null {
  const selected = $selectedTable();
  if (!selected) return null;
  const { table, first, spans, top, left, bottom, right } = selected;
  const [map] = $computeTableMapSkipCellCheck(table, null, null);
  const rows = bottom - top + 1;
  const columns = right - left + 1;
  const simple = $isSimpleTable(table);
  // The table's own, as Word's ticks are, wherever in it the selection is:
  // its first row or column, or as many of the first as are selected.
  const corner = map[0][0].cell;
  const headerRow = corner.hasHeaderState(TableCellHeaderStates.ROW);
  const headerColumn = corner.hasHeaderState(TableCellHeaderStates.COLUMN);
  const onTable = (act: (now: SelectedTable) => void) => () =>
    editor.update(() => {
      const now = $selectedTable();
      if (now) act(now);
    });
  const times = (count: number, act: () => void) => () =>
    editor.update(() => {
      for (let i = 0; i < count; i++) act();
    });

  const all: Record<
    TableActionId,
    { Icon: LucideIcon; run: () => void; count?: number; active?: boolean; shown?: boolean }
  > = {
    insertRowsAbove: {
      Icon: ArrowUpToLine,
      count: rows,
      run: times(rows, () => $insertTableRowAtSelection(false)),
    },
    insertRowsBelow: {
      Icon: ArrowDownToLine,
      count: rows,
      run: times(rows, () => $insertTableRowAtSelection(true)),
    },
    insertColumnsLeft: {
      Icon: ArrowLeftToLine,
      count: columns,
      run: times(columns, () => $insertTableColumnAtSelection(false)),
    },
    insertColumnsRight: {
      Icon: ArrowRightToLine,
      count: columns,
      run: times(columns, () => $insertTableColumnAtSelection(true)),
    },
    deleteRows: { Icon: Trash2Icon, count: rows, run: times(1, $deleteTableRowAtSelection) },
    deleteColumns: {
      Icon: Trash2Icon,
      count: columns,
      run: times(1, $deleteTableColumnAtSelection),
    },
    deleteTable: { Icon: Trash2Icon, run: onTable(({ table }) => table.remove()) },
    mergeCells: {
      Icon: MergeIcon,
      shown: spans.length > 1,
      run: onTable(({ spans }) => $mergeCells(spans.map((span) => span.cell))),
    },
    unmergeCells: {
      Icon: SplitIcon,
      shown: spans.length === 1 && (first.getColSpan() > 1 || first.getRowSpan() > 1),
      run: times(1, $unmergeCell),
    },
    headerRow: {
      Icon: PanelTopIcon,
      active: headerRow,
      run: onTable(({ table, top, bottom }) => {
        const last = headerRow ? map.length - 1 : top === 0 ? bottom : 0;
        for (let row = 0; row <= last; row++) $setTableRowIsHeader(table, row, !headerRow);
      }),
    },
    headerColumn: {
      Icon: PanelLeftIcon,
      active: headerColumn,
      run: onTable(({ table, left, right }) => {
        const last = headerColumn ? map[0].length - 1 : left === 0 ? right : 0;
        for (let column = 0; column <= last; column++) {
          $setTableColumnIsHeader(table, column, !headerColumn);
        }
      }),
    },
    sortAscending: {
      Icon: ArrowDownAZIcon,
      shown: simple,
      run: onTable(({ table, left }) => $sortTable(table, left, false)),
    },
    sortDescending: {
      Icon: ArrowDownZAIcon,
      shown: simple,
      run: onTable(({ table, left }) => $sortTable(table, left, true)),
    },
    // Within one row or column, the whole table, as a word processor does.
    distributeRows: {
      Icon: AlignVerticalDistributeCenterIcon,
      run: onTable(({ table, top, bottom }) =>
        $distributeRows(editor, table, bottom > top ? top : 0, bottom > top ? bottom : Infinity)
      ),
    },
    distributeColumns: {
      Icon: AlignHorizontalDistributeCenterIcon,
      run: onTable(({ table, left, right }) =>
        $distributeColumns(editor, table, right > left ? left : 0, right > left ? right : Infinity)
      ),
    },
    // The selected rows or columns move as one block, past the one beside it.
    moveRowUp: {
      Icon: ArrowUpIcon,
      shown: simple && top > 0,
      run: onTable(({ table, top, bottom }) => $moveTableRow(table, top - 1, bottom)),
    },
    moveRowDown: {
      Icon: ArrowDownIcon,
      shown: simple && bottom < map.length - 1,
      run: onTable(({ table, top, bottom }) => $moveTableRow(table, bottom + 1, top)),
    },
    moveColumnLeft: {
      Icon: ArrowLeftIcon,
      shown: simple && left > 0,
      run: onTable(({ table, left, right }) => $moveTableColumn(table, left - 1, right)),
    },
    moveColumnRight: {
      Icon: ArrowRightIcon,
      shown: simple && right < (map[0]?.length ?? 0) - 1,
      run: onTable(({ table, left, right }) => $moveTableColumn(table, right + 1, left)),
    },
  };

  return TABLE_ACTION_GROUPS.map((ids) =>
    ids
      .filter((id) => all[id].shown !== false)
      .map((id) => {
        const { Icon, run, count, active } = all[id];
        return {
          id,
          label: t(`tableCommands.${id}`, { count }),
          icon: <Icon className="size-4" />,
          active,
          run,
        };
      })
  ).filter((group) => group.length > 0);
}

/** What the menus would show of some actions, to tell when it changes. */
const shownOf = (actions: EditorAction[] | EditorAction[][] | null) =>
  JSON.stringify(
    actions?.map((group) =>
      [group].flat().map(({ id, label, active, disabled }) => [id, label, active, disabled])
    )
  );

/** What `$read` offers, kept up as the selection moves. */
function useSelectionActions<Actions extends EditorAction[] | EditorAction[][]>(
  $read: (editor: LexicalEditor, t: TFunction<"editor">) => Actions | null
): Actions | null {
  const [editor] = useLexicalComposerContext();
  const { t } = useTranslation("editor");
  const [actions, setActions] = useState<Actions | null>(null);

  useEffect(() => {
    const read = () => {
      const next = editor.read(() => $read(editor, t));
      // Kept while the menus would show the same, so typing draws nothing
      // new.
      setActions((prev) => (shownOf(prev) === shownOf(next) ? prev : next));
    };
    read();
    return editor.registerUpdateListener(read);
  }, [editor, t, $read]);

  return actions;
}

/** {@link $tableActions}, kept up as the selection moves. */
export const useTableActions = () => useSelectionActions($tableActions);

/** The columns a document can be laid out in, each by its template: the ones
 *  the caret is in take the layout chosen, and elsewhere it goes in as new
 *  columns. */
export function $columnActions(editor: LexicalEditor, t: TFunction<"editor">): EditorAction[] {
  const now = $columnsAtCaret()?.getTemplateColumns() ?? ONE_COLUMN;
  return [
    {
      id: ONE_COLUMN,
      label: t("columnLayouts.one"),
      active: now === ONE_COLUMN,
      run: () =>
        editor.update(() => {
          const columns = $columnsAtCaret();
          if (columns) $removeColumns(columns);
        }),
    },
    ...COLUMN_LAYOUTS.map(({ label, template }) => ({
      id: template,
      label: t(label),
      active: template === now,
      run: () => {
        const nodeKey = editor.read(() => $columnsAtCaret()?.getKey());
        if (nodeKey) editor.dispatchCommand(UPDATE_LAYOUT_COMMAND, { template, nodeKey });
        else editor.dispatchCommand(INSERT_LAYOUT_COMMAND, template);
      },
    })),
  ];
}

/** Text in no columns, as a template. */
const ONE_COLUMN = "1fr";

function $columnsAtCaret() {
  const selection = $getSelection();
  return $isRangeSelection(selection)
    ? $findMatchingParent(selection.anchor.getNode(), $isLayoutContainerNode)
    : null;
}

/** {@link $columnActions}, kept up as the selection moves. */
export const useColumnActions = () => useSelectionActions($columnActions);

/** How text wraps around the selected pictures and shapes, or the one with
 *  `key` where it is not among them: one choice per layout, the one they all
 *  have active, all of them disabled where one can only be in line. */
export function $wrapActions(
  editor: LexicalEditor,
  t: TFunction<"editor">,
  key?: NodeKey | null
): EditorAction[] | null {
  const nodes = $picked(key);
  if (!nodes.length) return null;
  const modes = new Set(nodes.map((node) => $getFormat(node).wrap?.mode ?? "inline"));
  const disabled = !nodes.every($canWrap);
  return WRAP_MODES.map((mode) => ({
    id: mode,
    label: t(`wrap.${mode}`),
    icon: <WrapIcon mode={mode} />,
    active: modes.size === 1 && modes.has(mode),
    disabled,
    // Found again as it runs: the menu bar keeps actions that show the same
    // while the selection moves to another picture or shape.
    run: () => editor.update(() => $wrapAs(editor, $picked(key), mode)),
  }));
}

/** The selected pictures and shapes that are not locked, or the one with
 *  `key` where it is not among them. */
function $picked(key?: NodeKey | null): ObjectNode[] {
  const selected = $selectedObjects(true);
  if (!key || selected.some((node) => node.getKey() === key)) return selected;
  const node = $getNodeByKey(key);
  return $isObjectNode(node) && !$getFormat(node).locked ? [node] : [];
}

/** {@link $wrapActions} for what is selected, kept up as it changes. */
export const useWrapActions = () => useSelectionActions($wrapActions);

export const ARRANGE_ACTIONS = [
  "forward",
  "front",
  "backward",
  "back",
  "group",
  "ungroup",
] as const;

const ARRANGE_ICONS = {
  forward: BringToFrontIcon,
  front: ChevronsUpIcon,
  backward: SendToBackIcon,
  back: ChevronsDownIcon,
  group: GroupIcon,
  ungroup: UngroupIcon,
};

/** What changes the place of the selected pictures and shapes among the
 *  layers, one that cannot be used on them disabled; null with none
 *  selected. */
export function $arrangeActions(
  editor: LexicalEditor,
  t: TFunction<"editor">
): EditorAction[] | null {
  const selected = $selectedObjects();
  if (!selected.length) return null;
  const { up, down } = $canArrange();
  const grouped = selected.some((node) => $getFormat(node).group && $placeOf(node));
  const enabled = {
    forward: up,
    front: up,
    backward: down,
    back: down,
    group: $canGroup(editor, selected),
    ungroup: grouped && selected.every((node) => !$getFormat(node).locked),
  };
  return ARRANGE_ACTIONS.map((id) => {
    const Icon = ARRANGE_ICONS[id];
    return {
      id,
      label: t(`arrange.${id}`),
      icon: <Icon className="size-4" />,
      disabled: !enabled[id],
      run: () =>
        editor.update(() => {
          if (id === "group") $group(editor, $selectedObjects());
          else if (id === "ungroup") $ungroup($selectedObjects());
          else $arrange(editor, id);
        }),
    };
  });
}

/** {@link $arrangeActions}, kept up as what is selected changes. */
export const useArrangeActions = () => useSelectionActions($arrangeActions);

const EDGE_ICONS = {
  left: AlignStartVertical,
  center: AlignCenterVertical,
  right: AlignEndVertical,
  top: AlignStartHorizontal,
  middle: AlignCenterHorizontal,
  bottom: AlignEndHorizontal,
};

/** What lines up the selected pictures and shapes and spaces them evenly, one
 *  that cannot be used on them disabled, and whether that is with each other
 *  or with the page: one alone, always the page, which has a top and a bottom
 *  only where the document is `paged`. Null with none selected. */
export function useAlignActions(paged: boolean): EditorAction[][] | null {
  const { toPage } = useExtensionDependency(LayersExtension).output;
  const chosen = useExtensionSignalValue(LayersExtension, "toPage");
  const $read = useCallback(
    (editor: LexicalEditor, t: TFunction<"editor">): EditorAction[][] | null => {
      if (!$selectedObjects().length) return null;
      const can = $canAlign();
      const page = chosen || !can.together;
      const edge = (id: keyof typeof EDGE_ICONS, disabled: boolean): EditorAction => {
        const Icon = EDGE_ICONS[id];
        return {
          id,
          label: t(`formatPanel.${page ? "onPage" : "edges"}.${id}`),
          icon: <Icon className="size-4" />,
          disabled,
          run: () => editor.update(() => $lineUp(editor, id, page)),
        };
      };
      const noDown = !can.down || (page && !paged);
      return [
        [edge("left", !can.across), edge("center", !can.across), edge("right", !can.across)],
        [edge("top", noDown), edge("middle", noDown), edge("bottom", noDown)],
        [
          {
            id: "distributeAcross",
            label: t("formatPanel.distributeAcross"),
            icon: <AlignHorizontalDistributeCenterIcon className="size-4" />,
            disabled: !can.distribute,
            run: () => editor.update(() => $distribute(editor, "across")),
          },
          {
            id: "distributeDown",
            label: t("formatPanel.distributeDown"),
            icon: <AlignVerticalDistributeCenterIcon className="size-4" />,
            disabled: !can.distribute,
            run: () => editor.update(() => $distribute(editor, "down")),
          },
        ],
        [false, true].map((value) => ({
          id: value ? "toPage" : "toEach",
          label: t(value ? "formatPanel.onPageLabel" : "formatPanel.lineUp"),
          active: page === value,
          disabled: !can.together,
          run: () => {
            toPage.value = value;
          },
        })),
      ];
    },
    [chosen, toPage, paged]
  );
  return useSelectionActions($read);
}
