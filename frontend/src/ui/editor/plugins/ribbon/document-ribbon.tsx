import type { Transformer } from "@lexical/markdown";
import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { IS_APPLE } from "@lexical/utils";
import {
  $getSelection,
  $isRangeSelection,
  CLEAR_EDITOR_COMMAND,
  COMMAND_PRIORITY_LOW,
  KEY_DOWN_COMMAND,
} from "lexical";
import {
  Grid3x3Icon,
  MagnetIcon,
  MicIcon,
  Minus,
  Plus,
  RulerIcon,
  SeparatorVerticalIcon,
  Trash2Icon,
  UploadIcon,
} from "lucide-react";
import { type ReactNode, useEffect, useEffectEvent } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import { DialogFooter } from "@/ui/dialog";
import {
  DropdownMenuCheckboxItem,
  DropdownMenuItem,
  DropdownMenuSeparator,
} from "@/ui/dropdown-menu";
import { useToolbarContext } from "@/ui/editor/context/toolbar-context";
import { useEditorValue } from "@/ui/editor/editor-hooks/use-editor-value";
import { $getPageSetup, $setGuides } from "@/ui/editor/extensions/page-setup-extension";
import { $selectedTable } from "@/ui/editor/extensions/table-commands-extension";
import type { HeaderFooterEditing } from "@/ui/editor/header-footer";
import { useGridSpacings } from "@/ui/editor/page-grid";
import { PAGE_LAYOUTS, type PageView, Ruler, takesRuler, ZOOM_LIMITS } from "@/ui/editor/page-view";
import { type ReadImport, useImportFile } from "@/ui/editor/plugins/actions/import-export-plugin";
import { toggleMarkdownSource } from "@/ui/editor/plugins/actions/markdown-toggle-plugin";
import { SUPPORT_SPEECH_RECOGNITION } from "@/ui/editor/plugins/actions/speech-to-text-plugin";
import { type Brand, useHeaderFooterGroups } from "@/ui/editor/plugins/ribbon/header-footer-groups";
import { useHomeGroups } from "@/ui/editor/plugins/ribbon/home-groups";
import { type HostInsertActions, useInsertGroups } from "@/ui/editor/plugins/ribbon/insert-groups";
import { useLayoutGroups } from "@/ui/editor/plugins/ribbon/layout-groups";
import { useObjectTab } from "@/ui/editor/plugins/ribbon/object-groups";
import { useReviewGroups } from "@/ui/editor/plugins/ribbon/review-groups";
import { useTableGroups } from "@/ui/editor/plugins/ribbon/table-groups";
import { useTrackBlockType } from "@/ui/editor/plugins/toolbar/block-format-toolbar-plugin";
import { HistoryToolbarPlugin } from "@/ui/editor/plugins/toolbar/history-toolbar-plugin";
import { useLinkShortcut } from "@/ui/editor/plugins/toolbar/link-toolbar-plugin";
import {
  type HostAction,
  shortcutOf,
  useHostActions,
} from "@/ui/editor/plugins/toolbar/toolbar-actions";
import { useFindReplace } from "@/ui/editor/plugins/use-find-replace";
import { $listSuggestions } from "@/ui/editor/suggestions/suggestion";
import type { SuggestionMode } from "@/ui/editor/suggestions/suggestions-extension";
import {
  type EditorSuggestions,
  IfSuggestions,
  ShowResolvedItem,
  ShowSuggestionsItem,
  SuggestionModeMenu,
} from "@/ui/editor/suggestions/suggestions-plugin";
import { ReplaceBar } from "@/ui/find-bar";
import { numberFormat } from "@/ui/lib/intl";
import {
  type PageMenus,
  Ribbon,
  RibbonButton,
  RibbonChoices,
  RibbonMenu,
  RibbonSubmenu,
} from "@/ui/ribbon";
import { RibbonIcon } from "@/ui/ribbon-icons";

/** How the document is laid out, and where it can be edited, its Markdown
 *  source. Markdown has no way to write a suggestion, so it is closed while
 *  the document holds any. */
const LayoutSubmenu = ({ view, toggleSource }: { view: PageView; toggleSource?: () => void }) => {
  const { t } = useTranslation("editor");
  const [editor] = useLexicalComposerContext();
  const suggested = editor.getEditorState().read($listSuggestions).length > 0;
  const choices = [
    ...PAGE_LAYOUTS.map((layout) => ({
      id: layout,
      label: t(`view.${layout}`),
      icon: <RibbonIcon name={layout} />,
      active: !view.source && view.layout === layout,
      run: () => {
        if (view.source) toggleSource?.();
        view.setLayout(layout);
      },
    })),
    ...(toggleSource
      ? [
          {
            id: "markdown",
            label: t("menus.markdownSource"),
            icon: <RibbonIcon name="markdown" />,
            active: view.source,
            disabled: suggested,
            run: toggleSource,
          },
        ]
      : []),
  ];
  const now = choices.find(({ active }) => active);
  return (
    <RibbonSubmenu
      icon={now?.icon ?? <RibbonIcon name="page" />}
      label={t("view.layout")}
      value={now?.label}
    >
      <RibbonChoices choices={choices} />
    </RibbonSubmenu>
  );
};

/** A square ruled into `cells` across, or left empty. */
const GridIcon = ({ cells = 1 }: { cells?: number }) => (
  <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" aria-hidden className="size-4">
    <path
      d={[
        "M1.5 1.5h13v13h-13z",
        ...Array.from({ length: cells - 1 }, (_, index) => {
          const at = 1.5 + ((index + 1) * 13) / cells;
          return `M${at} 1.5v13M1.5 ${at}h13`;
        }),
      ].join("")}
    />
  </svg>
);

/** The grid on the pages: how far apart its lines are, and whether pictures
 *  and shapes snap to it. */
const GridSubmenu = ({ view }: { view: PageView }) => {
  const { t } = useTranslation("editor");
  const spacings = useGridSpacings();
  const icon = (index: number) => <GridIcon cells={spacings.length + 1 - index} />;
  const choices = [
    {
      id: "none",
      label: t("view.noGrid"),
      icon: <GridIcon />,
      active: view.grid === null,
      run: () => view.show({ grid: null }),
    },
    ...spacings.map(({ label }, index) => ({
      id: String(index),
      label,
      icon: icon(index),
      active: view.grid === index,
      run: () => view.show({ grid: index }),
    })),
  ];
  return (
    <RibbonSubmenu
      icon={icon(view.grid ?? 1)}
      label={t("view.grid")}
      value={choices.find(({ active }) => active)?.label}
    >
      <RibbonChoices choices={choices} />
      <DropdownMenuSeparator />
      <DropdownMenuCheckboxItem
        checked={view.snap}
        disabled={view.grid === null}
        onCheckedChange={(snap) => view.show({ snap })}
      >
        {t("view.snapToGrid")}
      </DropdownMenuCheckboxItem>
    </RibbonSubmenu>
  );
};

/** The guides pulled out of the rulers: whether they show, and clearing those
 *  on the page the caret is on. */
const GuidesSubmenu = ({ view, headers }: { view: PageView; headers: HeaderFooterEditing }) => {
  const { t } = useTranslation("editor");
  const { guides } = view.setup;
  return (
    <RibbonSubmenu icon={<SeparatorVerticalIcon className="size-4" />} label={t("view.guides")}>
      <DropdownMenuCheckboxItem
        checked={view.guides}
        onCheckedChange={(shown) => view.show({ guides: shown })}
      >
        {t("view.showGuides")}
      </DropdownMenuCheckboxItem>
      {headers.enabled ? (
        <DropdownMenuItem
          disabled={!guides.length}
          onSelect={() => {
            const page = headers.caretPage();
            headers.onPages(() =>
              $setGuides($getPageSetup().guides.filter((guide) => guide.page !== page))
            );
          }}
        >
          {t("view.clearGuides")}
        </DropdownMenuItem>
      ) : null}
    </RibbonSubmenu>
  );
};

/** A row that makes the page smaller and larger, the menu staying open. */
const ZoomRow = ({ view }: { view: PageView }) => {
  const { t, i18n } = useTranslation("editor");
  const percent = numberFormat(i18n.resolvedLanguage ?? i18n.language, { style: "percent" });
  const set = (zoom: number) => view.show({ zoom: Number(zoom.toFixed(2)) });
  const entry = (label: string, zoom: number, shown: ReactNode, disabled = false) => (
    <DropdownMenuItem
      aria-label={label}
      title={label}
      disabled={disabled}
      className="justify-center tabular-nums"
      onSelect={(event) => {
        event.preventDefault();
        set(zoom);
      }}
    >
      {shown}
    </DropdownMenuItem>
  );
  // To the next ten percent, from whatever the page's width made it.
  const step = (by: 1 | -1) => (Math.round(view.scale * 10) + by) / 10;
  const [least, most] = ZOOM_LIMITS;
  return (
    <div role="group" aria-label={t("view.zoom")} className="flex items-center text-sm">
      <span className="mr-auto px-2">{t("view.zoom")}</span>
      {entry(t("view.zoomOut"), step(-1), <Minus />, step(-1) < least)}
      {entry(t("view.actualSize"), 1, <span className="w-10">{percent.format(view.scale)}</span>)}
      {entry(t("view.zoomIn"), step(1), <Plus />, step(1) > most)}
    </div>
  );
};

const ViewEntries = ({
  view,
  headers,
  page,
  toggleSource,
  showsSuggestions,
}: {
  view: PageView;
  headers: HeaderFooterEditing;
  page?: PageMenus;
  toggleSource?: () => void;
  showsSuggestions: boolean;
}) => {
  const { t } = useTranslation("editor");
  return (
    <>
      <LayoutSubmenu view={view} toggleSource={toggleSource} />
      <DropdownMenuSeparator />
      {takesRuler(view) ? (
        <DropdownMenuCheckboxItem
          checked={view.ruler}
          onCheckedChange={(ruler) => view.show({ ruler })}
        >
          <RulerIcon className="size-4" />
          {t("view.ruler")}
        </DropdownMenuCheckboxItem>
      ) : null}
      {view.layout === "page" ? (
        <>
          <GridSubmenu view={view} />
          <GuidesSubmenu view={view} headers={headers} />
        </>
      ) : null}
      {view.narrow || view.source || !headers.enabled ? null : (
        <DropdownMenuCheckboxItem
          checked={view.snapObjects}
          onCheckedChange={(snapObjects) => view.show({ snapObjects })}
        >
          <MagnetIcon className="size-4" />
          {t("view.snapToObjects")}
        </DropdownMenuCheckboxItem>
      )}
      <DropdownMenuCheckboxItem
        checked={view.gridlines}
        onCheckedChange={(gridlines) => view.show({ gridlines })}
      >
        <Grid3x3Icon className="size-4" />
        {t("view.gridlines")}
      </DropdownMenuCheckboxItem>
      {page?.show}
      {showsSuggestions ? (
        <>
          <IfSuggestions>
            <ShowSuggestionsItem />
          </IfSuggestions>
          <ShowResolvedItem />
        </>
      ) : null}
      <DropdownMenuSeparator />
      <ZoomRow view={view} />
      <DropdownMenuItem onSelect={() => view.show({ zoom: "width" })}>
        <RibbonIcon name="fitPage" />
        {t("view.pageWidth")}
      </DropdownMenuItem>
      {page?.view ? <DropdownMenuSeparator /> : null}
      {page?.view}
    </>
  );
};

/** What the host's writing help does: each on the words selected, or where
 *  the caret is. */
const AiCommands = ({ actions }: { actions: readonly HostAction[] }) => {
  const { t } = useTranslation("editor");
  const { activeEditor } = useToolbarContext();
  const selected = useEditorValue(activeEditor, () => {
    const selection = $getSelection();
    return $isRangeSelection(selection) && !selection.isCollapsed();
  });
  return useHostActions(actions).map(({ id, icon, label, title, choices, run }, index) => {
    const waits = Boolean(actions[index].onSelection) && !selected;
    const command = {
      icon,
      label,
      title: waits ? t("writing.selectFirst", { title }) : title,
      disabled: waits,
    };
    return choices ? (
      <RibbonMenu key={id} {...command} contentClassName="max-h-80">
        <RibbonChoices choices={choices} />
      </RibbonMenu>
    ) : (
      <RibbonButton key={id} {...command} onClick={run} />
    );
  });
};

/** Puts the document's own file in, and empties it. */
const FileEntries = ({ readImport }: { readImport?: ReadImport }) => {
  const { t } = useTranslation(["editor", "ui"]);
  const [editor] = useLexicalComposerContext();
  const { showModal } = useToolbarContext();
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
    <>
      <DropdownMenuItem onSelect={useImportFile(readImport)}>
        <UploadIcon />
        {t("menus.import")}
      </DropdownMenuItem>
      <DropdownMenuItem onSelect={clearDocument}>
        <Trash2Icon />
        {t("menus.clearDocument")}
      </DropdownMenuItem>
    </>
  );
};

/**
 * A document's ribbon, laid out as Word's is: File and View, then Home,
 * Insert, Design, Layout and Tools, and a table's own two tabs while the caret
 * is in one.
 *
 * What a mode closes, its tabs leave out: suggesting carries words and how
 * they and their paragraphs look, and viewing changes nothing.
 */
export function DocumentRibbon({
  mode,
  readOnly,
  view,
  headers,
  brand,
  fileName,
  sheet,
  surface,
  inserts,
  aiActions,
  setIsLinkEditMode,
  page,
  readImport,
  transformers,
  suggestions,
  dictating,
  onDictatingChange,
}: {
  mode: SuggestionMode;
  readOnly: boolean;
  view: PageView;
  headers: HeaderFooterEditing;
  brand?: Brand;
  fileName?: string;
  /** The page under the ribbon, which the ruler measures. */
  sheet: HTMLElement | null;
  /** The text, which Alt+F10 leaves for the ribbon and Escape returns to. */
  surface: HTMLElement | null;
  inserts: HostInsertActions;
  /** The host's writing help, where it has any. */
  aiActions: readonly HostAction[];
  setIsLinkEditMode: (value: boolean) => void;
  page?: PageMenus;
  readImport?: ReadImport;
  transformers: Transformer[];
  /** Who suggests here, where this document can be suggested in. */
  suggestions: EditorSuggestions | null;
  dictating: boolean;
  onDictatingChange: (dictating: boolean) => void;
}) {
  const { t } = useTranslation(["editor", "ui"]);
  const [editor] = useLexicalComposerContext();
  const { activeEditor } = useToolbarContext();
  const writing = !readOnly && mode !== "viewing";
  // What changes the document's structure, which its Markdown source has none
  // of.
  const editing = !readOnly && mode === "editing";
  const laidOut = editing && !view.source;
  const inTable = useEditorValue(editor, () => $selectedTable() !== null);
  const find = useFindReplace();
  // Lexical focuses the page by putting the caret in it, which a selected
  // picture, shape or embed has none of.
  const focusText = () =>
    activeEditor.focus(() => activeEditor.getRootElement()?.focus({ preventScroll: true }));
  useTrackBlockType();
  useLinkShortcut(setIsLinkEditMode, laidOut);

  const home = useHomeGroups(!editing, inserts.pictures);
  const insert = useInsertGroups(
    inserts,
    setIsLinkEditMode,
    !editing,
    { headers, brand, fileName },
    suggestions !== null
  );
  const layout = useLayoutGroups(view);
  const review = useReviewGroups();
  const table = useTableGroups();
  const object = useObjectTab(view.layout === "page");
  const headerFooter = useHeaderFooterGroups(headers);

  // Ctrl+F, and Word's Ctrl+H. A Mac's Ctrl+H deletes backwards, and its
  // Cmd+H hides the app.
  const onKey = useEffectEvent((event: KeyboardEvent) => {
    const key = event.key.toLowerCase();
    const mod = IS_APPLE ? event.metaKey : event.ctrlKey;
    if (!mod || event.altKey || event.shiftKey) return false;
    if (key !== "f" && !(key === "h" && !IS_APPLE)) return false;
    event.preventDefault();
    if (key === "h" && writing) find.setReplacing(true);
    find.ask();
    return true;
  });
  useEffect(
    () => editor.registerCommand(KEY_DOWN_COMMAND, (event) => onKey(event), COMMAND_PRIORITY_LOW),
    [editor]
  );

  const replace = (
    <RibbonButton
      icon={<RibbonIcon name="find" />}
      label={t("menus.findReplace")}
      title={`${t("menus.findReplace")}${IS_APPLE ? "" : ` (${shortcutOf("H")})`}`}
      onClick={() => {
        find.setReplacing(true);
        find.ask();
      }}
    />
  );

  return (
    <>
      <Ribbon
        surface={surface}
        returnFocus={focusText}
        find={find}
        slim={!writing}
        menus={{
          file: [
            page?.file,
            laidOut && page?.file && <DropdownMenuSeparator key="separator" />,
            laidOut && <FileEntries key="own" readImport={readImport} />,
          ],
          view: (
            <ViewEntries
              view={view}
              headers={headers}
              page={page}
              toggleSource={editing ? () => toggleMarkdownSource(editor, transformers) : undefined}
              showsSuggestions={suggestions !== null && readOnly}
            />
          ),
        }}
        tabs={[
          { id: "home", label: t("ribbon.home"), groups: writing && !view.source ? home : [] },
          {
            id: "insert",
            label: t("ribbon.insert"),
            groups: writing && !view.source ? insert : [],
          },
          {
            id: "design",
            label: t("ribbon.design"),
            groups: editing ? (page?.design ?? []) : [],
          },
          { id: "layout", label: t("ribbon.layout"), groups: laidOut ? layout : [] },
          {
            id: "review",
            label: t("ribbon.review"),
            groups: suggestions && !readOnly && !view.source ? review : [],
          },
          {
            id: "tools",
            label: t("ribbon.tools"),
            groups: [
              editing &&
                SUPPORT_SPEECH_RECOGNITION && {
                  id: "voice",
                  label: t("ribbon.voice"),
                  node: (
                    <RibbonButton
                      icon={<RibbonIcon name="dictate" />}
                      label={t("menus.dictate")}
                      pressed={dictating}
                      onClick={() => onDictatingChange(!dictating)}
                    />
                  ),
                },
              writing && { id: "find", label: t("ribbon.editing"), node: replace },
              (Boolean(page?.ai) || (laidOut && aiActions.length > 0)) && {
                id: "ai",
                label: t("ribbon.ai"),
                node: (
                  <>
                    {page?.ai}
                    {laidOut ? <AiCommands actions={aiActions} /> : null}
                  </>
                ),
              },
            ],
          },
          {
            id: "headerFooter",
            label: t("ribbon.headerFooter"),
            contextual: true,
            groups: headers.edited ? headerFooter : [],
          },
          {
            id: "object",
            label: object?.label ?? "",
            contextual: true,
            groups: laidOut ? (object?.groups ?? []) : [],
          },
          {
            id: "tableDesign",
            label: t("ribbon.tableDesign"),
            contextual: true,
            groups: laidOut && inTable ? table.design : [],
          },
          {
            id: "tableLayout",
            label: t("ribbon.tableLayout"),
            contextual: true,
            groups: laidOut && inTable ? table.layout : [],
          },
        ]}
        end={
          <>
            {writing ? <HistoryToolbarPlugin /> : null}
            {dictating ? (
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() => onDictatingChange(false)}
              >
                <MicIcon />
                {t("menus.stopDictating")}
              </Button>
            ) : null}
            {suggestions && !readOnly ? (
              <SuggestionModeMenu onChange={suggestions.onModeChange} />
            ) : null}
            {page?.end}
          </>
        }
      />
      {writing ? <ReplaceBar find={find} onLeave={focusText} /> : null}
      {view.ruler && takesRuler(view) ? (
        <Ruler view={view} sheet={sheet} headers={headers} />
      ) : null}
    </>
  );
}
