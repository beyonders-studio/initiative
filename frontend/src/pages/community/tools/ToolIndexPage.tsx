/**
 * THE index page a tool's entities are browsed from — one initiative's shelf of
 * projects, files, wikis or dashboards.
 *
 * Each of those pages carried its own copy of the same thing: the view toggle,
 * the filter panel, the create button and its dialog, the loading, error,
 * narrowed and empty states, the card grid, and bulk selection. What a tool
 * actually contributes is narrow — which list it reads, what a row looks like,
 * the handful of keys it spells its own way, and the few things only some
 * tools do (a dialog of their own, files dropped on the list, a table, an order
 * of the reader's own) — and that is what {@link TOOL_INDEX} carries. It is a
 * `Record<Tool, …>`, so a new tool cannot arrive without saying either how it
 * lists or what it does instead.
 *
 * Everything else is derived rather than declared per tool, the way
 * `lib/tools.ts` asks: the views read the registry's view specs, the import
 * action its exportable set, the marketplace button its listing kinds, the
 * bulk actions its hooks, and the field ids and routes come from the tool's own
 * spelling rules.
 */

import { arrayMove } from "@dnd-kit/sortable";
import type { UseQueryResult } from "@tanstack/react-query";
import { Link, useRouter, useSearch } from "@tanstack/react-router";
import type { SortingState } from "@tanstack/react-table";
import type { FlatNamespace } from "i18next";
import { FileSpreadsheet, FolderPlus, LayoutGrid, List, Plus, Tags } from "lucide-react";
import {
  type ComponentType,
  type ReactNode,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useTranslation } from "react-i18next";

import {
  type FilterCondition,
  type FilterGroup,
  type FolderRead,
  type PropertySummary,
  type TagSummary,
  Tool,
} from "@/api/generated/initiativeAPI.schemas";
import { invalidate, q } from "@/api/query-keys";
import { type PageBulkAction, useBulkAccess } from "@/components/access/BulkAccessSection";
import type { BulkAccessItem } from "@/components/access/BulkEditAccessDialog";
import { ImportWizard } from "@/components/imports/ImportWizard";
import { ToolImportAction, useToolImportAction } from "@/components/imports/ToolImportAction";
import { useRegisterPrimaryCreateAction } from "@/components/navigation/CreateActionContext";
import { UnreadDot } from "@/components/notifications/UnreadDot";
import { TagBadgeList } from "@/components/tags/TagBadge";
import { BookmarkButton } from "@/components/tools/BookmarkButton";
import {
  BrowseMarketplaceButton,
  BrowseMarketplaceMenuItem,
} from "@/components/tools/BrowseMarketplaceButton";
import { CreateToolDialog } from "@/components/tools/CreateToolDialog";
import { ContactCard, ContactMark } from "@/components/tools/contacts/ContactCard";
import { ContactContextMenu } from "@/components/tools/contacts/ContactMenu";
import { CreateContactDialog } from "@/components/tools/contacts/CreateContactDialog";
import { CreateFileDialog } from "@/components/tools/files/CreateFileDialog";
import { useAddToCollection } from "@/components/tools/files/collections/AddToCollectionButton";
import { CollectionFilterField } from "@/components/tools/files/collections/CollectionFilterField";
import { useFileColumns } from "@/components/tools/files/fileColumns";
import { UploadProgress } from "@/components/tools/files/UploadProgress";
import { RowFolderPath } from "@/components/tools/folders/FolderPath";
import { useMoveToFolder } from "@/components/tools/folders/MoveToFolderButton";
import { useMoveItems } from "@/components/tools/folders/MoveToFolderDialog";
import { PinButton } from "@/components/tools/PinButton";
import {
  readToolListFilters,
  SearchTagFields,
  ToolFilterFields,
  type ToolListFilters,
  toolListFilterText,
  toolListParams,
} from "@/components/tools/ToolFilterFields";
import { ToolFilterPanel } from "@/components/tools/ToolFilterPanel";
import { ToolItemContextMenu } from "@/components/tools/ToolItemMenu";
import { ToolListMenuItems, ToolListToolbar } from "@/components/tools/ToolListToolbar";
import { ToolViewFilter } from "@/components/tools/ToolViewFilter";
import { TOOL_HOOKS } from "@/hooks/toolHooks";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useCollectionUploader } from "@/hooks/useCollectionUploader";
import { useCommunityPlugins } from "@/hooks/useCommunityPlugins";
import { useCreateFromSearchParam } from "@/hooks/useCreateFromSearchParam";
import { useGridSelection } from "@/hooks/useGridSelection";
import { useToolCreateAccess } from "@/hooks/useInitiativeAccess";
import {
  deviceJSON,
  LIST,
  type ListViewSpec,
  NO_PART_VIEW,
  useListView,
  viewKey,
} from "@/hooks/useListView";
import { useReorderProjects } from "@/hooks/useProjects";
import { useKnownTagIds } from "@/hooks/useTags";
import { useTagTreeSelection } from "@/hooks/useTagTreeSelection";
import { useToolCounts } from "@/hooks/useToolCounts";
import { useReorderTool } from "@/hooks/useToolOrder";
import { useUnreadTree } from "@/hooks/useUnreadTree";
import { useCommunityPath } from "@/lib/communityUrl";
import { sortParam } from "@/lib/filters/listParams";
import { FOLDER_ICON } from "@/lib/folders";
import { everyCan } from "@/lib/permissions";
import {
  type InstalledTool,
  selectInstalledTools,
  sortsToolRows,
  type ToolRow,
  type ToolTable,
  toolOfKind,
  toolPluginRowRoute,
  toolText,
} from "@/lib/toolPlugins";
import {
  isBuiltInTool,
  isToolView,
  TOOL_ICONS,
  type ToolView,
  type ToolViewParams,
  toolCamelPlural,
  toolDetailRoute,
  toolListingKind,
  toolRouteSegment,
  toolViewParams,
  toolViews,
} from "@/lib/tools";
import type { UploadBatch } from "@/lib/uploadQueue";
import { useContactColumns } from "@/pages/community/tools/contacts/contactColumns";
import { DashboardCard } from "@/pages/community/tools/dashboards/DashboardCard";
import { FileCard } from "@/pages/community/tools/files/FileCard";
import {
  DraggableItem,
  DraggableTableRow,
  FolderDragArea,
  FolderDropPanel,
} from "@/pages/community/tools/folders/FolderDragArea";
import { FolderTrail, FolderTreeView } from "@/pages/community/tools/folders/FolderTreeView";
import { useFolderActions } from "@/pages/community/tools/folders/useFolderActions";
import { useOpenFolder } from "@/pages/community/tools/folders/useOpenFolder";
import { FormCard } from "@/pages/community/tools/forms/FormCard";
import { CreateProjectDialog } from "@/pages/community/tools/projects/CreateProjectDialog";
import { ProjectCard } from "@/pages/community/tools/projects/ProjectCard";
import { useProjectColumns } from "@/pages/community/tools/projects/projectColumns";
import { useToolLists } from "@/pages/community/tools/toolPlugins/ItemRows";
import { pluginIndexEntry } from "@/pages/community/tools/toolPlugins/pluginIndexEntry";
import { RowContextMenu } from "@/pages/community/tools/toolPlugins/RowActions";
import { ToolRows } from "@/pages/community/tools/toolPlugins/ToolRows";
import { WikiCard } from "@/pages/community/tools/wikis/WikiCard";
import type { DialogProps } from "@/types/dialog";
import type { TranslateFn } from "@/types/i18n";
import { Button } from "@/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/ui/card";
import { ContextMenuArea, ContextMenuContent } from "@/ui/context-menu";
import type { DataTableRowWrapperProps } from "@/ui/data-table";
import {
  DropdownMenuCheckboxItem,
  DropdownMenuItem,
  DropdownMenuSeparator,
} from "@/ui/dropdown-menu";
import { DropOverlay } from "@/ui/file-drop";
import type { AppColumnDef } from "@/ui/lib/table";
import { useDebouncedValue } from "@/ui/lib/useDebouncedValue";
import { type DroppedFile, useFileDrop } from "@/ui/lib/useFileDrop";
import { CardGridSkeleton, SkeletonRegion } from "@/ui/page-skeletons";
import { PaginationBar } from "@/ui/pagination-bar";
import { StatusMessage } from "@/ui/status-message";

import { SelectableGridItem } from "./SelectableGridItem";
import { TagBrowseLayout } from "./TagBrowseLayout";
import { SortableCards, ToolIndexDragHandle } from "./ToolIndexSortable";
import { TABLE_SORT_FIELDS, ToolIndexTable, toolTableStorageKey } from "./ToolIndexTable";

// ---------------------------------------------------------------------------
// What a tool contributes
// ---------------------------------------------------------------------------

/**
 * One row, as the shared page needs it: enough to key it, label it, select it
 * and share it — plus the card its own tool drew for it.
 *
 * Drawing happens inside the tool's list hook, where the row's real type is
 * known, so no tool's schema has to travel through this file.
 */
export type ToolIndexRow = BulkAccessItem & {
  name: string;
  updated_at: string;
  /** Drawn on the row in the list view; every listed tool's rows carry them. */
  tags?: TagSummary[];
  /** The initiative's properties, as the table's property columns read them. */
  properties?: PropertySummary[];
  /** The folder it is in, for a tool with folders. */
  folder_id?: number | null;
  card: ReactNode;
  /** What the row is, in front of its name where the tool's icon would be: a
   *  contact's person or organization. */
  mark?: ReactNode;
};

type ToolIndexLayout = "grid" | "list";
const isLayout = (value: unknown): value is ToolIndexLayout => value === "grid" || value === "list";

/** How the shared page has narrowed the list, handed to the tool's list hook. */
export type ToolIndexFilters = {
  /**
   * The tool's filter fields, as its list endpoint takes them: the search
   * after a beat's pause, so a keystroke is not a request, and nothing for a
   * field left empty. `untagged` only for a tool whose entry says it has it.
   */
  list: Omit<ReturnType<typeof toolListParams>, "conditions"> & {
    conditions?: (FilterCondition | FilterGroup)[];
    untagged?: true;
    /** The folder the list is open on, in an initiative's own list. */
    folder_id?: number;
    unfiled?: true;
  };
  /** What the view being shown asks the list for (`toolViewParams`). */
  view: ToolViewParams;
  /** The order the reader picked in a tool's table; none for the others. */
  sort: string | undefined;
  /** The page and its size, for a tool whose list is paged. */
  page: number;
  pageSize: number;
};

/** What a tool's list hook hands back. */
export type ToolIndexList = {
  rows: ToolIndexRow[];
  isLoading: boolean;
  isError: boolean;
  refetch: () => void;
  /** The rows are the previous request's, shown while this one loads. */
  isPlaceholderData: boolean;
  /** Rows the server holds for this archive state — what the pager counts. */
  totalCount: number;
  hasNext: boolean;
};

/** Everything one tool adds to the shared page. */
export type ToolIndexEntry = {
  /** Reads this tool's list and draws its cards; null reads the community's own. */
  useList: (initiativeId: number | null, filters: ToolIndexFilters) => ToolIndexList;
  /**
   * The keys this tool spells its own way — the page's and its create
   * dialog's. Kept per tool rather than folded into one generic string: "No
   * dashboards match your filters" is written in four locales already, and
   * a shared wording would be a fifth thing to translate that says less.
   * They are in the tool's own namespace, `toolCamelPlural(tool)`.
   */
  text: {
    /** Title of the create button, the bottom-nav action, and the dialog. */
    create: string;
    /** The line under the shared create dialog's title. */
    createDescription?: string;
    noMatches: string;
    emptyTitle: string;
    emptyBody: string;
    /** The empty list's add button; `createFirst` otherwise. */
    createFirst?: string;
    /** The search box's placeholder, for a tool without filter fields of its
     *  own. */
    search?: string;
  };
  /** The tool's card draws its bookmark among controls of its own, so the list
   *  puts none on its corner. */
  cardHasBookmark?: true;
  /** The layout a reader starts on, before they pick one. Cards otherwise. */
  defaultLayout?: ToolIndexLayout;
  /** The tag tree is shown beside the list until the reader hides it. */
  opensWithTags?: true;
  /** The list opens in name order, as an address book does, rather than with
   *  the last changed first. */
  byName?: true;
  /** Cards are small tiles, several to a row, rather than three across. */
  tiles?: true;
  /** A create dialog of the tool's own, for a tool made from more than a name. */
  CreateDialog?: ComponentType<ToolIndexCreateDialogProps>;
  /** A row's right-click menu with the tool's own actions, in place of
   *  every tool's. */
  ItemMenu?: ComponentType<{ item: ToolIndexRow; to: string }>;
  /**
   * The dialog that makes the community's own rows, which a community plug-in
   * holds and which are listed with no initiative (`fixedInitiativeId` null),
   * for a tool made from more than a name. It is handed no initiative. Without
   * one the community's rows are named like any other.
   */
  community?: { CreateDialog: ComponentType<Omit<ToolIndexCreateDialogProps, "initiativeId">> };
  /** Files and folders dropped anywhere on the list open the create dialog
   *  holding them, which sends many up in a queue the list shows; `label` is
   *  the overlay's key in the tool's namespace. */
  fileDrop?: { label: string };
  /** Rows come in from a spreadsheet too, through the import wizard's CSV
   *  step, here and in the community's own list; `label` is the menu entry's
   *  key in the tool's namespace. */
  csvImport?: { label: string };
  /** The list layout as a sortable table, with these columns after the shared
   *  ones. Without it the list layout is one line a row. */
  table?: { useColumns: () => AppColumnDef<ToolIndexRow>[] };
  /** The list can be narrowed to rows with no tag, which the tag tree offers. */
  untagged?: true;
  /** A filter of the tool's own, beside its filter fields. */
  FilterField?: ComponentType<{
    value: ToolListFilters;
    onChange: (next: ToolListFilters) => void;
    initiativeId: number;
  }>;
  /** The tool's own bulk actions, before the shared ones. */
  useBulkActions?: (
    initiativeId: number | null,
    rows: ToolIndexRow[],
    onDone: () => void
  ) => (PageBulkAction | null)[];
  /**
   * The reader keeps an order of their own, which is the list's order until
   * they pick one in the table, and drag the cards to change it. The mutation
   * is handed the ids of the rows the list starts with, in their new order;
   * the rest keep their place after them.
   */
  reorder?: {
    useReorder: () => { mutate: (orderedIds: number[], options?: ReorderOptions) => void };
  };
  /** A tool plug-in's tool: its rows drawn in the lists its table declares,
   *  each picked as a layout is, and opened at its own route. Its words are
   *  the `plugins` namespace's, read with the name of one of its rows. */
  laidOut?: { tool: InstalledTool; table: ToolTable };
};

/** What the page asks of a reorder it sends. */
type ReorderOptions = { onError?: () => void };

/** Nothing dropped on the list. */
const NO_FILES: DroppedFile[] = [];

/** The hook a tool without an order of its own calls in its place. */
const useNoReorder = () => null;

/** The hook a tool without bulk actions of its own calls in its place. */
const useNoBulkActions = () => [];

/** What a tool's own create dialog is handed. */
export type ToolIndexCreateDialogProps = DialogProps & {
  initiativeId: number;
  onSuccess: (created: { id: number }) => void;
  /** Files dropped on the list; the dialog opens holding them. */
  initialFiles: DroppedFile[];
  /** The list's upload queue, for a tool that takes a drop. */
  queue?: (batch: UploadBatch) => void;
  /** The folder the list is open on, which the new row goes in. */
  folder?: FolderRead | null;
};

/** A tool that is not browsed as a grid of cards, and what it is instead. */
type ToolIndexOwnPage = { ownPage: string };

const isOwnPage = (entry: ToolIndexEntry | ToolIndexOwnPage): entry is ToolIndexOwnPage =>
  "ownPage" in entry;

/** This page's entry for a tool, or null when the tool has a page of its own. */
export const toolIndexEntry = (tool: Tool): ToolIndexEntry | null => {
  const entry = TOOL_INDEX[tool];
  return isOwnPage(entry) ? null : entry;
};

// ---------------------------------------------------------------------------
// Each tool's list
// ---------------------------------------------------------------------------

/** What the shared page asks every tool's list for. */
type ToolIndexParams = ToolIndexFilters["list"] & {
  sort?: string;
  initiative_id?: number;
  /** The community's own rows, for a tool that has them. */
  scope?: "community";
  page: number;
  page_size: number;
  /** What each card shows of what is inside it, read with the page. */
  include_preview?: true;
};

/** A row of any listed tool, before its card is drawn. */
type ToolIndexItem = Omit<ToolIndexRow, "card">;

/**
 * A tool's list hook, from its `TOOL_HOOKS` list and how one of its rows is
 * drawn as a card. `extra` is what the tool asks its list for beyond the
 * shared narrowing, and `drawMark` what goes in front of a row's name.
 */
const makeRows =
  <TItem extends ToolIndexItem>(
    useList: (
      params: ToolIndexParams
    ) => UseQueryResult<{ items: TItem[]; total_count: number; has_next: boolean }>,
    drawCard: (item: TItem) => ReactNode,
    extra?: Pick<ToolIndexParams, "include_preview">,
    drawMark?: (item: TItem) => ReactNode
  ) =>
  (initiativeId: number | null, filters: ToolIndexFilters): ToolIndexList => {
    const query = useList({
      ...filters.list,
      ...(initiativeId === null
        ? { scope: "community" as const }
        : { initiative_id: initiativeId }),
      ...filters.view,
      sort: filters.sort,
      page: filters.page,
      page_size: filters.pageSize,
      ...extra,
    });

    const rows = useMemo(
      () =>
        (query.data?.items ?? []).map((item) => ({
          ...item,
          card: drawCard(item),
          mark: drawMark?.(item),
        })),
      [query.data]
    );

    return {
      rows,
      isLoading: query.isLoading,
      isError: query.isError,
      refetch: query.refetch,
      isPlaceholderData: query.isPlaceholderData,
      totalCount: query.data?.total_count ?? 0,
      hasNext: query.data?.has_next ?? false,
    };
  };

const WITH_PREVIEW = { include_preview: true } as const;

// ---------------------------------------------------------------------------
// The table
// ---------------------------------------------------------------------------

/**
 * Every tool, and how one initiative's entities of it are browsed. A tool with
 * a page of its own names it here rather than being left out, so a new tool has
 * to state which of the two it is.
 */
const TOOL_INDEX: Record<Tool, ToolIndexEntry | ToolIndexOwnPage> = {
  [Tool.calendar]: { ownPage: "CalendarsPage — a month grid, not a shelf of cards" },
  [Tool.post]: { ownPage: "PostsPage — a virtualized feed with a timeline rail" },

  [Tool.project]: {
    useList: makeRows(TOOL_HOOKS[Tool.project].useList, (project) => (
      <ProjectCard project={project} />
    )),
    text: {
      create: "addProject",
      noMatches: "noMatchingProjects",
      emptyTitle: "noProjects",
      emptyBody: "noProjectsDescription",
    },
    // Made from a template, with dates and an icon, not just a name.
    CreateDialog: CreateProjectDialog,
    // The rows are projects, which is what these columns read.
    table: { useColumns: useProjectColumns as unknown as () => AppColumnDef<ToolIndexRow>[] },
    reorder: { useReorder: useReorderProjects },
    // Beside its pin and its drag handle.
    cardHasBookmark: true,
  },

  [Tool.file]: {
    useList: makeRows(TOOL_HOOKS[Tool.file].useList, (file) => <FileCard file={file} />),
    text: {
      create: "newFile",
      noMatches: "filters.noMatchingFiles",
      emptyTitle: "noFiles",
      emptyBody: "noFilesDescription",
    },
    opensWithTags: true,
    tiles: true,
    // Made from a type, an upload, a link or a template, not just a name.
    CreateDialog: CreateFileDialog,
    fileDrop: { label: "dropToUpload" },
    // The rows are files, which is what these columns read.
    table: { useColumns: useFileColumns as unknown as () => AppColumnDef<ToolIndexRow>[] },
    reorder: { useReorder: () => useReorderTool(Tool.file) },
    untagged: true,
    FilterField: CollectionFilterField,
    useBulkActions: (initiativeId, rows, onDone) => [
      useAddToCollection({ initiativeId, fileIds: rows.map((row) => row.id), onDone }),
    ],
  },

  [Tool.dashboard]: {
    useList: makeRows(
      TOOL_HOOKS[Tool.dashboard].useList,
      (dashboard) => <DashboardCard dashboard={dashboard} />,
      WITH_PREVIEW
    ),
    text: {
      create: "createDashboard",
      createDescription: "noDashboardsDescription",
      noMatches: "filters.noMatchingDashboards",
      emptyTitle: "noDashboards",
      emptyBody: "noDashboardsDescription",
    },
    reorder: { useReorder: () => useReorderTool(Tool.dashboard) },
  },

  [Tool.contact]: {
    useList: makeRows(
      TOOL_HOOKS[Tool.contact].useList,
      (contact) => <ContactCard contact={contact} />,
      undefined,
      (contact) => <ContactMark contact={contact} />
    ),
    text: {
      create: "newContact",
      noMatches: "filters.noMatchingContacts",
      emptyTitle: "noContacts",
      emptyBody: "noContactsDescription",
    },
    // An address book is read as a list, by name.
    defaultLayout: "list",
    byName: true,
    // Made with how to reach them, not just a name.
    CreateDialog: CreateContactDialog,
    community: { CreateDialog: CreateContactDialog },
    ItemMenu: ContactContextMenu,
    // An address book is often kept in a spreadsheet first.
    csvImport: { label: "importCsv" },
    // The rows are contacts, which is what these columns read.
    table: { useColumns: useContactColumns as unknown as () => AppColumnDef<ToolIndexRow>[] },
    reorder: { useReorder: () => useReorderTool(Tool.contact) },
  },

  [Tool.form]: {
    useList: makeRows(TOOL_HOOKS[Tool.form].useList, (form) => <FormCard form={form} />),
    text: {
      create: "newForm",
      createDescription: "createDescription",
      noMatches: "filters.noMatchingForms",
      emptyTitle: "noForms",
      emptyBody: "noFormsDescription",
    },
    reorder: { useReorder: () => useReorderTool(Tool.form) },
  },

  [Tool.wiki]: {
    useList: makeRows(TOOL_HOOKS[Tool.wiki].useList, (wiki) => <WikiCard wiki={wiki} />),
    text: {
      create: "createWiki",
      createDescription: "createWikiDescription",
      noMatches: "filters.noMatchingWikis",
      emptyTitle: "noWikis",
      emptyBody: "noWikisDescription",
    },
    reorder: { useReorder: () => useReorderTool(Tool.wiki) },
    // A wiki opens on its first page, whose history is that page's.
    ItemMenu: ({ item, to }) => (
      <ToolItemContextMenu tool={Tool.wiki} item={item} to={to} history={null} />
    ),
  },
};

// ---------------------------------------------------------------------------
// The page
// ---------------------------------------------------------------------------

/**
 * Which view and which page of the list is showing, kept in the URL so a deep
 * link lands on them and the back button walks through the ones that were read.
 */
const useListPage = (tool: string) => {
  const router = useRouter();
  const search = useSearch({ strict: false }) as { page?: number; status?: string };

  // Read from the click handler, so the newest URL is the one written back to.
  const searchRef = useRef(search);
  searchRef.current = search;

  // Archived rows are off the live list (and templates off it too, for a tool
  // that has them), so the view is the only place they can be reached.
  const view: ToolView =
    isToolView(search.status) && toolViews(tool).includes(search.status) ? search.status : "active";

  const [page, setPageState] = useState(() => search.page ?? 1);
  const [pageSize, setPageSize] = useState(20);

  // The cursor lives in the URL as well as in state, so a history move (Back
  // out of the archive, say) carries the list with it.
  useEffect(() => {
    const urlPage = search.page ?? 1;
    setPageState((prev) => (prev === urlPage ? prev : urlPage));
  }, [search.page]);

  const setPage = useCallback(
    (next: number) => {
      setPageState(next);
      void router.navigate({
        to: ".",
        search: { ...searchRef.current, page: next <= 1 ? undefined : next },
        replace: true,
      });
    },
    [router]
  );

  const setView = useCallback(
    (next: ToolView) => {
      // Pushed, not replaced: a view is somewhere the reader went, so Back
      // takes them out of it. The other view's cursor means nothing in this one.
      void router.navigate({
        to: ".",
        search: {
          ...searchRef.current,
          status: next === "active" ? undefined : next,
          page: undefined,
        },
      });
      setPageState(1);
    },
    [router]
  );

  return { view, setView, page, pageSize, setPage, setPageSize };
};

const draggableRow = (props: DataTableRowWrapperProps<ToolIndexRow>) => (
  <DraggableTableRow {...props} />
);

const NO_TAGS: number[] = [];

/** Newest first, the way a table opens until its reader picks an order. */
const NEWEST_FIRST: SortingState = [{ id: "updated_at", desc: true }];
/** A to Z, for a list read by name. */
const BY_NAME: SortingState = [{ id: "name", desc: false }];

/**
 * Where one person's view of an initiative's tool list is kept: how it is
 * drawn (cards or rows) and whether the tag tree is beside it, their filters
 * but for a typed search, and
 * the table's order and columns. What an older release kept (how each tool
 * was drawn, the same in every initiative, and the table's order and columns
 * on the device) is carried over.
 */
const toolListViewSpec = (
  tool: string,
  communityId: number,
  initiativeId: number | null,
  entry: ToolIndexEntry
): ListViewSpec<ToolListFilters> => ({
  key:
    initiativeId === null
      ? viewKey("community", toolSegment(tool))
      : viewKey("initiative", initiativeId, toolSegment(tool)),
  communityId,
  read: readToolListFilters,
  defaults: {
    filters: {},
    ...NO_PART_VIEW,
    // A reader's own order opens in that order.
    sorting: entry.reorder ? [] : entry.byName ? BY_NAME : NEWEST_FIRST,
  },
  carryOver: (_items, account) => {
    if (!isBuiltInTool(tool)) return null;
    const layout = account[`${tool}:view-mode`];
    const order = deviceJSON(toolTableStorageKey(tool, "order")) as { sorting?: unknown } | null;
    const columns = deviceJSON(toolTableStorageKey(tool, "columns"));
    if (typeof layout !== "string" && !order && !columns) return null;
    return {
      // The tags view of then is cards beside the tag tree.
      ...(typeof layout === "string"
        ? layout === "tags"
          ? { layout: "grid", tags: true }
          : { layout, tags: false }
        : {}),
      parts: {
        [LIST]: {
          ...(Array.isArray(order?.sorting) ? { sorting: order.sorting } : {}),
          ...(columns && typeof columns === "object" ? { columns } : {}),
        },
      },
    };
  },
});

/** A tool's segment in the keys a reader's views are kept by: a built-in
 *  tool's route segment, a tool plug-in's kind. */
const toolSegment = (tool: string): string => (isBuiltInTool(tool) ? toolRouteSegment(tool) : tool);

/** The list's own narrowing, as the counts endpoint takes it for the tag tree:
 *  tags aside, since the tree counts every one, unless there are folders,
 *  which the picked tags do narrow. A choice picked narrows the list as a
 *  condition, which the counts cannot tell from the list's own, so it is left
 *  out: the tree goes on counting every choice. */
const countFilters = (
  {
    tag_ids,
    ...narrowing
  }: ReturnType<typeof toolListParams> & { untagged?: true; folder_id?: number; unfiled?: true },
  withTags: boolean
) => {
  const text = toolListFilterText(narrowing);
  const set = Object.entries(withTags ? { ...text, tag_ids } : text).filter(
    ([, value]) => value != null && value !== "" && !(Array.isArray(value) && value.length === 0)
  );
  return set.length > 0 ? JSON.stringify(Object.fromEntries(set)) : undefined;
};

export type ToolIndexPageProps = {
  /** A built-in tool, or a tool plug-in's kind. */
  tool: string;
  /** The initiative this list belongs to, as the URL says. Null lists the
   *  community's own rows, for a tool whose entry has `community`. */
  fixedInitiativeId: number | null;
  /** Whether the reader may add one here. Required for the community's own
   *  rows, which no initiative's role answers for. */
  canCreate?: boolean;
};

type ToolIndexBodyProps = ToolIndexPageProps & { entry: ToolIndexEntry };

const ToolIndexBody = ({ tool, entry, fixedInitiativeId, canCreate }: ToolIndexBodyProps) => {
  const plugin = entry.laidOut;
  // Read only where the tool is a built-in one: a tool plug-in's entry says
  // what it has instead.
  const builtIn = tool as Tool;
  // The namespace and most of the keys come from the table, so the loose
  // translate signature rather than the statically-typed one.
  const ns = (plugin ? "plugins" : toolCamelPlural(builtIn)) as FlatNamespace;
  const { t: translate, i18n } = useTranslation([ns, "common", "tags"]);
  const t = translate as TranslateFn;
  // A tool plug-in's words name one of its rows.
  const named = plugin ? { name: toolText(plugin.table.name, i18n.language) } : undefined;
  const tx = (key: string) => t(key, named);
  const router = useRouter();
  const gp = useCommunityPath();
  const communityId = useActiveCommunityId();
  const unread = useUnreadTree();

  // This person's view of the list. A typed search is for this visit only.
  const viewSpec = useMemo(
    () => toolListViewSpec(tool, communityId, fixedInitiativeId, entry),
    [tool, communityId, fixedInitiativeId, entry]
  );
  const listView = useListView(viewSpec);
  const [searchText, setSearchText] = useState("");
  const filters = useMemo<ToolListFilters>(
    () => ({ ...listView.filters, ...(searchText ? { search: searchText } : {}) }),
    [listView.filters, searchText]
  );
  const { setFilters: keepFilters } = listView;
  const setFilters = useCallback(
    ({ search: typed, ...rest }: ToolListFilters) => {
      setSearchText(typed ?? "");
      keepFilters(rest);
    },
    [keepFilters]
  );
  // Closed until asked for. The filter button carries a count of what's set, so
  // a narrowed list still says so with the panel shut — and the fields no
  // longer take the top of the page before the list itself.
  const [filtersOpen, setFiltersOpen] = useState(false);
  const search = useDebouncedValue(filters.search ?? "", 300).trim();

  const { view, setView, page, pageSize, setPage, setPageSize } = useListPage(tool);
  // How the list is drawn, cards or rows, and whether the tag tree is beside
  // it: remembered per tool. The tree is counted per initiative, so the
  // community's own rows go without it.
  const layout = isLayout(listView.layout) ? listView.layout : (entry.defaultLayout ?? "grid");
  const community = fixedInitiativeId === null;
  const tagsShown = !community && (listView.tags ?? entry.opensWithTags ?? false);
  const setLayout = listView.rememberLayout;
  // Every tool listed here keeps its rows in folders of its own, but a tool
  // plug-in's, and the community's own rows are in none.
  const folderedIn = plugin ? null : fixedInitiativeId;
  const browse = useOpenFolder(builtIn, folderedIn, listView.folders ?? true);
  // A tool plug-in's lists, as its initiative laid them out: its cards are
  // drawn as every tool's, and a table it declares is its list view.
  const laid = useToolLists(plugin?.table ?? null, fixedInitiativeId ?? 0, null, {
    ...listView,
    layout: layout === "list" ? "table" : "grid",
  });
  const pluginTable = plugin && layout === "list" && laid.list?.kind === "table" ? laid.list : null;
  const tagTree = useTagTreeSelection(tagsShown, fixedInitiativeId);

  // The order a reader picks in a tool's table outlives the visit, and is the
  // list's order in every layout. A tool that keeps the reader's own order
  // opens in it: asked for no order, the server lists in that one.
  const tableState = { sorting: listView.sorting };
  const { setSorting } = listView;
  const [sorted] = tableState.sorting;
  const sortable =
    sorted &&
    (plugin
      ? sortsToolRows(plugin.table, sorted.id)
      : entry.table && TABLE_SORT_FIELDS.has(sorted.id));
  const sort = sortable
    ? sortParam([{ field: sorted.id, dir: sorted.desc ? "desc" : "asc" }])
    : undefined;

  const knownTagIds = useKnownTagIds(filters.tag_ids ?? NO_TAGS);
  // A tag picked in the tree narrows by it; with none picked, the filter
  // panel's tags still apply.
  const tagIds = tagTree.tagIds.length
    ? tagTree.tagIds
    : knownTagIds.length
      ? knownTagIds
      : undefined;
  const narrowing = {
    ...toolListParams(filters),
    search: search || undefined,
    ...(entry.untagged && tagTree.wantsUntagged ? { untagged: true as const } : {}),
  };
  // What a choice picked in the tree matches beside its tags: any of them.
  const picked: FilterCondition[] = tagTree.choiceConditions.length
    ? [
        ...(tagTree.tagIds.length
          ? [{ field: "tag_ids", op: "in_" as const, value: tagTree.tagIds }]
          : []),
        ...tagTree.choiceConditions,
      ]
    : [];
  const listFilters: ToolIndexFilters["list"] = {
    ...narrowing,
    tag_ids: picked.length ? undefined : tagIds,
    ...(picked.length
      ? { conditions: [...(narrowing.conditions ?? []), { logic: "or", conditions: picked }] }
      : {}),
    ...browse.params,
  };
  const list = entry.useList(fixedInitiativeId, {
    list: listFilters,
    view: toolViewParams(tool, view),
    sort,
    page,
    pageSize,
  });

  // How much sits in each view, whatever the filters say; and with the tag
  // tree or the folders shown, how much each holds under the list's own
  // filters, so they and the list beside them agree.
  const foldersShown = browse.folders.length > 0;
  const besideShown = tagsShown || foldersShown;
  const besideFilters = besideShown
    ? countFilters({ ...narrowing, tag_ids: tagIds, ...browse.params }, foldersShown)
    : undefined;
  const countsQuery = useToolCounts(
    builtIn,
    {
      initiative_id: fixedInitiativeId,
      ...(besideShown
        ? {
            view,
            ...(tagsShown ? { include_tags: true } : {}),
            ...(foldersShown ? { include_folders: true } : {}),
            ...(besideFilters ? { filters: besideFilters } : {}),
          }
        : {}),
    },
    // Counted across the community's initiatives, which the community's own
    // rows are not.
    { enabled: !community }
  );

  // A page past the end (its rows deleted, a link to one that is gone) has
  // nothing on it and no pager to leave by, so the list moves to its last page.
  // A failed read says nothing about where the end is, so it moves nothing.
  const lastPage = Math.max(1, Math.ceil(list.totalCount / pageSize));
  useEffect(() => {
    if (!list.isLoading && !list.isError && list.rows.length === 0 && page > lastPage) {
      setPage(lastPage);
    }
  }, [list.isLoading, list.isError, list.rows.length, page, lastPage, setPage]);

  // Canonical create answer: this initiative's server-computed create flag. An
  // explicit canCreate prop (e.g. from InitiativeDetailPage) wins, and is the
  // only answer for the community's own rows.
  const { canCreate: canCreateDerived } = useToolCreateAccess(builtIn, {
    initiativeId: fixedInitiativeId,
    enabled: !community && !plugin,
  });
  // Nothing is made into the archive: its view offers no way to create.
  const canCreateHere = (canCreate ?? (!community && canCreateDerived)) && view !== "archived";

  const {
    open: createOpen,
    setOpen: setCreateOpen,
    onOpenChange: handleCreateOpenChange,
  } = useCreateFromSearchParam();

  // Drive the app-wide bottom-nav add button for this route.
  useRegisterPrimaryCreateAction(
    canCreateHere ? { run: () => setCreateOpen(true), label: tx(entry.text.create) } : null
  );

  const selection = useGridSelection<ToolIndexRow>(list.rows);
  const useBulkActions = entry.useBulkActions ?? useNoBulkActions;
  const bulk = useBulkAccess({
    selection,
    tool,
    invalidate: () => invalidate(plugin ? q.pluginToolRows() : q.toolList(builtIn)),
    actions: [
      useMoveToFolder({
        tool: builtIn,
        initiativeId: folderedIn,
        ids: selection.selectedItems.map((row) => row.id),
        onDone: selection.exit,
        allowed: everyCan(selection.selectedItems, "edit"),
      }),
      ...useBulkActions(fixedInitiativeId, selection.selectedItems, selection.exit),
    ],
  });

  const useReorder = entry.reorder?.useReorder ?? useNoReorder;
  const reorder = useReorder();
  // The order the reader just dragged the cards into, shown until the list is
  // read again in it, or the move is refused.
  const [moved, setMoved] = useState<{ from: ToolIndexRow[]; rows: ToolIndexRow[] } | null>(null);
  const orderedRows = moved?.from === list.rows ? moved.rows : list.rows;
  const reorderRows = (orderedIds: number[]) => {
    const byId = new Map(orderedRows.map((row) => [row.id, row]));
    setMoved({ from: list.rows, rows: orderedIds.flatMap((id) => byId.get(id) ?? []) });
    reorder?.mutate(orderedIds, { onError: () => setMoved(null) });
  };
  // Another view or layout must not strand a hidden selection behind the bulk
  // actions — every change starts unselected.
  const exitSelection = selection.exit;
  useEffect(() => {
    exitSelection();
  }, [view, layout, exitSelection]);

  // An import lands in an initiative.
  const importAction = useToolImportAction({
    tool: builtIn,
    canImport: canCreateHere && !community && !plugin,
    fixedInitiativeId: fixedInitiativeId ?? undefined,
  });
  // A spreadsheet lands where the list is, the community's own included.
  const csvImport = entry.csvImport && canCreateHere ? entry.csvImport : null;
  const [csvImportOpen, setCsvImportOpen] = useState(false);

  // A file dragged in from the desktop lands wherever the cursor is, in any
  // layout, and opens the create dialog holding it. Off while a dialog is up:
  // those are portalled, and React would carry a drop on one back up to here.
  const [droppedFiles, setDroppedFiles] = useState<DroppedFile[]>(NO_FILES);
  const drop = useFileDrop(
    Boolean(entry.fileDrop) && canCreateHere && !createOpen && !selection.active,
    (files) => {
      setDroppedFiles(files);
      setCreateOpen(true);
    }
  );
  const onCreateOpenChange = (open: boolean) => {
    if (!open) setDroppedFiles(NO_FILES);
    handleCreateOpenChange(open);
  };
  const uploads = useCollectionUploader();
  const queue = entry.fileDrop ? uploads.enqueue : undefined;
  const openCreated = (created: { id: number }) => {
    void router.navigate({
      to: gp(
        plugin && fixedInitiativeId !== null
          ? toolPluginRowRoute(fixedInitiativeId, tool, created.id)
          : toolDetailRoute(builtIn, fixedInitiativeId, created.id)
      ),
    });
  };

  // Counted from the fields as set rather than from the debounced search, so
  // the badge and "Clear all" answer the keystroke instead of trailing it.
  // Each property condition counts as a filter of its own.
  const { properties = [], ...fields } = filters;
  const activeFilterCount =
    Object.values(fields).filter((value) =>
      Array.isArray(value)
        ? value.length > 0
        : typeof value === "string"
          ? value.trim()
          : value != null
    ).length + properties.length;

  // The reader's own order covers the whole list, and a drop sends the list's
  // opening rows: so only the live list, in that order, unnarrowed, on its
  // first page, and not while picking rows out of it. Unnarrowed as asked for
  // and as shown: a cleared search is still the debounced one, and its rows
  // stay on screen until the full list arrives.
  const draggable =
    reorder !== null &&
    view === "active" &&
    !sort &&
    page === 1 &&
    activeFilterCount === 0 &&
    !search &&
    !list.isPlaceholderData &&
    tagTree.selectedPaths.size === 0 &&
    browse.place === null &&
    !selection.active;

  // Rows are dragged into the folders beside them by whoever may change both.
  const movable = foldersShown && canCreateHere;
  const moveItems = useMoveItems(builtIn, folderedIn, selection.exit);
  const folderActions = useFolderActions({
    tool: builtIn,
    initiativeId: fixedInitiativeId ?? 0,
    onCreated: () => listView.setFolders(true),
    // What was in it is in the trash or in the folder it was in.
    onTrashed: (folder) => {
      if (folder.id === browse.place) browse.open(folder.parent_id);
    },
  });
  const folderProps = {
    folders: browse.folders,
    counts: countsQuery.data?.folder_counts ?? {},
    unfiledCount: countsQuery.data?.unfiled_count ?? 0,
    place: browse.place,
    onOpen: browse.open,
    items: canCreateHere ? folderActions.items : null,
  };
  const newFolder = () => folderActions.startNew(browse.folder?.id ?? null);

  const ToolIcon = plugin ? plugin.tool.icon : TOOL_ICONS[builtIn];
  const cardGrid = entry.tiles
    ? besideShown
      ? "grid grid-cols-fill-36/4 gap-4"
      : "grid grid-cols-fill-36/5 gap-4"
    : "grid grid-cols-fill-60/3 gap-4";
  // The list's own marks on a card's top corner, outside the card's link, as
  // a project card draws its own: the pin, the bookmark and the drag handle
  // (unless the card draws them itself), and the unread dot in the corner.
  const cornerSize = entry.tiles ? "sm" : "md";
  const rowRoute = (row: ToolIndexRow) =>
    plugin
      ? toolPluginRowRoute(row.initiative_id ?? 0, tool, row.id)
      : toolDetailRoute(builtIn, row.initiative_id, row.id);
  // A right click or a long press on a row: its tool's menu, and a tool
  // plug-in's with its table's actions. On a picked row, the selection's,
  // unless none of it can be done; on another, that row's own, which leaves
  // the picked set as it is.
  const rowMenu = (row: ToolIndexRow) =>
    selection.active && selection.selectedIds.has(row.id) && bulk.menu ? (
      bulk.menu
    ) : plugin ? (
      <RowContextMenu table={plugin.table} row={row as ToolIndexRow & ToolRow} to={rowRoute(row)} />
    ) : entry.ItemMenu ? (
      <entry.ItemMenu item={row} to={rowRoute(row)} />
    ) : (
      <ToolItemContextMenu tool={tool} item={row} to={rowRoute(row)} />
    );
  const menuOf = (key: string) => {
    const row = orderedRows.find((each) => String(each.id) === key);
    return row ? rowMenu(row) : null;
  };
  // The toolbar's ⋯, which a right click between the rows opens too, after New.
  const toolbarMenu = {
    menuItems: plugin ? (
      laid.menuItem
    ) : (canCreateHere && (toolListingKind(builtIn) || folderedIn !== null)) ||
      importAction.menuItem ||
      csvImport ? (
      <>
        {canCreateHere && folderedIn !== null ? (
          <DropdownMenuItem onSelect={newFolder}>
            <FolderPlus className="h-4 w-4" />
            {t("common:folders.new")}
          </DropdownMenuItem>
        ) : null}
        {canCreateHere ? <BrowseMarketplaceMenuItem tool={builtIn} /> : null}
        {importAction.menuItem}
        {csvImport ? (
          <DropdownMenuItem onSelect={() => setCsvImportOpen(true)}>
            <FileSpreadsheet className="h-4 w-4" />
            {t(csvImport.label)}
          </DropdownMenuItem>
        ) : null}
      </>
    ) : null,
    // A tool plug-in's table picks no rows.
    onEnterSelection:
      !selection.active && list.rows.length > 0 && !pluginTable ? selection.enter : undefined,
  };
  const toolbarHasMenu = Boolean(toolbarMenu.menuItems || toolbarMenu.onEnterSelection);
  const emptySpace =
    canCreateHere || toolbarHasMenu ? (
      <ContextMenuContent>
        {canCreateHere ? (
          <DropdownMenuItem onSelect={() => setCreateOpen(true)}>
            <Plus />
            {tx(entry.text.create)}
          </DropdownMenuItem>
        ) : null}
        {canCreateHere && toolbarHasMenu ? <DropdownMenuSeparator /> : null}
        <ToolListMenuItems {...toolbarMenu} />
      </ContextMenuContent>
    ) : undefined;
  const cardOf = (row: ToolIndexRow) => (
    <div className="relative" data-menu-item={row.id}>
      {row.card}
      {entry.cardHasBookmark ? null : (
        <div className="absolute top-3 right-7 z-10 flex items-center gap-1 rounded-md bg-card/80 backdrop-blur-sm">
          {view === "templates" ? null : (
            <PinButton
              tool={builtIn}
              entityId={row.id}
              initiativeId={row.initiative_id}
              iconSize={cornerSize}
              suppressNavigation
            />
          )}
          <BookmarkButton
            tool={builtIn}
            entityId={row.id}
            name={row.name}
            initiativeId={row.initiative_id}
            iconSize={cornerSize}
            suppressNavigation
          />
          <ToolIndexDragHandle label={t("common:reorder.label")} iconSize={cornerSize} />
        </div>
      )}
      {unread.hasResource(communityId, tool, row.id) ? (
        <UnreadDot className="absolute top-3 right-3" />
      ) : null}
    </div>
  );
  /** One row as it is drawn, dragged into a folder where the reader may. */
  const inFolderDrag = (row: ToolIndexRow, drawn: ReactNode) =>
    movable ? (
      <DraggableItem id={row.id} disabled={!row.can.edit}>
        {drawn}
      </DraggableItem>
    ) : (
      drawn
    );
  // The cards, beside the tag tree or not.
  const cardList = draggable ? (
    <SortableCards
      items={orderedRows.map((row) => ({ id: row.id, card: cardOf(row) }))}
      onReorder={reorderRows}
      shared={movable}
      className={cardGrid}
    />
  ) : (
    <div className={cardGrid}>
      {orderedRows.map((row) => (
        // Marked around the card's selection overlay too, which covers the card.
        <div key={row.id} className="contents" data-menu-item={row.id}>
          {inFolderDrag(
            row,
            <SelectableGridItem
              active={selection.active}
              selected={selection.selectedIds.has(row.id)}
              onToggle={(options) => selection.toggle(row, options)}
              label={row.name}
            >
              {cardOf(row)}
            </SelectableGridItem>
          )}
        </div>
      ))}
    </div>
  );
  const cards = (
    <ContextMenuArea menu={menuOf} emptySpace={emptySpace}>
      <div>{cardList}</div>
    </ContextMenuArea>
  );

  // The rows as the picked layout draws them.
  const drawnRows =
    plugin && pluginTable ? (
      fixedInitiativeId !== null ? (
        <ToolRows
          tool={plugin.tool}
          table={plugin.table}
          list={pluginTable}
          // The rows a tool plug-in's entry lists are its rows.
          rows={list.rows as (ToolIndexRow & ToolRow)[]}
          initiativeId={fixedInitiativeId}
          sorting={listView.sorting}
          onSortingChange={(next) => {
            setSorting(next);
            setPage(1);
          }}
          selection={selection}
        />
      ) : null
    ) : layout === "list" && entry.table ? (
      // The table opens a row's menu itself; this, the space around the rows.
      <ContextMenuArea menu={menuOf} emptySpace={emptySpace}>
        <div>
          <ToolIndexTable
            tool={builtIn}
            initiativeId={fixedInitiativeId}
            rows={list.rows}
            useColumns={entry.table.useColumns}
            pinnable={view !== "templates"}
            rowWrapper={movable ? draggableRow : undefined}
            rowMenu={rowMenu}
            selection={selection}
            sorting={tableState.sorting}
            onSortingChange={(next) => {
              setSorting(next);
              setPage(1);
            }}
            columnVisibility={listView.columns}
            onColumnVisibilityChange={listView.setColumns}
          />
        </div>
      </ContextMenuArea>
    ) : layout === "list" ? (
      <ContextMenuArea menu={menuOf} emptySpace={emptySpace}>
        <ul className="divide-y rounded-lg border">
          {list.rows.map((row) => (
            <li key={row.id} data-menu-item={row.id}>
              {inFolderDrag(
                row,
                <SelectableGridItem
                  active={selection.active}
                  selected={selection.selectedIds.has(row.id)}
                  onToggle={(options) => selection.toggle(row, options)}
                  label={row.name}
                >
                  <div className="flex items-center hover:bg-accent/50">
                    <Link
                      to={gp(rowRoute(row))}
                      className="flex min-w-0 flex-1 items-center gap-3 py-2.5 pl-3"
                    >
                      {row.mark ?? (
                        <ToolIcon className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden />
                      )}
                      <span className="min-w-0">
                        <span className="block truncate font-medium text-sm">{row.name}</span>
                        <RowFolderPath
                          tool={builtIn}
                          initiativeId={row.initiative_id}
                          folderId={row.folder_id}
                        />
                      </span>
                      {unread.hasResource(communityId, tool, row.id) ? <UnreadDot /> : null}
                      <span className="flex-1" />
                      {row.tags?.length ? (
                        <TagBadgeList tags={row.tags} limit={3} nested className="shrink-0" />
                      ) : null}
                    </Link>
                    {/* Beside the row's link rather than in it. */}
                    <BookmarkButton
                      tool={builtIn}
                      entityId={row.id}
                      name={row.name}
                      initiativeId={row.initiative_id}
                      iconSize="sm"
                      className="mx-1.5"
                    />
                  </div>
                </SelectableGridItem>
              )}
            </li>
          ))}
        </ul>
      </ContextMenuArea>
    ) : (
      cards
    );

  // A narrower list may not reach the page being read.
  const changeFilters = (next: ToolListFilters) => {
    setFilters(next);
    if (page !== 1) setPage(1);
  };

  const wholePage = (
    <div className="relative space-y-6" {...drop.handlers}>
      {drop.dragging && entry.fileDrop ? (
        <DropOverlay label={t(entry.fileDrop.label)} tall />
      ) : null}
      <ToolListToolbar
        leading={
          <div className="flex items-center gap-2">
            <ToolViewFilter
              tool={tool}
              icon={plugin?.tool.icon}
              value={view}
              counts={countsQuery.data?.views}
              onChange={setView}
            />
            {laid.presetSelect}
          </div>
        }
        filters={{
          open: filtersOpen,
          onOpenChange: setFiltersOpen,
          activeCount: activeFilterCount,
        }}
        actions={
          canCreateHere ? (
            <Button size="sm" className="h-9" onClick={() => setCreateOpen(true)}>
              <Plus className="h-4 w-4" />
              {tx(entry.text.create)}
            </Button>
          ) : null
        }
        view={{
          value: layout,
          onChange: (next) => {
            setLayout(next);
            setPage(1);
          },
          options: [
            { value: "grid", label: t("common:toolbar.viewGrid"), icon: LayoutGrid },
            { value: "list", label: t("common:toolbar.viewList"), icon: List },
          ],
          items: community ? null : (
            <>
              {folderedIn !== null ? (
                <DropdownMenuCheckboxItem
                  checked={browse.shown}
                  onCheckedChange={(shown) => {
                    listView.setFolders(shown);
                    if (!shown && browse.place !== null) browse.open(null);
                  }}
                >
                  <FOLDER_ICON className="h-4 w-4" />
                  {t("common:toolbar.viewFolders")}
                </DropdownMenuCheckboxItem>
              ) : null}
              <DropdownMenuCheckboxItem
                checked={tagsShown}
                onCheckedChange={(shown) => {
                  listView.setTags(shown);
                  setPage(1);
                }}
              >
                <Tags className="h-4 w-4" />
                {t("common:toolbar.viewTags")}
              </DropdownMenuCheckboxItem>
            </>
          ),
        }}
        {...toolbarMenu}
      />
      {importAction.dialog}
      {csvImport ? (
        <ImportWizard
          open={csvImportOpen}
          onOpenChange={setCsvImportOpen}
          contactsInto={{ initiativeId: fixedInitiativeId }}
        />
      ) : null}

      <ToolFilterPanel
        open={filtersOpen}
        onOpenChange={setFiltersOpen}
        onClear={() => changeFilters({})}
        activeCount={activeFilterCount}
      >
        {plugin ? (
          <SearchTagFields
            ns="plugins"
            placeholder={entry.text.search ?? ""}
            properties={false}
            value={filters}
            onChange={changeFilters}
          />
        ) : (
          <ToolFilterFields
            tool={builtIn}
            value={filters}
            onChange={changeFilters}
            initiativeId={fixedInitiativeId ?? undefined}
          >
            {entry.FilterField && fixedInitiativeId !== null ? (
              <entry.FilterField
                value={filters}
                onChange={changeFilters}
                initiativeId={fixedInitiativeId}
              />
            ) : null}
          </ToolFilterFields>
        )}
      </ToolFilterPanel>

      <UploadProgress {...uploads} onDismiss={uploads.dismiss} />

      {list.isLoading || browse.settling ? (
        <SkeletonRegion>
          <CardGridSkeleton />
        </SkeletonRegion>
      ) : list.isError ? (
        <StatusMessage onRetry={list.refetch} />
      ) : list.rows.length > 0 ||
        foldersShown ||
        (tagsShown && (tagTree.selectedPaths.size > 0 || activeFilterCount > 0)) ? (
        // Beside the tag tree a narrowed list that matches nothing keeps the tree
        // on screen, so another tag can be picked or the pick undone; folders
        // stay as well, and one can be empty.
        <>
          {bulk.bar}
          {bulk.dialogs}
          {besideShown ? (
            <TagBrowseLayout
              showTags={tagsShown}
              folders={
                foldersShown
                  ? {
                      tree: (
                        <FolderDropPanel>
                          <FolderTreeView {...folderProps} />
                        </FolderDropPanel>
                      ),
                      action: canCreateHere ? (
                        <Button
                          variant="ghost"
                          size="icon"
                          className="h-7 w-7"
                          onClick={newFolder}
                          aria-label={t("common:folders.new")}
                          title={t("common:folders.new")}
                        >
                          <FolderPlus className="h-4 w-4" />
                        </Button>
                      ) : null,
                      trail: <FolderTrail {...folderProps} />,
                    }
                  : null
              }
              allTags={tagTree.allTags}
              tagCounts={countsQuery.data?.tag_counts ?? {}}
              choiceCounts={countsQuery.data?.choice_counts ?? {}}
              untaggedCount={entry.untagged ? (countsQuery.data?.untagged_count ?? 0) : undefined}
              selectedPaths={tagTree.selectedPaths}
              onToggleTag={(path, ctrlKey) => {
                tagTree.toggle(path, ctrlKey);
                setPage(1);
              }}
            >
              {list.rows.length > 0 ? (
                drawnRows
              ) : (
                <p className="py-8 text-center text-muted-foreground text-sm">
                  {browse.place !== null &&
                  activeFilterCount === 0 &&
                  tagTree.selectedPaths.size === 0
                    ? t("common:folders.empty")
                    : tx(entry.text.noMatches)}
                </p>
              )}
            </TagBrowseLayout>
          ) : (
            drawnRows
          )}

          <PaginationBar
            page={page}
            pageSize={pageSize}
            totalCount={list.totalCount}
            hasNext={list.hasNext}
            onPageChange={setPage}
            onPageSizeChange={(size) => {
              setPageSize(size);
              setPage(1);
            }}
          />
        </>
      ) : activeFilterCount > 0 ? (
        <p className="text-muted-foreground text-sm">{tx(entry.text.noMatches)}</p>
      ) : view !== "active" ? (
        // Nothing is made here: rows arrive in the archive when they are put
        // away, and a template is made by marking an existing one as one.
        <Card>
          <CardHeader>
            <CardTitle>
              {t(
                view === "archived"
                  ? "common:toolIndex.emptyArchivedTitle"
                  : "common:toolIndex.emptyTemplatesTitle"
              )}
            </CardTitle>
            <CardDescription>
              {t(
                view === "archived"
                  ? "common:toolIndex.emptyArchivedBody"
                  : "common:toolIndex.emptyTemplatesBody"
              )}
            </CardDescription>
          </CardHeader>
        </Card>
      ) : (
        <Card>
          <CardHeader>
            <CardTitle>{tx(entry.text.emptyTitle)}</CardTitle>
            <CardDescription>{tx(entry.text.emptyBody)}</CardDescription>
          </CardHeader>
          {/* The other ways to end up with one, said where the answer is
              needed: an initiative with none of them yet. Each reads the
              registry and shows nothing for a tool it does not apply to. */}
          <CardContent className="flex flex-wrap gap-2">
            <Button onClick={() => setCreateOpen(true)} disabled={!canCreateHere}>
              <Plus className="h-4 w-4" />
              {tx(entry.text.createFirst ?? "createFirst")}
            </Button>
            <ToolImportAction
              tool={builtIn}
              canImport={canCreateHere && !community && !plugin}
              fixedInitiativeId={fixedInitiativeId ?? undefined}
              variant="button"
            />
            {canCreateHere && !plugin ? <BrowseMarketplaceButton tool={builtIn} /> : null}
          </CardContent>
        </Card>
      )}

      {fixedInitiativeId === null ? (
        entry.community ? (
          <entry.community.CreateDialog
            open={createOpen}
            onOpenChange={onCreateOpenChange}
            onSuccess={openCreated}
            initialFiles={droppedFiles}
          />
        ) : (
          <CreateToolDialog
            open={createOpen}
            onOpenChange={handleCreateOpenChange}
            tool={builtIn}
            text={{ ...entry.text, ns }}
            communityScope
            onSuccess={openCreated}
          />
        )
      ) : entry.CreateDialog ? (
        <entry.CreateDialog
          open={createOpen}
          onOpenChange={onCreateOpenChange}
          initiativeId={fixedInitiativeId}
          onSuccess={openCreated}
          initialFiles={droppedFiles}
          queue={queue}
          folder={browse.folder}
        />
      ) : (
        <CreateToolDialog
          open={createOpen}
          onOpenChange={handleCreateOpenChange}
          tool={builtIn}
          text={{ ...entry.text, ns }}
          initiativeId={fixedInitiativeId}
          onSuccess={openCreated}
          folder={browse.folder}
        />
      )}
      {laid.dialog}
      {folderedIn !== null ? folderActions.dialogs : null}
    </div>
  );

  return foldersShown ? (
    <FolderDragArea
      selectedIds={selection.selectedIds}
      nameOf={(id, isFolder) =>
        (isFolder ? browse.folders : orderedRows).find((each) => each.id === id)?.name
      }
      onMoveItems={(item_ids, folder_id) =>
        moveItems.mutate({ tool: builtIn, item_ids, folder_id })
      }
      onMoveFolder={folderActions.move}
      onSort={(id, overId) => {
        const ids = orderedRows.map((row) => row.id);
        if (draggable) reorderRows(arrayMove(ids, ids.indexOf(id), ids.indexOf(overId)));
      }}
    >
      {wholePage}
    </FolderDragArea>
  ) : (
    wholePage
  );
};

export const ToolIndexPage = ({ tool, ...rest }: ToolIndexPageProps) => {
  const installed = useCommunityPlugins({
    select: selectInstalledTools,
    enabled: !isBuiltInTool(tool),
  }).data;
  const found = installed ? toolOfKind(installed, tool) : null;
  const entry = isBuiltInTool(tool)
    ? TOOL_INDEX[tool]
    : found && found.table.parent === null
      ? pluginIndexEntry(found.tool, found.table)
      : null;
  // A tool with a page of its own is never routed here; the table names which
  // those are. A tool plug-in's is listed once its installs are read.
  if (!entry || isOwnPage(entry)) return null;

  // Keyed on the tool: the table supplies the list hook, so a different tool is
  // a different set of hooks. Remounting is what makes that sound — and it is
  // also what somebody switching tabs expects, filters and all.
  return <ToolIndexBody key={tool} tool={tool} entry={entry} {...rest} />;
};
