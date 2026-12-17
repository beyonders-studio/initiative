import type { Transformer } from "@lexical/markdown";
import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { CLEAR_EDITOR_COMMAND } from "lexical";
import {
  AlignLeftIcon,
  Columns3Icon,
  EraserIcon,
  FileCodeIcon,
  LinkIcon,
  ListChevronsUpDownIcon,
  ListIcon,
  MicIcon,
  PilcrowIcon,
  RedoIcon,
  SearchIcon,
  TableIcon,
  Trash2Icon,
  TypeIcon,
  UndoIcon,
  UploadIcon,
} from "lucide-react";
import { Children, Fragment, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import { DialogFooter } from "@/ui/dialog";
import {
  DropdownMenuCheckboxItem,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuShortcut,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
} from "@/ui/dropdown-menu";
import { useToolbarContext } from "@/ui/editor/context/toolbar-context";
import { type ReadImport, useImportFile } from "@/ui/editor/plugins/actions/import-export-plugin";
import {
  $isMarkdownSource,
  toggleMarkdownSource,
} from "@/ui/editor/plugins/actions/markdown-toggle-plugin";
import { SUPPORT_SPEECH_RECOGNITION } from "@/ui/editor/plugins/actions/speech-to-text-plugin";
import { useCurrentAlignment } from "@/ui/editor/plugins/toolbar/element-format-toolbar-plugin";
import { SpacingItems } from "@/ui/editor/plugins/toolbar/spacing-toolbar-plugin";
import {
  BLOCK_FORMAT_ORDER,
  type EditorAction,
  type InsertAction,
  LIST_TYPES,
  REDO_SHORTCUT,
  shortcutOf,
  UNDO_SHORTCUT,
  useAlignmentActions,
  useBlockFormatActions,
  useBlockInsertActions,
  useClearFormatting,
  useColumnActions,
  useHistoryActions,
  useIndentActions,
  useNumberFormatActions,
  useSubSuperActions,
  useTableActions,
  useTextFormatActions,
  useToggleLink,
  useWrapActions,
} from "@/ui/editor/plugins/toolbar/toolbar-actions";
import { $listSuggestions } from "@/ui/editor/suggestions/suggestion";
import type { SuggestionMode } from "@/ui/editor/suggestions/suggestions-extension";
import { MenuBar, type PageMenus } from "@/ui/menu-bar";

/** An action as a menu entry, or the submenu it opens. */
export const entry = (action: EditorAction): ReactNode => {
  const opens = action.choices?.map(entry) ?? action.submenu;
  return opens ? (
    submenu(action.id, action.label, action.icon, opens)
  ) : (
    <DropdownMenuItem key={action.id} onSelect={action.run}>
      {action.icon}
      {action.label}
      {action.shortcut ? <DropdownMenuShortcut>{action.shortcut}</DropdownMenuShortcut> : null}
    </DropdownMenuItem>
  );
};

/** A format the selection has or not, ticked while it has it. */
const check = (action: EditorAction) => (
  <DropdownMenuCheckboxItem
    key={action.id}
    checked={Boolean(action.active)}
    onCheckedChange={() => action.run()}
  >
    {action.icon}
    {action.label}
    {action.shortcut ? <DropdownMenuShortcut>{action.shortcut}</DropdownMenuShortcut> : null}
  </DropdownMenuCheckboxItem>
);

/** Actions of which one is in force, marked as a radio group marks it.
 *  Choosing the one in force leaves it, where running it again would undo it. */
const choice = (actions: EditorAction[]) => (
  <DropdownMenuRadioGroup value={actions.find((action) => action.active)?.id ?? ""}>
    {actions.map((action) => (
      <DropdownMenuRadioItem
        key={action.id}
        value={action.id}
        disabled={action.disabled}
        onSelect={action.active ? undefined : action.run}
      >
        {action.icon}
        {action.label}
      </DropdownMenuRadioItem>
    ))}
  </DropdownMenuRadioGroup>
);

/** Groups of actions with a line between them, one the selection has or not
 *  ticked while it has it. */
export const actionGroups = (groups: EditorAction[][]) =>
  groups.map((group, index) => (
    <Fragment key={group[0]?.id}>
      {index > 0 ? <DropdownMenuSeparator /> : null}
      {group.map((action) => (action.active === undefined ? entry(action) : check(action)))}
    </Fragment>
  ));

const submenu = (key: string, label: string, icon: ReactNode, entries: ReactNode) => (
  <DropdownMenuSub key={key}>
    <DropdownMenuSubTrigger>
      {icon}
      {label}
    </DropdownMenuSubTrigger>
    <DropdownMenuSubContent className="min-w-48">{entries}</DropdownMenuSubContent>
  </DropdownMenuSub>
);

/** Read as the menu opens, so it says what the body is now. Markdown has no
 *  way to write a suggestion, so it is closed while the body holds any. */
function MarkdownSourceItem({
  onToggle,
  suggestable,
}: {
  onToggle: () => void;
  suggestable: boolean;
}) {
  const { t } = useTranslation("editor");
  const [editor] = useLexicalComposerContext();
  const state = editor.getEditorState();
  return (
    <DropdownMenuCheckboxItem
      checked={state.read($isMarkdownSource)}
      disabled={suggestable && state.read($listSuggestions).length > 0}
      onCheckedChange={onToggle}
    >
      <FileCodeIcon />
      {t("menus.markdownSource")}
    </DropdownMenuCheckboxItem>
  );
}

/**
 * A document's menus, where a word processor keeps each command: File, Edit,
 * View, Insert, Format, Layout and Tools. The toolbar under them keeps what is used
 * every few words.
 *
 * What a mode closes, its menus leave out: suggesting carries words and four
 * formats, and viewing changes nothing.
 */
export function MenuBarPlugin({
  mode,
  readOnly,
  insertActions,
  setIsLinkEditMode,
  page,
  readImport,
  transformers,
  suggestable,
  dictating,
  onDictatingChange,
  onFind,
}: {
  mode: SuggestionMode;
  readOnly: boolean;
  insertActions: readonly InsertAction[];
  setIsLinkEditMode: (value: boolean) => void;
  page?: PageMenus;
  readImport?: ReadImport;
  transformers: Transformer[];
  /** The document can be suggested in. */
  suggestable: boolean;
  dictating: boolean;
  onDictatingChange: (dictating: boolean) => void;
  /** Opens find and replace under the toolbar. */
  onFind: () => void;
}) {
  const { t } = useTranslation(["editor", "ui"]);
  const [editor] = useLexicalComposerContext();
  const { activeEditor, showModal } = useToolbarContext();
  const editing = !readOnly && mode === "editing";
  const writing = !readOnly && mode !== "viewing";

  const history = useHistoryActions();
  const textFormats = useTextFormatActions();
  const subSuper = useSubSuperActions();
  const styles = useBlockFormatActions(BLOCK_FORMAT_ORDER);
  const lists = useBlockFormatActions(LIST_TYPES);
  const numberFormats = useNumberFormatActions();
  const table = useTableActions();
  const columns = useColumnActions();
  const wrap = useWrapActions();
  const alignments = useAlignmentActions(useCurrentAlignment());
  const indents = useIndentActions();
  const inserts = useBlockInsertActions({ rich: true, hostActions: insertActions });
  const clearFormatting = useClearFormatting();
  const toggleLink = useToggleLink(setIsLinkEditMode);
  const importFile = useImportFile(readImport);

  const clearDocument = () =>
    showModal(t("menus.clearDocumentTitle"), (onClose) => (
      <>
        <p className="text-muted-foreground text-sm">{t("menus.clearDocumentConfirm")}</p>
        <DialogFooter>
          <Button type="button" variant="outline" onClick={onClose}>
            {t("ui:cancel")}
          </Button>
          <Button
            type="button"
            variant="destructive"
            onClick={() => {
              editor.dispatchCommand(CLEAR_EDITOR_COMMAND, undefined);
              onClose();
            }}
          >
            {t("ui:clear")}
          </Button>
        </DialogFooter>
      </>
    ));

  return (
    <MenuBar
      className="px-1 pt-1"
      returnFocus={() => activeEditor.focus()}
      end={
        <>
          {dictating ? (
            <Button
              type="button"
              variant="secondary"
              size="sm"
              className="h-7"
              onClick={() => onDictatingChange(false)}
            >
              <MicIcon className="size-4" />
              {t("menus.stopDictating")}
            </Button>
          ) : null}
          {page?.end}
        </>
      }
      menus={{
        file: [
          page?.file,
          editing && (
            <DropdownMenuItem key="import" onSelect={importFile}>
              <UploadIcon />
              {t("ui:menuBar.import")}
            </DropdownMenuItem>
          ),
        ],
        // A reader can find, as in a word processor's Edit menu.
        edit: [
          writing && [
            <DropdownMenuItem key="undo" disabled={!history.canUndo} onSelect={history.undo}>
              <UndoIcon />
              {t("undo")}
              <DropdownMenuShortcut>{UNDO_SHORTCUT}</DropdownMenuShortcut>
            </DropdownMenuItem>,
            <DropdownMenuItem key="redo" disabled={!history.canRedo} onSelect={history.redo}>
              <RedoIcon />
              {t("redo")}
              <DropdownMenuShortcut>{REDO_SHORTCUT}</DropdownMenuShortcut>
            </DropdownMenuItem>,
            editing && <DropdownMenuSeparator key="separator" />,
            editing && (
              <DropdownMenuItem key="clear" onSelect={clearDocument}>
                <Trash2Icon />
                {t("menus.clearDocument")}
              </DropdownMenuItem>
            ),
            <DropdownMenuSeparator key="findSeparator" />,
          ],
          <DropdownMenuItem key="find" onSelect={onFind}>
            <SearchIcon />
            {t("ui:find.menu")}
            <DropdownMenuShortcut>{shortcutOf("F")}</DropdownMenuShortcut>
          </DropdownMenuItem>,
        ],
        view: [
          page?.view,
          editing && (
            <MarkdownSourceItem
              key="markdown"
              onToggle={() => toggleMarkdownSource(editor, transformers)}
              suggestable={suggestable}
            />
          ),
        ],
        insert: editing && [
          <DropdownMenuItem key="link" onSelect={toggleLink}>
            <LinkIcon />
            {t("menus.link")}
            <DropdownMenuShortcut>{shortcutOf("K")}</DropdownMenuShortcut>
          </DropdownMenuItem>,
          <DropdownMenuSeparator key="separator" />,
          ...inserts.map(entry),
        ],
        format: [
          writing &&
            submenu(
              "text",
              t("ui:menuBar.text"),
              <TypeIcon />,
              <>
                {textFormats.map(check)}
                {editing ? subSuper.map(check) : null}
              </>
            ),
          editing && [
            submenu("styles", t("menus.paragraphStyles"), <PilcrowIcon />, choice(styles)),
            // Ticked while in that list; choosing it again ends the list, as
            // the toolbar's list buttons do. In a numbered list, how its
            // level counts.
            submenu(
              "lists",
              t("menus.lists"),
              <ListIcon />,
              <>
                {lists.map(check)}
                {numberFormats.length > 0 ? (
                  <>
                    <DropdownMenuSeparator />
                    {choice(numberFormats)}
                  </>
                ) : null}
              </>
            ),
            // Google Docs' Format › Table, while the caret is in one.
            table && submenu("table", t("menus.table"), <TableIcon />, actionGroups(table)),
            <DropdownMenuSeparator key="separator" />,
            <DropdownMenuItem key="clearFormatting" onSelect={clearFormatting}>
              <EraserIcon />
              {t("clearFormatting")}
            </DropdownMenuItem>,
            Children.toArray(page?.format).length > 0 && <DropdownMenuSeparator key="page" />,
          ],
          page?.format,
        ],
        // Word's Layout: how the page and its paragraphs sit.
        layout: editing && [
          columns && submenu("columns", t("columnsLayout"), <Columns3Icon />, choice(columns)),
          submenu(
            "align",
            t("menus.alignIndent"),
            <AlignLeftIcon />,
            <>
              {choice(alignments)}
              <DropdownMenuSeparator />
              {indents.map(entry)}
            </>
          ),
          submenu("spacing", t("spacing.label"), <ListChevronsUpDownIcon />, <SpacingItems />),
          // Word's Layout › Wrap Text, while a picture or a shape is
          // selected; saying why where it can only be in line.
          wrap &&
            submenu(
              "wrap",
              t("wrap.label"),
              wrap.find((action) => action.active)?.icon,
              <>
                {wrap[0]?.disabled ? (
                  <DropdownMenuLabel className="max-w-60 font-normal text-muted-foreground text-xs">
                    {t("wrap.nested")}
                  </DropdownMenuLabel>
                ) : null}
                {choice(wrap)}
              </>
            ),
        ],
        tools: [
          editing && SUPPORT_SPEECH_RECOGNITION && (
            <DropdownMenuCheckboxItem
              key="dictate"
              checked={dictating}
              onCheckedChange={onDictatingChange}
            >
              <MicIcon />
              {t("menus.dictate")}
            </DropdownMenuCheckboxItem>
          ),
          page?.tools,
        ],
      }}
    />
  );
}
