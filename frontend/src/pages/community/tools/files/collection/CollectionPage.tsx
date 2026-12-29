import { Link, useNavigate } from "@tanstack/react-router";
import {
  ExternalLink,
  FolderUp,
  LayoutList as LayoutsIcon,
  Plus,
  Tags,
  Trash2,
  Upload,
} from "lucide-react";
import {
  type ChangeEvent,
  forwardRef,
  type ReactNode,
  useCallback,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
} from "react";
import { useTranslation } from "react-i18next";

import {
  type CollectionFileSummary,
  ContentKind,
  FileKind,
  type FileSummary,
  ItemMode,
  type ListLayoutDefinitionInput,
  type PropertyValueInput,
  SearchEntityType,
  type TimelineBucket,
  Tool,
} from "@/api/generated/initiativeAPI.schemas";
import { useBulkAccess } from "@/components/access/BulkAccessSection";
import { HiddenFilesRequest } from "@/components/access/RequestAccess";
import { ToolCommentsPanel } from "@/components/comments/ToolCommentsPanel";
import { ToolRelationsPanel } from "@/components/entities/ToolRelationsPanel";
import { useRegisterPrimaryCreateAction } from "@/components/navigation/CreateActionContext";
import { CreateFileDialog } from "@/components/tools/files/CreateFileDialog";
import {
  asksForProperties,
  RequiredPropertiesDialog,
} from "@/components/tools/files/collections/RequiredPropertiesDialog";
import { FileChooserDialog } from "@/components/tools/files/FileChooserDialog";
import { COLLECTION_SORT_FIELDS } from "@/components/tools/files/fileColumns";
import { UploadProgress } from "@/components/tools/files/UploadProgress";
import { useVersionHistoryMenu } from "@/components/tools/history/VersionHistory";
import { CopyLinkEntry, menuGroups } from "@/components/tools/ItemMenuEntries";
import { detailLayoutLooks } from "@/components/tools/projects/projectTasksConfig";
import { ToolAccessStatus } from "@/components/tools/ToolAccessStatus";
import { ToolChest } from "@/components/tools/ToolChest";
import {
  readToolListFilters,
  ToolFilterFields,
  type ToolListFilters,
  toolListParams,
} from "@/components/tools/ToolFilterFields";
import { ToolFilterPanel } from "@/components/tools/ToolFilterPanel";
import { useToolItemMenu } from "@/components/tools/ToolItemMenu";
import { ToolListToolbar } from "@/components/tools/ToolListToolbar";
import { ToolPageHeader } from "@/components/tools/ToolPageHeader";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useCanonicalInitiativeId } from "@/hooks/useCanonicalInitiativeId";
import {
  type CollectionFilesParams,
  useAddCollectionFiles,
  useCollection,
  useCollectionFilesFeed,
  useCollectionFilesTimeline,
  useDeleteCollection,
  useRemoveCollectionFiles,
  useUpdateCollection,
} from "@/hooks/useCollections";
import { useCollectionUploader } from "@/hooks/useCollectionUploader";
import { type GridToggleOptions, useGridSelection } from "@/hooks/useGridSelection";
import { useCounterSteps } from "@/hooks/useLayoutEnv";
import { type ListViewSpec, NO_PART_VIEW, useListView, viewKey } from "@/hooks/useListView";
import { useReadOnOpen } from "@/hooks/useNotifications";
import { useItemMode, useRecordOpen } from "@/hooks/usePersonalItems";
import { useProperties } from "@/hooks/useProperties";
import { useRouteId } from "@/hooks/useRouteId";
import { useKnownTagIds } from "@/hooks/useTags";
import { instanceTarget, useInstanceLayouts, useSaveLayouts } from "@/hooks/useToolLayouts";
import { tagSaves } from "@/hooks/useToolTags";
import { useCommunityPath } from "@/lib/communityUrl";
import { sortParam } from "@/lib/filters/listParams";
import { FILE_DETAIL } from "@/lib/layouts/fileLayout";
import { collectionFileFields } from "@/lib/layouts/files";
import { toast } from "@/lib/mascotToast";
import { collectionRoute, toolDetailRoute, toolListRoute } from "@/lib/tools";
import { resolveUploadUrl } from "@/lib/uploadUrl";
import type { ToolIndexRow } from "@/pages/community/tools/ToolIndexPage";
import { TABLE_SORT_FIELDS, ToolIndexTable } from "@/pages/community/tools/ToolIndexTable";
import { Button } from "@/ui/button";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import { ContextMenuArea, ContextMenuContent } from "@/ui/context-menu";
import {
  DropdownMenuCheckboxItem,
  DropdownMenuItem,
  DropdownMenuSeparator,
} from "@/ui/dropdown-menu";
import { ModeSwitch } from "@/ui/editor/suggestions/mode-switch";
import { DropOverlay } from "@/ui/file-drop";
import { Label } from "@/ui/label";
import { DetailLayoutView } from "@/ui/layouts/DetailLayoutView";
import { requiredKeys, type StoredRegions } from "@/ui/layouts/detailLayout";
import { withDisplays } from "@/ui/layouts/fields";
import { LayoutsDialog } from "@/ui/layouts/LayoutList";
import { detailLayoutOf, listLayouts } from "@/ui/layouts/layoutSet";
import { listLayoutLooks } from "@/ui/layouts/looks";
import { formatPeriod } from "@/ui/lib/formatDate";
import { browserTimezone } from "@/ui/lib/timezones";
import { useDebouncedValue } from "@/ui/lib/useDebouncedValue";
import { canPickFolders, type DroppedFile, pickedFiles, useFileDrop } from "@/ui/lib/useFileDrop";
import { cn } from "@/ui/lib/utils";
import { Lightbox, type LightboxItem } from "@/ui/lightbox";
import { LoadMore } from "@/ui/load-more";
import { CardGridSkeleton, DetailHeaderSkeleton, SkeletonRegion } from "@/ui/page-skeletons";
import { RelativeTime } from "@/ui/relative-time";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";
import { Sheet, SheetContent, SheetHeader, SheetTitle } from "@/ui/sheet";
import { StatusMessage } from "@/ui/status-message";

import { type CollectionList, CollectionListView } from "./collectionLists";
import { useFileOrder } from "./useFileOrder";

interface CollectionDropzoneHandle {
  /** Open the file dialog, or the folder one — for a button somewhere else on
   *  the page. */
  open: (folder?: boolean) => void;
}

interface CollectionDropzoneProps {
  /** Whether dropping does anything. A reader who may not change the
   *  collection sees the wall and no overlay. */
  enabled: boolean;
  onFiles: (files: DroppedFile[]) => void;
  className?: string;
  children: ReactNode;
}

/**
 * The wall as a place to drop files.
 *
 * Wraps the whole collection rather than offering a box at the top: forty
 * files dragged from a folder land wherever the cursor is, and the cursor is
 * over the wall.
 *
 * The same component owns the file inputs, so "Upload files", "Upload
 * folder" and a drop go through one `onFiles`.
 */
const CollectionDropzone = forwardRef<CollectionDropzoneHandle, CollectionDropzoneProps>(
  ({ enabled, onFiles, className, children }, ref) => {
    const { t } = useTranslation("files");
    const inputRef = useRef<HTMLInputElement | null>(null);
    const folderRef = useRef<HTMLInputElement | null>(null);
    const drop = useFileDrop(enabled, onFiles);

    useImperativeHandle(
      ref,
      () => ({ open: (folder) => (folder ? folderRef : inputRef).current?.click() }),
      []
    );
    const take = (event: ChangeEvent<HTMLInputElement>) => {
      const files = pickedFiles(event.target.files);
      // The same file twice in a row is a new choice, not a repeat.
      event.target.value = "";
      if (files.length > 0) onFiles(files);
    };

    return (
      <div className={cn("relative", className)} {...drop.handlers}>
        {children}
        {enabled && (
          <>
            <input
              ref={inputRef}
              type="file"
              multiple
              className="sr-only"
              tabIndex={-1}
              aria-hidden
              onChange={take}
            />
            <input
              ref={(input) => {
                folderRef.current = input;
                if (input) input.webkitdirectory = true;
              }}
              type="file"
              className="sr-only"
              tabIndex={-1}
              aria-hidden
              onChange={take}
            />
          </>
        )}
        {drop.dragging && <DropOverlay icon={Upload} label={t("collections.dropPrompt")} tall />}
      </div>
    );
  }
);
CollectionDropzone.displayName = "CollectionDropzone";

/** Nothing being uploaded. */
const NO_FILES: DroppedFile[] = [];

/** A file as the wall and the table both list it. */
type FileRow = CollectionFileSummary & { card: null };

/** A file's right-click menu in a collection: the file's own menu, and last,
 *  for whoever may change the collection, taking it out of it. */
const CollectionFileMenu = ({ file, onRemove }: { file: FileSummary; onRemove?: () => void }) => {
  const { t } = useTranslation("files");
  const { items, dialogs } = useToolItemMenu(Tool.file, file, {
    to: toolDetailRoute(Tool.file, file.initiative_id, file.id),
  });
  return (
    <>
      <ContextMenuContent>
        {items}
        {onRemove ? (
          <>
            <DropdownMenuSeparator />
            <DropdownMenuItem className="text-destructive" onSelect={onRemove}>
              <Trash2 />
              {t("collections.removeFrom")}
            </DropdownMenuItem>
          </>
        ) : null}
      </ContextMenuContent>
      {dialogs}
    </>
  );
};

/** What the Files list is narrowed by, which a collection's files are too. */
type FileFilters = ToolListFilters<typeof Tool.file>;

/**
 * Where one person's view of a collection is kept: the list they were last
 * looking at, its grouping by tag, their filters and their order. A typed
 * search is for this visit. A converted gallery keeps the id it had, so the
 * view somebody kept on it as a gallery is read until they change this one.
 */
const collectionViewSpec = (
  communityId: number,
  collectionId: number
): ListViewSpec<FileFilters> => ({
  key: viewKey("collection", collectionId),
  communityId,
  read: (raw) => readToolListFilters(raw) as FileFilters,
  defaults: { filters: {}, ...NO_PART_VIEW },
  carryOver: (items) =>
    (items[viewKey("gallery", collectionId)] as Record<string, unknown> | undefined) ?? null,
});

/**
 * One collection: its files, laid out as the collection's lists say, and what
 * a sub-tool carries — its tags, properties, links and comments.
 *
 * The lists are the collection's layouts. Each is shown or hidden for the
 * collection, one opens first, and each person picks among those shown. The
 * masonry, grid and timeline are the gallery's walls, kept as they were: the
 * list is fetched a page at a time as the reader nears the bottom, and every
 * wall keeps only the files near the viewport in the DOM. The table is the
 * Files table, which does the same.
 *
 * Every file keeps its own sharing: the list holds only the files the reader
 * can open, and what they may do to each is the file's own answer. Changing
 * what is in the collection is the collection's, which the server answers in
 * `can.edit`. The whole page is a drop target for someone who may: files
 * dragged in are uploaded into the initiative and put in the collection.
 */
export function CollectionPage() {
  const { t } = useTranslation(["files", "common", "layouts"]);
  const collectionId = useRouteId("collectionId");
  const gp = useCommunityPath();
  const navigate = useNavigate();
  const communityId = useActiveCommunityId();

  const collectionQuery = useCollection(collectionId);
  const collection = collectionQuery.data;
  const initiativeId = useCanonicalInitiativeId(collection?.initiative_id);
  const canEdit = Boolean(collection?.can.edit);
  // The collection's properties are the collection's to change; a file's own
  // properties are the file's.
  const stepCounter = useCounterSteps<CollectionFileSummary>(
    ContentKind.file,
    useCallback(
      (item, summary) => (summary.owner === "collection" ? canEdit : item.can.edit),
      [canEdit]
    )
  );
  const filesRoute = gp(toolListRoute(Tool.file, initiativeId));

  useReadOnOpen(SearchEntityType.collection, collection?.id);
  useRecordOpen(SearchEntityType.collection, collection?.id);

  // The lists the collection shows, and the one it opens on.
  const layoutsQuery = useInstanceLayouts("collection", collectionId);
  const saveLayouts = useSaveLayouts(instanceTarget("collection", collectionId ?? 0));
  const shown = useMemo(
    () => listLayouts(layoutsQuery.data).filter((layout) => !layout.hidden),
    [layoutsQuery.data]
  );

  // This person's view: the list they were last in, its grouping, their
  // filters and their order, kept for them on this collection.
  const viewSpec = useMemo(
    () => collectionViewSpec(communityId, collectionId ?? 0),
    [communityId, collectionId]
  );
  const view = useListView(viewSpec);
  const listLayout =
    shown.find((layout) => layout.kind === view.layout) ??
    shown.find((layout) => layout.is_default) ??
    shown[0];
  const list = listLayout?.kind as CollectionList | undefined;
  const definition = (listLayout?.definition ?? {}) as ListLayoutDefinitionInput;

  // What the list can show of each file: its own fields, the collection's
  // properties and the initiative's tags, each scale as the list says.
  const { data: properties = [] } = useProperties({
    initiativeId: collection?.initiative_id,
    enabled: collection !== undefined,
  });
  const allFields = useMemo(
    () => collectionFileFields(collection?.file_properties ?? [], properties),
    [collection?.file_properties, properties]
  );
  const fields = useMemo(
    () => withDisplays(allFields, definition.displays),
    [allFields, definition.displays]
  );
  const wall = list !== undefined && list !== "table";
  const groupByTags = view.grouping.includes("tags");
  // Masonry and grid can be grouped by tag, from the View menu.
  const groupable = list === "masonry" || list === "grid";
  const { setGrouping, setFilters: keepFilters, setSorting } = view;

  const [searchText, setSearchText] = useState("");
  const filters = useMemo<FileFilters>(
    () => ({ ...view.filters, ...(searchText ? { search: searchText } : {}) }),
    [view.filters, searchText]
  );
  const changeFilters = useCallback(
    ({ search: typed, ...rest }: FileFilters) => {
      setSearchText(typed ?? "");
      keepFilters(rest);
    },
    [keepFilters]
  );
  const [filtersOpen, setFiltersOpen] = useState(false);
  const search = useDebouncedValue(filters.search ?? "", 300).trim();
  const tagIds = useKnownTagIds(filters.tag_ids ?? []);

  // The collection's own order, until this person picks another: by when each
  // file was added on a wall, by its columns in the table. The timeline goes
  // by when they were added, newest first until they pick.
  const [sorted] = view.sorting;
  const picked =
    sorted &&
    (sorted.id === "added_at" ||
      (!wall && (TABLE_SORT_FIELDS.has(sorted.id) || COLLECTION_SORT_FIELDS.has(sorted.id))))
      ? sorted
      : undefined;
  const unpicked = list === "timeline" ? "-added_at" : "position";
  const sort = picked
    ? sortParam([{ field: picked.id, dir: picked.desc ? "desc" : "asc" }])
    : unpicked;
  const oldestFirst = sort === "added_at";

  // Where the timeline has been jumped to, if anywhere. Setting it re-anchors
  // the list: a new query, so the reader lands at that month rather than
  // paging through everything since.
  const [anchor, setAnchor] = useState<{ period: string; at: string } | null>(null);
  const anchored = list === "timeline" ? anchor : null;

  const { collection_id: _within, search: _typed, tag_ids: _tags, ...narrowing } = filters;
  const narrowed: CollectionFilesParams = {
    ...toolListParams(narrowing),
    ...(search ? { search } : {}),
    ...(tagIds.length > 0 ? { tag_ids: tagIds } : {}),
  };
  const feedParams = { ...narrowed, sort, ...(anchored ? { until: anchored.at } : {}) };
  const feed = useCollectionFilesFeed(collectionId, feedParams);
  // The rail is drawn without the anchor: it is the map.
  const timelineQuery = useCollectionFilesTimeline(
    collectionId,
    { ...narrowed, tz: browserTimezone() },
    { enabled: list === "timeline" }
  );
  const onJump = useCallback(
    (bucket: TimelineBucket) => {
      // Which end of the month to land on is the direction the list is read
      // in: newest first the page walks back from the month's last file,
      // oldest first it walks forward from its first.
      setAnchor({
        period: bucket.period,
        at: oldestFirst ? bucket.anchor_oldest : bucket.anchor,
      });
      document.querySelector<HTMLElement>("[data-app-scroll]")?.scrollTo({ top: 0 });
    },
    [oldestFirst]
  );
  const read = useMemo<FileRow[]>(
    () =>
      feed.data?.pages.flatMap((page) => page.items.map((file) => ({ ...file, card: null }))) ?? [],
    [feed.data]
  );
  const order = useFileOrder(collectionId ?? 0, feedParams, read);
  const rows = order.files;
  const { fetchNextPage, hasNextPage, isFetchingNextPage } = feed;

  // Putting files in: dropped or uploaded, or picked from the initiative's.
  const uploader = useCollectionUploader();
  const dropzoneRef = useRef<CollectionDropzoneHandle | null>(null);
  const [choosing, setChoosing] = useState(false);
  const inCollection = useMemo(() => new Set(rows.map((row) => row.id)), [rows]);
  const addFile = useAddCollectionFiles(collectionId ?? 0, {
    onSuccess: () => {
      toast.success(t("collections.fileAdded"));
      setChoosing(false);
    },
  });
  useRegisterPrimaryCreateAction(
    canEdit ? { run: () => setChoosing(true), label: t("collections.addFiles") } : null
  );

  const update = useUpdateCollection(collectionId ?? 0);
  const history = useVersionHistoryMenu({
    kind: ContentKind.collection,
    item: collection ?? { id: collectionId ?? 0 },
    canEdit,
    initiativeId: collection?.initiative_id ?? null,
    save: (patch) => update.mutateAsync(patch),
  });
  const [trashing, setTrashing] = useState(false);
  const [layoutsOpen, setLayoutsOpen] = useState(false);
  const trash = useDeleteCollection({
    onSuccess: () => {
      toast.success(t("collections.trashed"));
      void navigate({ to: filesRoute });
    },
  });

  // Selecting files. The same click either opens a file or takes it into the
  // selection, depending which the list is doing.
  const selection = useGridSelection<ToolIndexRow>(rows);
  const selecting = selection.active;
  const { selectedIds } = selection;
  // Files are dragged into the collection's order while it is the one shown. A
  // wall grouped by tag shows a file once under each, so it has no one place.
  const movable =
    canEdit &&
    sort === "position" &&
    !selecting &&
    !(wall && groupByTags) &&
    !feed.isPlaceholderData;
  const isSelected = useCallback((file: FileSummary) => selectedIds.has(file.id), [selectedIds]);

  const remove = useRemoveCollectionFiles(collectionId ?? 0, {
    onSuccess: (_data, fileIds) => {
      selection.exit();
      // With its last file gone the collection goes to the trash, and with the
      // last one this reader could see it is out of their reach either way.
      if (collection && fileIds.length >= collection.file_count) {
        toast.success(t("collections.emptied"));
        void navigate({ to: filesRoute });
        return;
      }
      toast.success(t("collections.removed", { count: fileIds.length }));
    },
  });
  const removePicked = () => remove.mutate(selection.selectedItems.map((row) => row.id));
  const bulk = useBulkAccess({
    selection,
    tool: Tool.file,
    invalidate: () => void feed.refetch(),
    actions: [
      canEdit
        ? {
            button: (
              <Button
                key="remove"
                variant="outline"
                size="sm"
                disabled={selection.selectedItems.length === 0}
                pending={remove.isPending}
                onClick={removePicked}
              >
                <Trash2 className="h-4 w-4" />
                {t("collections.removeFrom")}
              </Button>
            ),
            item: (
              <DropdownMenuItem
                key="remove"
                className="text-destructive"
                disabled={remove.isPending}
                onSelect={removePicked}
              >
                <Trash2 />
                {t("collections.removeFrom")}
              </DropdownMenuItem>
            ),
            destructive: true,
          }
        : null,
    ],
  });

  // Pictures open in the lightbox over the wall, by id rather than by index,
  // so a page arriving underneath does not swap the one somebody is looking
  // at. Any other file opens on its own page.
  const pictures = useMemo(() => rows.filter((row) => row.kind === FileKind.image), [rows]);
  const [openId, setOpenId] = useState<number | null>(null);
  const openIndex = openId === null ? -1 : pictures.findIndex((file) => file.id === openId);
  const fileRoute = useCallback(
    (file: FileSummary) => gp(toolDetailRoute(Tool.file, file.initiative_id, file.id)),
    [gp]
  );
  // Any other file, where the collection has properties, opens beside the
  // wall with its values there, and from there on its own page.
  const [besideId, setBesideId] = useState<number | null>(null);
  const besideFile = rows.find((row) => row.id === besideId);
  const hasProperties = (collection?.file_properties.length ?? 0) > 0;
  // A file beside the wall, or under a picture, is drawn as the collection's
  // file detail lays it out, measured against where it is drawn.
  const fileLayout = detailLayoutOf(layoutsQuery.data, "file") as StoredRegions | null;
  // What its file page requires of files going in: asked for once, before
  // they go, for all of them.
  const required = useMemo(() => requiredKeys(fileLayout), [fileLayout]);
  const [goingIn, setGoingIn] = useState<number[] | null>(null);
  const putIn = (fileIds: number[], values?: PropertyValueInput[]) =>
    addFile.mutate({ fileIds, properties: values });
  const offer = (fileIds: number[]) => {
    if (collection && asksForProperties(collection, required)) {
      setChoosing(false);
      setGoingIn(fileIds);
    } else {
      putIn(fileIds);
    }
  };
  // Files dropped or picked go up through Files' dialog, which asks those
  // values with who may open them and what they are linked to.
  const [uploading, setUploading] = useState<DroppedFile[] | null>(null);
  const uploadingInto = useMemo(
    () => (collection ? { collection, required } : undefined),
    [collection, required]
  );
  // The file whose values are open, beside the wall or under its picture, in
  // the mode the reader has it in.
  const fileMode = useItemMode(
    ContentKind.file,
    (hasProperties && (besideId ?? openId)) || 0,
    canEdit
  );
  const fileContext = collection
    ? {
        collection,
        viewing: fileMode.mode === ItemMode.viewing,
        actions: canEdit ? <ModeSwitch mode={fileMode.mode} onChange={fileMode.set} /> : null,
      }
    : null;
  const drawFile = (file: FileRow) =>
    fileContext && fileMode.ready ? (
      <div className="@container">
        <DetailLayoutView
          detail={FILE_DETAIL}
          item={file}
          layout={fileLayout}
          context={fileContext}
        />
      </div>
    ) : null;
  const onActivate = useCallback(
    (file: FileSummary, options: GridToggleOptions) => {
      if (selection.active) selection.toggle(file as FileRow, options);
      else if (file.kind === FileKind.image) setOpenId(file.id);
      else if (hasProperties) setBesideId(file.id);
      else void navigate({ to: fileRoute(file) });
    },
    [selection.active, selection.toggle, navigate, fileRoute, hasProperties]
  );
  // A table row's name opens it as the walls do, once the collection has
  // properties of its own; until then it goes to the file's page.
  const openRow = useCallback((row: ToolIndexRow) => onActivate(row as FileRow, {}), [onActivate]);
  const lightboxItems = useMemo<LightboxItem[]>(
    () =>
      pictures.map((file) => ({
        id: file.id,
        src: resolveUploadUrl(file.file_url) ?? "",
        alt: file.name,
        caption: (
          <span className="inline-flex flex-wrap items-center justify-center gap-x-2">
            <span>{file.name}</span>
            <RelativeTime date={file.created_at} className="text-white/60" />
          </span>
        ),
      })),
    [pictures]
  );
  const onNearEnd = useCallback(() => {
    if (hasNextPage && !isFetchingNextPage) void fetchNextPage();
  }, [hasNextPage, isFetchingNextPage, fetchNextPage]);
  const lightboxFile = openIndex >= 0 ? pictures[openIndex] : undefined;

  const { properties: conditions = [], ...narrowedBy } = filters;
  const activeFilterCount =
    Object.values(narrowedBy).filter((value) =>
      Array.isArray(value)
        ? value.length > 0
        : typeof value === "string"
          ? value.trim()
          : value != null
    ).length +
    conditions.length +
    (wall && sort !== unpicked ? 1 : 0);

  if (collectionId === null || collectionQuery.isError) {
    return (
      <ToolAccessStatus
        error={collectionQuery.error}
        keys="files:collections."
        backTo={filesRoute}
        backLabel={t("collections.backToFiles")}
      />
    );
  }

  // A right click or a long press on a file, on a wall or in the table. On a
  // picked file, the selection's; on another, that file's own.
  const fileMenu = (file: FileSummary) =>
    selecting && selectedIds.has(file.id) && bulk.menu ? (
      bulk.menu
    ) : (
      <CollectionFileMenu
        file={file}
        onRemove={canEdit ? () => remove.mutate([file.id]) : undefined}
      />
    );
  const listView = list ? (
    <CollectionListView
      kind={list}
      definition={definition}
      fields={fields}
      files={rows}
      groupByTags={groupByTags}
      buckets={timelineQuery.data?.buckets}
      onJump={onJump}
      onActivate={onActivate}
      selecting={selecting}
      isSelected={isSelected}
      onMove={
        movable
          ? (file, beside, after) => order.move({ fileId: file.id, beside: beside.id, after })
          : undefined
      }
      onDragging={order.onDragging}
      stepCounter={stepCounter}
      table={(columns) => (
        <ToolIndexTable
          tool={Tool.file}
          initiativeId={initiativeId ?? 0}
          rows={rows}
          laidOut={columns}
          onOpen={hasProperties ? openRow : undefined}
          rowMenu={(row) => fileMenu(row as FileRow)}
          virtualize
          reorderable={movable}
          selection={selection}
          sorting={view.sorting}
          onSortingChange={setSorting}
          columnVisibility={view.columns}
          onColumnVisibilityChange={view.setColumns}
        />
      )}
    />
  ) : null;

  const listOptions = shown.map((layout) => ({
    value: layout.kind as CollectionList,
    label: t(listLayoutLooks[layout.kind].labelKey as never),
    icon: listLayoutLooks[layout.kind].icon,
  }));

  return (
    <div className="space-y-6">
      {collection ? (
        <ToolPageHeader
          tool={Tool.file}
          initiativeId={collection.initiative_id}
          chest={
            <ToolChest
              tool={Tool.file}
              entity={collection}
              kind={{
                archivable: "collection",
                saves: tagSaves[ContentKind.collection],
              }}
            />
          }
          title={collection.name}
          onRename={canEdit ? (name) => update.mutateAsync({ name }) : undefined}
        >
          {collection.description ? (
            <p className="max-w-prose text-muted-foreground">{collection.description}</p>
          ) : null}
        </ToolPageHeader>
      ) : (
        <DetailHeaderSkeleton actions={0} description={false} />
      )}

      <ToolListToolbar
        filters={{
          open: filtersOpen,
          onOpenChange: setFiltersOpen,
          activeCount: activeFilterCount,
        }}
        view={
          list && (listOptions.length > 1 || groupable)
            ? {
                value: list,
                onChange: (next) => view.rememberLayout(next),
                options: listOptions,
                items: groupable ? (
                  <DropdownMenuCheckboxItem
                    checked={groupByTags}
                    onCheckedChange={(on) => setGrouping(on ? ["tags"] : [])}
                  >
                    <Tags className="h-4 w-4" />
                    {t("collections.groupByTag")}
                  </DropdownMenuCheckboxItem>
                ) : null,
              }
            : undefined
        }
        onEnterSelection={!selecting && rows.length > 0 ? selection.enter : undefined}
        actions={
          canEdit ? (
            <Button variant="outline" size="sm" className="h-9" onClick={() => setChoosing(true)}>
              <Plus className="h-4 w-4" />
              {t("collections.addFiles")}
            </Button>
          ) : null
        }
        menuItems={menuGroups([
          [
            canEdit ? (
              <DropdownMenuItem key="upload" onSelect={() => dropzoneRef.current?.open()}>
                <Upload />
                {t("collections.uploadFiles")}
              </DropdownMenuItem>
            ) : null,
            canEdit && canPickFolders ? (
              <DropdownMenuItem key="uploadFolder" onSelect={() => dropzoneRef.current?.open(true)}>
                <FolderUp />
                {t("collections.uploadFolder")}
              </DropdownMenuItem>
            ) : null,
            layoutsQuery.data?.can_configure && collection ? (
              <DropdownMenuItem key="layouts" onSelect={() => setLayoutsOpen(true)}>
                <LayoutsIcon />
                {t("layouts:tab")}
              </DropdownMenuItem>
            ) : null,
            history.item,
          ],
          [<CopyLinkEntry key="link" kind={ContentKind.collection} id={collectionId} />],
          [
            canEdit ? (
              <DropdownMenuItem
                key="trash"
                className="text-destructive"
                onSelect={() => setTrashing(true)}
              >
                <Trash2 />
                {t("collections.trash")}
              </DropdownMenuItem>
            ) : null,
          ],
        ])}
      />

      <ToolFilterPanel
        open={filtersOpen}
        onOpenChange={setFiltersOpen}
        onClear={() => {
          changeFilters({});
          setSorting([]);
        }}
        activeCount={activeFilterCount}
      >
        <ToolFilterFields
          tool={Tool.file}
          value={filters}
          onChange={changeFilters}
          initiativeId={collection?.initiative_id}
        >
          {wall ? (
            <div className="w-full space-y-2 sm:w-44">
              <Label
                htmlFor="collection-order"
                className="block font-medium text-muted-foreground text-xs"
              >
                {t("collections.order")}
              </Label>
              <Select
                value={sort}
                onValueChange={(next) => {
                  setSorting(
                    next === unpicked ? [] : [{ id: "added_at", desc: next === "-added_at" }]
                  );
                  // An anchor names one end of a month, and which end depends
                  // on the direction: turning the list around releases it.
                  setAnchor(null);
                }}
              >
                <SelectTrigger id="collection-order">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {unpicked === "position" ? (
                    <SelectItem value="position">{t("collections.ownOrder")}</SelectItem>
                  ) : null}
                  <SelectItem value="-added_at">{t("collections.newestFirst")}</SelectItem>
                  <SelectItem value="added_at">{t("collections.oldestFirst")}</SelectItem>
                </SelectContent>
              </Select>
            </div>
          ) : null}
        </ToolFilterFields>
      </ToolFilterPanel>

      {bulk.bar}
      {bulk.dialogs}

      <UploadProgress
        jobs={uploader.jobs}
        total={uploader.total}
        done={uploader.done}
        failed={uploader.failed}
        active={uploader.active}
        onDismiss={uploader.dismiss}
      />

      {collection ? (
        <HiddenFilesRequest
          hidden={collection.hidden_files}
          target={{ collection_id: collection.id }}
        />
      ) : null}

      {anchored ? (
        <div className="flex flex-wrap items-center gap-2 text-muted-foreground text-sm">
          <span>{t("common:timeline.jumpedTo", { period: formatPeriod(anchored.period) })}</span>
          <Button variant="link" size="sm" className="h-auto p-0" onClick={() => setAnchor(null)}>
            {t("common:timeline.backToLatest")}
          </Button>
        </div>
      ) : null}

      <CollectionDropzone
        ref={dropzoneRef}
        enabled={canEdit && !choosing && uploading === null}
        onFiles={setUploading}
        className="min-h-40 rounded-xl"
      >
        {feed.isLoading || layoutsQuery.isLoading ? (
          <SkeletonRegion>
            <CardGridSkeleton count={8} className="grid grid-cols-fill-36/4 gap-3" />
          </SkeletonRegion>
        ) : feed.isError ? (
          <StatusMessage onRetry={feed.refetch} />
        ) : read.length === 0 ? (
          <div className="flex flex-col items-center justify-center gap-3 rounded-lg border border-dashed p-8 text-center">
            <p className="font-medium">
              {activeFilterCount > 0 ? t("filters.noMatchingFiles") : t("collections.noFiles")}
            </p>
            {canEdit && activeFilterCount === 0 ? (
              <>
                <p className="max-w-md text-muted-foreground text-sm">
                  {t("collections.noFilesDescription")}
                </p>
                <Button onClick={() => setChoosing(true)}>
                  <Plus className="h-4 w-4" />
                  {t("collections.addFiles")}
                </Button>
              </>
            ) : null}
          </div>
        ) : list === "table" ? (
          listView
        ) : list ? (
          <ContextMenuArea
            menu={(key) => {
              const file = rows.find((row) => String(row.id) === key);
              return file ? fileMenu(file) : null;
            }}
          >
            <div>{listView}</div>
          </ContextMenuArea>
        ) : null}
        {/* The bottom of the list asks for the next page as it comes into view. */}
        <LoadMore
          auto
          rootMargin="800px"
          hasMore={hasNextPage}
          loading={isFetchingNextPage}
          onLoadMore={fetchNextPage}
        />
      </CollectionDropzone>

      {/* A shelf, like a project's: a collection's links are browsed along
          rather than read down. Files answer for the cache a link refreshes. */}
      <ToolRelationsPanel
        tool={Tool.file}
        entity={collection}
        target={{ type: SearchEntityType.collection, id: collectionId }}
        canEdit={canEdit}
        entityTitle={collection?.name}
      />

      {collection ? (
        <ToolCommentsPanel
          tool={Tool.file}
          entity={collection}
          target={{ type: "collection", id: collection.id }}
        />
      ) : null}

      <Lightbox
        open={openIndex >= 0}
        onOpenChange={(next) => {
          if (!next) setOpenId(null);
        }}
        items={lightboxItems}
        index={Math.max(openIndex, 0)}
        onIndexChange={(index) => setOpenId(pictures[index]?.id ?? null)}
        onNearEnd={onNearEnd}
        panel={lightboxFile && hasProperties ? drawFile(lightboxFile) : undefined}
        actions={
          lightboxFile ? (
            <Button
              asChild
              variant="ghost"
              size="sm"
              className="text-white hover:bg-white/10 hover:text-white"
            >
              <Link to={fileRoute(lightboxFile)}>
                <ExternalLink className="size-4" />
                {t("collections.openFile")}
              </Link>
            </Button>
          ) : null
        }
      />

      <Sheet
        open={besideFile !== undefined}
        onOpenChange={(next) => {
          if (!next) setBesideId(null);
        }}
      >
        <SheetContent className="w-full overflow-y-auto sm:max-w-md" aria-describedby={undefined}>
          {/* The detail draws the file's name where its layout puts it. */}
          <SheetHeader className="sr-only">
            <SheetTitle>{besideFile?.name}</SheetTitle>
          </SheetHeader>
          {besideFile ? (
            // Below the close button, which the name would otherwise run under.
            <div className="space-y-4 pt-6">
              {drawFile(besideFile)}
              <Button asChild variant="outline" size="sm">
                <Link to={fileRoute(besideFile)}>
                  <ExternalLink className="size-4" />
                  {t("collections.openFile")}
                </Link>
              </Button>
            </div>
          ) : null}
        </SheetContent>
      </Sheet>

      {history.sheet}
      {collection ? (
        <FileChooserDialog
          initiativeId={collection.initiative_id}
          exclude={inCollection}
          open={choosing}
          onOpenChange={setChoosing}
          onPick={(fileId) => offer([fileId])}
          pending={addFile.isPending}
          text={{
            title: t("collections.addFiles"),
            description: t("collections.pickFile"),
            none: t("collections.noFilesToAdd"),
          }}
        />
      ) : null}
      {collection ? (
        <CreateFileDialog
          open={uploading !== null}
          onOpenChange={(open) => {
            if (!open) setUploading(null);
          }}
          initiativeId={collection.initiative_id}
          initialFiles={uploading ?? NO_FILES}
          queue={uploader.enqueue}
          collection={uploadingInto}
        />
      ) : null}
      {collection ? (
        <RequiredPropertiesDialog
          collection={collection}
          keys={required}
          open={goingIn !== null}
          onOpenChange={(open) => {
            if (!open) setGoingIn(null);
          }}
          onConfirm={(values) => {
            if (goingIn) putIn(goingIn, values);
            setGoingIn(null);
          }}
        />
      ) : null}

      <ConfirmDialog
        open={trashing}
        onOpenChange={setTrashing}
        title={t("collections.trashTitle")}
        description={t("collections.trashDescription")}
        confirmLabel={t("collections.trash")}
        isLoading={trash.isPending}
        destructive
        onConfirm={() => trash.mutate(collectionId)}
      />

      {collection && layoutsQuery.data?.can_configure ? (
        <LayoutsDialog
          open={layoutsOpen}
          onOpenChange={setLayoutsOpen}
          layouts={layoutsQuery.data.layouts}
          pageLooks={detailLayoutLooks}
          save={saveLayouts.mutateAsync}
          editor={gp(`${collectionRoute(collection.initiative_id, collection.id)}/layouts`)}
        />
      ) : null}
    </div>
  );
}
