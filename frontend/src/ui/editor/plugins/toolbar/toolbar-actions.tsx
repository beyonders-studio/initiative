import { $createCodeNode, $isCodeNode } from "@lexical/code";
import { CODE_LANGUAGE_FRIENDLY_NAME_MAP } from "@lexical/code-prism";
import { INSERT_HORIZONTAL_RULE_COMMAND } from "@lexical/extension";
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
import {
  $createHeadingNode,
  $createQuoteNode,
  $isHeadingNode,
  $isQuoteNode,
} from "@lexical/rich-text";
import { $patchStyleText, $setBlocksType } from "@lexical/selection";
import { $isTableSelection } from "@lexical/table";
import {
  $findMatchingParent,
  $getNearestBlockElementAncestorOrThrow,
  IS_APPLE,
  mergeRegister,
} from "@lexical/utils";
import {
  $createParagraphNode,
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
  OUTDENT_CONTENT_COMMAND,
  REDO_COMMAND,
  type TextFormatType,
  UNDO_COMMAND,
} from "lexical";
import {
  AlignCenterIcon,
  AlignJustifyIcon,
  AlignLeftIcon,
  AlignRightIcon,
  BoldIcon,
  Columns3Icon,
  ImageIcon,
  IndentDecreaseIcon,
  IndentIncreaseIcon,
  ItalicIcon,
  PenTool,
  ScissorsIcon,
  StrikethroughIcon,
  SubscriptIcon,
  SuperscriptIcon,
  TableIcon,
  Tag,
  UnderlineIcon,
} from "lucide-react";
import { type ReactNode, useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { useToolbarContext } from "@/ui/editor/context/toolbar-context";
import type { ShowModal } from "@/ui/editor/editor-hooks/use-modal";
import { useUpdateToolbarHandler } from "@/ui/editor/editor-hooks/use-update-toolbar";
import { INSERT_CALLOUT_COMMAND } from "@/ui/editor/extensions/callout-extension";
import { INSERT_EXCALIDRAW_COMMAND } from "@/ui/editor/extensions/excalidraw-extension";
import { ImagesExtension } from "@/ui/editor/extensions/images-extension";
import {
  $selectedTextBlocks,
  $setSpacing,
} from "@/ui/editor/extensions/paragraph-spacing-extension";
import { INSERT_STATUS_COMMAND } from "@/ui/editor/extensions/status-extension";
import {
  $createSubtitleNode,
  $createTitleNode,
  $isTitleOrSubtitleNode,
} from "@/ui/editor/nodes/title-node";
import { CalloutIcon } from "@/ui/editor/plugins/callout-icon";
import { EmbedConfigs } from "@/ui/editor/plugins/embeds/auto-embed-plugin";
import { InsertLayoutDialog } from "@/ui/editor/plugins/layout-plugin";
import { MERMAID_LANGUAGE } from "@/ui/editor/plugins/mermaid-preview-plugin";
import { InsertTableDialog } from "@/ui/editor/plugins/table-plugin";
import { useBlockTypeToBlockName } from "@/ui/editor/plugins/toolbar/block-format/block-format-data";
import { getSelectedNode } from "@/ui/editor/utils/get-selected-node";
import { isPresetColor } from "@/ui/lib/colors";
import { sanitizeUrl } from "@/ui/lib/safeUrl";
import { isThemeColor, themeVariable } from "@/ui/lib/theme-colors";

/**
 * One thing the toolbar can do, as data rather than as a rendered control, so
 * a group of buttons and a menu's entries are drawn from the same list.
 */
export interface EditorAction {
  id: string;
  label: string;
  icon: ReactNode;
  run: () => void;
  /** Whether the selection already carries this, where that is meaningful. */
  active?: boolean;
  /** Its name with its keyboard shortcut, for the button's tooltip. */
  title?: string;
  /** Its keyboard shortcut alone, for a menu entry's end. */
  shortcut?: string;
}

/** A picker in the row drawn flat, like the buttons beside it. */
export const TOOLBAR_SELECT =
  "h-8 w-auto gap-1 border-transparent px-2 shadow-none hover:bg-accent";

/** A shortcut on the modifier this platform uses: ⌘B on a Mac, Ctrl+B elsewhere. */
export const shortcutOf = (key: string) => `${IS_APPLE ? "⌘" : "Ctrl+"}${key}`;

/** A name with its shortcut, as a tooltip spells it. */
export const withShortcut = (label: string, key: string) => `${label} (${shortcutOf(key)})`;

export const UNDO_SHORTCUT = shortcutOf("Z");
export const REDO_SHORTCUT = IS_APPLE ? "⇧⌘Z" : "Ctrl+Y";

/** Something the host adds to the toolbar's Insert menu, done in the editor
 *  the selection is in. */
export interface InsertAction extends Omit<EditorAction, "run" | "active"> {
  run: (editor: LexicalEditor, showModal: ShowModal) => void;
}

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
        $setBlocksType(selection, () => $createParagraphNode());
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
      activeEditor.update(() => $setBlocksType($getSelection(), create));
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

  return types.map((type) => ({
    id: type,
    label: names[type].label,
    icon: names[type].icon,
    active: blockType === type,
    run: () => apply(type),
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
 *  included, back to plain body text. */
export const useClearFormatting = () => {
  const { activeEditor } = useToolbarContext();

  return useCallback(() => {
    activeEditor.update(() => {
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
    });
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

/** Everything the insert picker offers: the core's, gated by what this surface
 *  supports, then the host's. */
export const useBlockInsertActions = ({
  rich,
  hostActions,
}: {
  rich: boolean;
  hostActions: readonly InsertAction[];
}): EditorAction[] => {
  const { activeEditor, showModal } = useToolbarContext();
  const { t } = useTranslation("editor");
  const insertImage = useExtensionDependency(ImagesExtension).config.insert;

  const actions: EditorAction[] = [];

  if (rich) {
    actions.push({
      id: "horizontal-rule",
      label: t("horizontalRule"),
      icon: <ScissorsIcon className="size-4" />,
      run: () => activeEditor.dispatchCommand(INSERT_HORIZONTAL_RULE_COMMAND, undefined),
    });
  }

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
    run: () =>
      showModal(t("insertTable"), (onClose) => (
        <InsertTableDialog activeEditor={activeEditor} onClose={onClose} />
      )),
  });

  if (rich) {
    actions.push({
      id: "status",
      label: t("status"),
      icon: <Tag className="size-4" />,
      run: () => activeEditor.dispatchCommand(INSERT_STATUS_COMMAND, undefined),
    });
    actions.push({
      id: "drawing",
      label: t("drawing"),
      icon: <PenTool className="size-4" />,
      run: () => activeEditor.dispatchCommand(INSERT_EXCALIDRAW_COMMAND, undefined),
    });
    actions.push({
      id: "callout",
      label: t("callout"),
      icon: <CalloutIcon variant="info" className="size-4" />,
      run: () => activeEditor.dispatchCommand(INSERT_CALLOUT_COMMAND, "info"),
    });
    actions.push({
      id: "columns",
      label: t("columnsLayout"),
      icon: <Columns3Icon className="size-4" />,
      run: () =>
        showModal(t("insertColumnsLayout"), (onClose) => (
          <InsertLayoutDialog activeEditor={activeEditor} onClose={onClose} />
        )),
    });
  }

  actions.push(
    ...EmbedConfigs.map((embed) => ({
      id: embed.type,
      label: embed.contentNameKey
        ? (t(embed.contentNameKey as never) as string)
        : embed.contentName,
      icon: embed.icon,
      run: () => activeEditor.dispatchCommand(INSERT_EMBED_COMMAND, embed.type),
    }))
  );

  actions.push(
    ...hostActions.map(({ run, ...action }) => ({
      ...action,
      run: () => run(activeEditor, showModal),
    }))
  );

  return actions;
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
        if (selection !== null) $patchStyleText(selection, { [property]: value || null });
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
        if (selection !== null) $patchStyleText(selection, { "font-size": `${clamped}px` });
      });
      return clamped;
    },
    [activeEditor]
  );
};
