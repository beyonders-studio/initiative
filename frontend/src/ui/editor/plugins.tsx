import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { TabIndentationPlugin } from "@lexical/react/LexicalTabIndentationPlugin";
import { TablePlugin } from "@lexical/react/LexicalTablePlugin";
import { useExtensionDependency } from "@lexical/react/useExtensionComponent";
import { useExtensionSignalValue } from "@lexical/react/useExtensionSignalValue";
import { IS_APPLE } from "@lexical/utils";
import { COMMAND_PRIORITY_EDITOR, KEY_DOWN_COMMAND } from "lexical";
import { type ReactNode, type RefObject, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { ContentEditable } from "@/ui/editor/editor-ui/content-editable";
import { ImagesExtension } from "@/ui/editor/extensions/images-extension";
import { MarkdownShortcutsExtension } from "@/ui/editor/extensions/markdown-shortcuts-extension";
import { ActionsPlugin } from "@/ui/editor/plugins/actions/actions-plugin";
import { CharacterLimitPlugin } from "@/ui/editor/plugins/actions/character-limit-plugin";
import { CounterCharacterPlugin } from "@/ui/editor/plugins/actions/counter-character-plugin";
import type { ReadImport } from "@/ui/editor/plugins/actions/import-export-plugin";
import { SpeechToTextPlugin } from "@/ui/editor/plugins/actions/speech-to-text-plugin";
import { CalloutActionMenuPlugin } from "@/ui/editor/plugins/callout-action-menu-plugin";
import { CodeActionMenuPlugin } from "@/ui/editor/plugins/code-action-menu-plugin";
import { ComponentPickerMenuPlugin } from "@/ui/editor/plugins/component-picker-menu-plugin";
import { ContextMenuPlugin } from "@/ui/editor/plugins/context-menu-plugin";
import { DragDropPastePlugin } from "@/ui/editor/plugins/drag-drop-paste-plugin";
import { DraggableBlockPlugin } from "@/ui/editor/plugins/draggable-block-plugin";
import { AutoEmbedPlugin } from "@/ui/editor/plugins/embeds/auto-embed-plugin";
import { TwitterPlugin } from "@/ui/editor/plugins/embeds/twitter-plugin";
import { YouTubePlugin } from "@/ui/editor/plugins/embeds/youtube-plugin";
import { EmojiPickerPlugin } from "@/ui/editor/plugins/emoji-picker-plugin";
import { FindReplacePlugin } from "@/ui/editor/plugins/find-replace-plugin";
import { FloatingLinkEditorPlugin } from "@/ui/editor/plugins/floating-link-editor-plugin";
import { FloatingTextFormatToolbarPlugin } from "@/ui/editor/plugins/floating-text-format-plugin";
import { MermaidPreviewPlugin } from "@/ui/editor/plugins/mermaid-preview-plugin";
import { AlignmentPickerPlugin } from "@/ui/editor/plugins/picker/alignment-picker-plugin";
import { BulletedListPickerPlugin } from "@/ui/editor/plugins/picker/bulleted-list-picker-plugin";
import { CalloutPickerPlugins } from "@/ui/editor/plugins/picker/callout-picker-plugin";
import { CheckListPickerPlugin } from "@/ui/editor/plugins/picker/check-list-picker-plugin";
import { CodePickerPlugin } from "@/ui/editor/plugins/picker/code-picker-plugin";
import { ColumnsLayoutPickerPlugins } from "@/ui/editor/plugins/picker/columns-layout-picker-plugin";
import type { ComponentPickerOption } from "@/ui/editor/plugins/picker/component-picker-option";
import { DiagramPickerPlugin } from "@/ui/editor/plugins/picker/diagram-picker-plugin";
import { DividerPickerPlugin } from "@/ui/editor/plugins/picker/divider-picker-plugin";
import { DrawingPickerPlugin } from "@/ui/editor/plugins/picker/drawing-picker-plugin";
import { EmbedsPickerPlugin } from "@/ui/editor/plugins/picker/embeds-picker-plugin";
import { HeadingPickerPlugin } from "@/ui/editor/plugins/picker/heading-picker-plugin";
import { ImagePickerPlugin } from "@/ui/editor/plugins/picker/image-picker-plugin";
import { NumberedListPickerPlugin } from "@/ui/editor/plugins/picker/numbered-list-picker-plugin";
import { ParagraphPickerPlugin } from "@/ui/editor/plugins/picker/paragraph-picker-plugin";
import { QuotePickerPlugin } from "@/ui/editor/plugins/picker/quote-picker-plugin";
import { StatusPickerPlugin } from "@/ui/editor/plugins/picker/status-picker-plugin";
import {
  DynamicTablePickerPlugin,
  TablePickerPlugin,
} from "@/ui/editor/plugins/picker/table-picker-plugin";
import { TabFocusPlugin } from "@/ui/editor/plugins/tab-focus-plugin";
import { TableActionMenuPlugin } from "@/ui/editor/plugins/table-action-menu-plugin";
import { TableResizePlugin } from "@/ui/editor/plugins/table-resize-plugin";
import { BlockFormatDropDown } from "@/ui/editor/plugins/toolbar/block-format-toolbar-plugin";
import { BlockInsertPlugin } from "@/ui/editor/plugins/toolbar/block-insert-plugin";
import { ClearFormattingToolbarPlugin } from "@/ui/editor/plugins/toolbar/clear-formatting-toolbar-plugin";
import { CodeLanguageToolbarPlugin } from "@/ui/editor/plugins/toolbar/code-language-toolbar-plugin";
import { ElementFormatToolbarPlugin } from "@/ui/editor/plugins/toolbar/element-format-toolbar-plugin";
import { FontColorToolbarPlugin } from "@/ui/editor/plugins/toolbar/font-color-toolbar-plugin";
import { FontFamilyToolbarPlugin } from "@/ui/editor/plugins/toolbar/font-family-toolbar-plugin";
import { FontFormatToolbarPlugin } from "@/ui/editor/plugins/toolbar/font-format-toolbar-plugin";
import { FontSizeToolbarPlugin } from "@/ui/editor/plugins/toolbar/font-size-toolbar-plugin";
import { HistoryToolbarPlugin } from "@/ui/editor/plugins/toolbar/history-toolbar-plugin";
import { LinkToolbarPlugin } from "@/ui/editor/plugins/toolbar/link-toolbar-plugin";
import { ListToolbarPlugin } from "@/ui/editor/plugins/toolbar/list-toolbar-plugin";
import { MenuBarPlugin } from "@/ui/editor/plugins/toolbar/menu-bar-plugin";
import { ShapesToolbarPlugin } from "@/ui/editor/plugins/toolbar/shapes-toolbar-plugin";
import { SpacingToolbarPlugin } from "@/ui/editor/plugins/toolbar/spacing-toolbar-plugin";
import type { InsertAction } from "@/ui/editor/plugins/toolbar/toolbar-actions";
import { ToolbarPlugin } from "@/ui/editor/plugins/toolbar/toolbar-plugin";
import {
  type SuggestionMode,
  SuggestionsExtension,
} from "@/ui/editor/suggestions/suggestions-extension";
import {
  type EditorSuggestions,
  IfSuggestions,
  ShowSuggestionsToggle,
  SuggestionModeMenu,
  SuggestionsPlugin,
} from "@/ui/editor/suggestions/suggestions-plugin";
import type { EditorVariant } from "@/ui/editor/variant";
import { cn } from "@/ui/lib/utils";
import type { PageMenus } from "@/ui/menu-bar";
import { OverflowToolbar, type OverflowToolbarItem } from "@/ui/overflow-toolbar";

/**
 * The row of controls over a document, laid out as a word processor's. On a
 * document it sits under the menus and keeps what is reached for every few
 * words; the rest is in the menus.
 *
 * One row, written once. What it can hold is a question about the editor's own
 * width — a document open beside the sidebar is narrower than the window says —
 * so the controls that no longer fit move into a panel at its end instead of
 * the row being swapped wholesale at a viewport breakpoint.
 *
 * Order is load-bearing, because the row sheds from the right: undo and the
 * text style are the last to go.
 */
function DocumentToolbar({
  blockType,
  variant,
  insertActions,
  setIsLinkEditMode,
  suggestions,
  readOnly,
  mode,
  surface,
}: {
  blockType: string;
  variant: EditorVariant;
  insertActions: readonly InsertAction[];
  setIsLinkEditMode: (value: boolean) => void;
  /** Who suggests here, where the page lets this document be suggested in:
   *  the toolbar then leads with the switch between Editing, Suggesting and
   *  Viewing, which a reader, who only views, goes without. */
  suggestions: EditorSuggestions | null;
  readOnly: boolean;
  /** While suggesting, only what a suggestion can carry is offered, and
   *  while viewing only whether to show the suggestions. */
  mode: SuggestionMode;
  /** The text, which Alt+F10 leaves for the toolbar and Escape returns to. */
  surface: HTMLElement | null;
}) {
  const { t } = useTranslation("editor");
  // The typesetting half of the toolbar. A document is a place to typeset; a
  // notice is a place to say something, so it gets the writing controls and
  // not the layout ones.
  const rich = variant === "document";

  const items: OverflowToolbarItem[] = [
    { id: "history", node: <HistoryToolbarPlugin /> },
    { id: "blockFormat", startsGroup: true, node: <BlockFormatDropDown /> },
  ];

  if (mode === "viewing") {
    items.length = 0;
    if (suggestions) items.push({ id: "showSuggestions", node: <ShowSuggestionsToggle /> });
  } else if (mode === "suggesting") {
    items.splice(1, 1, { id: "fontFormat", startsGroup: true, node: <FontFormatToolbarPlugin /> });
  } else if (blockType === "code") {
    // Inside a code block there is nothing to typeset — only which language it
    // is written in.
    items.push({ id: "codeLanguage", startsGroup: true, node: <CodeLanguageToolbarPlugin /> });
  } else {
    if (rich) {
      items.push(
        { id: "font", startsGroup: true, node: <FontFamilyToolbarPlugin /> },
        { id: "fontSize", node: <FontSizeToolbarPlugin /> }
      );
    }

    items.push({ id: "fontFormat", startsGroup: true, node: <FontFormatToolbarPlugin /> });
    if (rich) {
      items.push(
        { id: "fontColor", node: <FontColorToolbarPlugin /> },
        { id: "highlight", node: <FontColorToolbarPlugin highlight /> }
      );
    }
    items.push({
      id: "link",
      startsGroup: true,
      node: <LinkToolbarPlugin setIsLinkEditMode={setIsLinkEditMode} />,
    });

    // Aligning and clearing formatting are one-in-a-hundred on a notice, so
    // there they live in the panel however wide the composer gets rather than
    // costing a button above every one. A document has menus for them, and for
    // indenting and inserting.
    items.push(
      {
        id: "elementFormat",
        startsGroup: true,
        panelOnly: !rich,
        node: <ElementFormatToolbarPlugin />,
      },
      ...(rich ? [{ id: "spacing", node: <SpacingToolbarPlugin /> }] : []),
      { id: "lists", node: <ListToolbarPlugin indent={!rich} /> }
    );
    if (rich) items.push({ id: "shapes", startsGroup: true, node: <ShapesToolbarPlugin /> });
    if (!rich) {
      items.push(
        {
          id: "clearFormatting",
          startsGroup: true,
          panelOnly: true,
          node: <ClearFormattingToolbarPlugin />,
        },
        {
          id: "blockInsert",
          startsGroup: true,
          node: <BlockInsertPlugin rich={false} hostActions={insertActions} />,
        }
      );
    }
  }

  return (
    <OverflowToolbar
      items={items}
      leading={
        suggestions && !readOnly ? (
          <SuggestionModeMenu onChange={suggestions.onModeChange} />
        ) : undefined
      }
      label={t("format")}
      moreLabel={t("moreFormatting")}
      surface={surface}
      className="vertical-align-middle p-1"
    />
  );
}

export function Plugins({
  showToolbar = true,
  readOnly = false,
  collaborative = false,
  cursorsContainerRef,
  variant = "document",
  maxLength,
  compact = false,
  plugins,
  pickerOptions = [],
  insertActions = [],
  selectionActions,
  readImport,
  suggestions = null,
  aside,
  menus,
}: {
  showToolbar?: boolean;
  readOnly?: boolean;
  collaborative?: boolean;
  cursorsContainerRef?: RefObject<HTMLDivElement>;
  /** Which surface this is. `post` narrows the toolbar to what writing a
   *  notice needs — see `EditorVariant`. */
  variant?: EditorVariant;
  /** Characters a body may hold, shown as a remaining count. The server is
   *  still the authority; this is so nobody writes past the limit unaware. */
  maxLength?: number;
  /** The container already supplies the horizontal gutter — a post rendered
   *  in a card on the board, say — so the editor takes none of its own.
   *
   *  Deliberately not derived from `readOnly`: a post's own page renders it
   *  read-only for anyone without write access, and there the body must sit at
   *  the same offset a writer sees, not shift left because of who is looking.
   *  Height is a separate question and does follow `readOnly`. */
  compact?: boolean;
  /** The host's behaviours, mounted with the core's, given the element the
   *  floating menus are drawn in. */
  plugins?: (anchorElem: HTMLDivElement | null) => ReactNode;
  /** What the host adds to the `/` menu, after the core's inserts. */
  pickerOptions?: readonly ComponentPickerOption[];
  /** What the host adds to the toolbar's Insert menu, after the core's. */
  insertActions?: readonly InsertAction[];
  /** What the host adds to the toolbar over a selection. */
  selectionActions?: ReactNode;
  /** Finds the editor state in a file of the host's own format, which the
   *  import button reads ahead of a `.lexical` file. */
  readImport?: ReadImport;
  /** Who suggests here, where the page lets its document be suggested in. */
  suggestions?: EditorSuggestions | null;
  /** What sits beside the text, level with it: the host's margin, given the
   *  row the two share, which it measures to fit beside the text. */
  aside?: (row: HTMLElement | null) => ReactNode;
  /** What the page adds to a document's menus. With them, its reader sees the
   *  menus too, for what the page offers them. */
  menus?: PageMenus;
}) {
  const { t } = useTranslation("editor");
  const mode = useExtensionSignalValue(SuggestionsExtension, "mode");
  const suggesting = mode === "suggesting";
  // What edits the document's structure, closed while it is read or suggested
  // in: a suggestion carries words, breaks and four formats.
  const editing = !readOnly && mode === "editing";
  const [editor] = useLexicalComposerContext();
  // The typesetting half of the toolbar. A document is a place to typeset; a
  // notice is a place to say something, so it gets the writing controls and
  // not the layout ones.
  const rich = variant === "document";
  const [floatingAnchorElem, setFloatingAnchorElem] = useState<HTMLDivElement | null>(null);
  const transformers = useExtensionDependency(MarkdownShortcutsExtension).output;
  const insertImage = useExtensionDependency(ImagesExtension).config.insert;
  const [isLinkEditMode, setIsLinkEditMode] = useState<boolean>(false);
  const [row, setRow] = useState<HTMLDivElement | null>(null);
  const [editorRoot, setEditorRoot] = useState<HTMLElement | null>(null);
  useEffect(() => editor.registerRootListener((root) => setEditorRoot(root)), [editor]);
  // Dictation types at the caret, so it stops when writing does.
  const [dictating, setDictating] = useState(false);
  useEffect(() => {
    if (!editing) setDictating(false);
  }, [editing]);
  const withMenus = rich && (showToolbar || menus !== undefined);
  // How many times find has been asked for since it opened, 0 while it is
  // closed: each ask takes focus back to its query.
  const [findAsked, setFindAsked] = useState(0);
  const openFind = () => setFindAsked((asked) => asked + 1);
  // Ctrl+F, and Word's Ctrl+H, where the menus offer find. A Mac's Ctrl+H
  // deletes backwards, and its Cmd+H hides the app.
  useEffect(() => {
    if (!withMenus) return;
    return editor.registerCommand(
      KEY_DOWN_COMMAND,
      (event) => {
        const key = event.key.toLowerCase();
        const mod = IS_APPLE ? event.metaKey : event.ctrlKey;
        if (!mod || event.altKey || event.shiftKey) return false;
        if (key !== "f" && !(key === "h" && !IS_APPLE)) return false;
        event.preventDefault();
        setFindAsked((asked) => asked + 1);
        return true;
      },
      COMMAND_PRIORITY_EDITOR
    );
  }, [editor, withMenus]);

  // Enforce read-only mode. Viewing reads the document as it stands, so it
  // takes no writing either.
  useEffect(() => {
    editor.setEditable(!readOnly && mode !== "viewing");
  }, [editor, readOnly, mode]);

  // Built while the page can be edited, suggesting or not: some options read
  // hooks, so whether they are built cannot follow the mode.
  const pickerBaseOptions = readOnly
    ? []
    : [
        ParagraphPickerPlugin(t),
        HeadingPickerPlugin({ n: 1, t }),
        HeadingPickerPlugin({ n: 2, t }),
        HeadingPickerPlugin({ n: 3, t }),
        TablePickerPlugin(t),
        CheckListPickerPlugin(t),
        NumberedListPickerPlugin(t),
        BulletedListPickerPlugin(t),
        QuotePickerPlugin(t),
        ...CalloutPickerPlugins(t),
        CodePickerPlugin(t),
        DividerPickerPlugin(t),
        EmbedsPickerPlugin({ embed: "tweet" }),
        EmbedsPickerPlugin({ embed: "youtube-video" }),
        ...(insertImage ? [ImagePickerPlugin(insertImage, t)] : []),
        DrawingPickerPlugin(t),
        DiagramPickerPlugin(t),
        StatusPickerPlugin(t),
        ...pickerOptions,
        ...ColumnsLayoutPickerPlugins(t),
        AlignmentPickerPlugin({ alignment: "left", t }),
        AlignmentPickerPlugin({ alignment: "center", t }),
        AlignmentPickerPlugin({ alignment: "right", t }),
        AlignmentPickerPlugin({ alignment: "justify", t }),
      ];

  const onRef = (_floatingAnchorElem: HTMLDivElement) => {
    if (_floatingAnchorElem !== null) {
      setFloatingAnchorElem(_floatingAnchorElem);
    }
  };

  // A reader has no toolbar but the one that shows the suggestions, where
  // there are any.
  const toolbarRow = (blockType: string) => {
    const row = (
      <DocumentToolbar
        blockType={blockType}
        variant={variant}
        insertActions={insertActions}
        setIsLinkEditMode={setIsLinkEditMode}
        suggestions={suggestions}
        readOnly={readOnly}
        mode={mode}
        surface={editorRoot}
      />
    );
    return showToolbar ? (
      row
    ) : suggestions && readOnly ? (
      <IfSuggestions>{row}</IfSuggestions>
    ) : null;
  };
  // `data-editor-toolbar` marks what sits over the top of the scrollport: it
  // sticks there, so anything scrolled to has to clear it. Measured rather
  // than assumed, because its height follows its contents. The spreadsheet
  // toolbar's tint (`muted` at 20%) is mixed onto the page rather than laid
  // over it, as this bar and the count below stick over scrolled text. A full
  // `bg-muted` bar is the colour of a pressed button's `bg-accent`, which left
  // bold, italic and the rest with no visible on state.
  const header = (
    <ToolbarPlugin>
      {({ blockType }) => (
        <div
          data-editor-toolbar
          className="sticky top-0 z-10 border-b bg-[color-mix(in_oklab,var(--muted)_20%,var(--background))]"
        >
          {withMenus ? (
            <MenuBarPlugin
              mode={mode}
              readOnly={readOnly}
              insertActions={insertActions}
              setIsLinkEditMode={setIsLinkEditMode}
              page={menus}
              readImport={readImport}
              transformers={transformers}
              suggestable={suggestions !== null}
              dictating={dictating}
              onDictatingChange={setDictating}
              onFind={openFind}
            />
          ) : null}
          {toolbarRow(blockType)}
          {withMenus && findAsked > 0 ? (
            <FindReplacePlugin
              canReplace={!readOnly && mode !== "viewing"}
              focusKey={findAsked}
              onClose={() => setFindAsked(0)}
            />
          ) : null}
        </div>
      )}
    </ToolbarPlugin>
  );

  return (
    // A column that fills the editor's scrollport (which has a definite height
    // only in fullscreen; elsewhere `min-h-full` resolves to auto and this is a
    // plain block). The content region below grows into the leftover space so
    // the actions bar's `sticky bottom-0` has somewhere to stick to even when
    // the document is shorter than the viewport.
    <div className="relative flex min-h-full flex-col">
      {showToolbar || withMenus ? (
        header
      ) : suggestions && readOnly ? (
        <IfSuggestions>{header}</IfSuggestions>
      ) : null}
      <div className="relative grow">
        <div className="relative">
          {/* Horizontal padding lives on this wrapper, not the ContentEditable root:
              lexical 0.45 writes an inline `padding-inline-start` on the editable
              (from node indent) which would override a `px-*` class to 0. Its guard
              is `indent === 0`, but our nodes' __indent is `undefined`, so it emits
              `calc(undefined * ...)`. Revisit (move padding back) once lexical fixes
              the guard — expected in 0.46. */}
          {/* The writing gutter. A body whose container already pads it —
              a post in a card on the board — takes none of its own. */}
          <div ref={setRow} className="flex">
            <div className={cn("min-w-0 flex-1", compact ? "px-0" : "px-8")} ref={onRef}>
              <ContentEditable
                placeholder={t("placeholder")}
                className={cn(
                  "ContentEditable__root relative block focus:outline-none",
                  // A writing surface reserves a page to write on. A notice being
                  // *read* is only as tall as what it says — a floor would put an
                  // empty half-screen under every two-line post, on the board and
                  // on its own page alike.
                  variant === "post" && readOnly ? "py-2" : "min-h-72 pt-4 pb-14"
                )}
              />
            </div>
            {aside?.(row)}
          </div>
          {collaborative && <div ref={cursorsContainerRef} className="collaboration-cursors" />}
        </div>

        {/* A table wider than the page, once its columns are resized, scrolls. */}
        <TablePlugin hasCellMerge hasCellBackgroundColor hasHorizontalScroll />
        {/* Everything from here to the picker below is an editing affordance —
            a drag handle, a typeahead, a hover menu. None of it renders any of
            the document, and a read-only view mounts one of these per card on
            a board. Left mounted it was the largest thing a post cost to
            scroll past. What is NOT gated is what a reader needs: the nodes
            themselves and link sanitizing. The host gates its own plugins. */}
        {suggestions && <SuggestionsPlugin {...suggestions} readOnly={readOnly} />}
        {editing && <TableActionMenuPlugin anchorElem={floatingAnchorElem} readOnly={readOnly} />}
        {editing && <TableResizePlugin anchorElem={floatingAnchorElem} />}
        {editing && <CalloutActionMenuPlugin anchorElem={floatingAnchorElem} />}
        {editing && <TabIndentationPlugin />}

        {/* Ungated: a reader needs the diagram more than a writer does. */}
        <MermaidPreviewPlugin />
        {plugins?.(floatingAnchorElem)}
        {editing && <DraggableBlockPlugin anchorElem={floatingAnchorElem} />}

        {/* Turns a pasted URL into an embed. The embed NODES render without
            it; this is the conversion, which only an editor does. */}
        {editing && <AutoEmbedPlugin />}
        <TwitterPlugin />
        <YouTubePlugin />

        {editing && <CodeActionMenuPlugin anchorElem={floatingAnchorElem} />}

        {!readOnly && <TabFocusPlugin />}

        {editing && (
          <ComponentPickerMenuPlugin
            baseOptions={pickerBaseOptions}
            dynamicOptionsFn={({ queryString }) => DynamicTablePickerPlugin({ queryString, t })}
          />
        )}

        {editing && <ContextMenuPlugin />}
        {dictating && editing && <SpeechToTextPlugin />}
        {editing && <DragDropPastePlugin />}
        {editing && <EmojiPickerPlugin />}

        {!suggesting && (
          <FloatingLinkEditorPlugin
            anchorElem={floatingAnchorElem}
            isLinkEditMode={isLinkEditMode}
            setIsLinkEditMode={setIsLinkEditMode}
          />
        )}
        <FloatingTextFormatToolbarPlugin
          anchorElem={floatingAnchorElem}
          setIsLinkEditMode={setIsLinkEditMode}
          actions={suggesting ? undefined : selectionActions}
        />
      </div>
      {showToolbar && (
        <ActionsPlugin>
          {/* The same fill as the toolbar above, for the same reasons. With a
              limit, what matters is how much is left; without one, how much
              there is. */}
          <div className="sticky bottom-0 z-10 clear-both flex items-center justify-center border-t bg-[color-mix(in_oklab,var(--muted)_20%,var(--background))] p-1">
            {maxLength !== undefined ? (
              <CharacterLimitPlugin maxLength={maxLength} charset="UTF-16" />
            ) : (
              <CounterCharacterPlugin charset="UTF-16" />
            )}
          </div>
        </ActionsPlugin>
      )}
    </div>
  );
}
