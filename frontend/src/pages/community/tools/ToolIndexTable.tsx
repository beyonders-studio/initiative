/**
 * A tool's index list drawn as a table: the columns every tool's rows share —
 * name, last change, tags and the initiative's properties — and after them the
 * ones the tool adds through its `TOOL_INDEX` entry. The server sorts, so the
 * sortable columns are named by the field the list endpoint sorts on.
 */

import { Link } from "@tanstack/react-router";
import type { ColumnVisibilityState, SortingState } from "@tanstack/react-table";
import { type ReactNode, useMemo } from "react";
import { useTranslation } from "react-i18next";

import type { Tool } from "@/api/generated/initiativeAPI.schemas";
import { UnreadDot } from "@/components/notifications/UnreadDot";
import { TagBadgeList } from "@/components/tags/TagBadge";
import { BookmarkButton } from "@/components/tools/BookmarkButton";
import { RowFolderPath } from "@/components/tools/folders/FolderPath";
import { PinButton } from "@/components/tools/PinButton";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import type { GridToggleOptions } from "@/hooks/useGridSelection";
import { useProperties, useTagDefinitions } from "@/hooks/useProperties";
import { useUnreadTree } from "@/hooks/useUnreadTree";
import { useCommunityPath } from "@/lib/communityUrl";
import { toolDetailRoute, toolRouteSegment } from "@/lib/tools";
import { Checkbox } from "@/ui/checkbox";
import { DataTable, type DataTableRowWrapperProps } from "@/ui/data-table";
import type { AppColumnDef } from "@/ui/lib/table";
import { buildPropertyColumns, propertyColumnIds } from "@/ui/properties/propertyColumns";
import { RelativeTime } from "@/ui/relative-time";
import { SortHeader } from "@/ui/sort-icon";

import type { ToolIndexRow } from "./ToolIndexPage";
import { SortableRow, ToolIndexDragHandle } from "./ToolIndexSortable";

/** The list fields a table header sorts by, as its column ids. */
export const TABLE_SORT_FIELDS: ReadonlySet<string> = new Set(["name", "updated_at"]);

/** Where a tool's table keeps the reader's order and its hidden columns. */
/** Where an older release kept a tool table's order and columns on the
 *  device, read once into a person's view of the list. */
export const toolTableStorageKey = (tool: Tool, what: "order" | "columns") =>
  `initiative-${toolRouteSegment(tool)}-${what}`;

/** The slice of {@link useGridSelection} the table's checkboxes drive. */
interface TableSelection {
  active: boolean;
  selectedIds: Set<number>;
  toggle: (row: ToolIndexRow, options?: GridToggleOptions) => void;
  setMany: (rows: readonly ToolIndexRow[], selected: boolean) => void;
}

type ToolIndexTableProps = {
  tool: Tool;
  /** Null for the community's own rows, which carry no properties. */
  initiativeId: number | null;
  rows: ToolIndexRow[];
  /** The tool's own columns, after the shared ones (its entry's `table`). */
  useColumns?: () => AppColumnDef<ToolIndexRow>[];
  /** The columns a layout shows, in its order, in place of the shared ones
   *  and the tool's own; one named `name` has the shared name's cells. */
  laidOut?: AppColumnDef<ToolIndexRow>[];
  /** Opens a row followed by its name here instead of on its page; a click
   *  that asks for a new tab or window still goes there. */
  onOpen?: (row: ToolIndexRow) => void;
  /** Mounts only the rows near the view, for a list that keeps loading as
   *  it is scrolled. */
  virtualize?: boolean;
  /** Whether a row carries its pin: not on a list of templates, which are
   *  never pinned. */
  pinnable?: boolean;
  /** What a right click or a long press on a row opens. */
  rowMenu?: (row: ToolIndexRow) => ReactNode;
  /** Whether its rows are dragged into order, each by a handle at its start:
   *  for a table drawn in a `SortableList`. */
  reorderable?: boolean;
  /** Draws each row, for one dragged elsewhere. */
  rowWrapper?: (props: DataTableRowWrapperProps<ToolIndexRow>) => ReactNode;
  selection: TableSelection;
  sorting: SortingState;
  onSortingChange: (sorting: SortingState) => void;
  /** The columns this person has shown or hidden, from their view. */
  columnVisibility: ColumnVisibilityState;
  onColumnVisibilityChange: (
    next: ColumnVisibilityState | ((prev: ColumnVisibilityState) => ColumnVisibilityState)
  ) => void;
};

const sortableRow = (props: DataTableRowWrapperProps<ToolIndexRow>) => <SortableRow {...props} />;

const NO_COLUMNS: AppColumnDef<ToolIndexRow>[] = [];
const useNoColumns = () => NO_COLUMNS;

export const ToolIndexTable = ({
  tool,
  initiativeId,
  rows,
  useColumns = useNoColumns,
  laidOut,
  onOpen,
  virtualize,
  pinnable = true,
  rowMenu,
  reorderable = false,
  rowWrapper,
  selection,
  sorting,
  onSortingChange,
  columnVisibility: keptColumns,
  onColumnVisibilityChange: setColumnVisibility,
}: ToolIndexTableProps) => {
  const { t } = useTranslation("common");
  const columns = useColumns();
  const gp = useCommunityPath();
  const communityId = useActiveCommunityId();
  const unread = useUnreadTree();

  // What a row holds beside its tags' chips: the tags that hold a value and
  // reach it (the community's alone outside an initiative), and its tool's
  // properties, as a file holds its collections'.
  const valued = useTagDefinitions({ initiativeId, enabled: !laidOut }).data;
  const owned = useProperties({
    initiativeId: initiativeId ?? undefined,
    enabled: !laidOut && initiativeId !== null,
  }).data;
  const definitions = useMemo(() => [...(owned ?? []), ...(valued ?? [])], [owned, valued]);
  // Property columns start hidden; the column menu turns them on.
  const hiddenByDefault = useMemo(() => propertyColumnIds(definitions), [definitions]);
  // A property column nobody chose about starts hidden.
  const columnVisibility = useMemo(
    () => ({
      ...Object.fromEntries(hiddenByDefault.map((id) => [id, false])),
      ...keptColumns,
    }),
    [hiddenByDefault, keptColumns]
  );

  // The selection object is rebuilt every render; the columns depend on its
  // parts, so the headers are not remounted under a click.
  const { active, selectedIds, toggle, setMany } = selection;
  const allSelected = rows.length > 0 && rows.every((row) => selectedIds.has(row.id));
  const someSelected = rows.some((row) => selectedIds.has(row.id));

  const tableColumns = useMemo<AppColumnDef<ToolIndexRow>[]>(() => {
    const name: AppColumnDef<ToolIndexRow> = {
      id: "name",
      accessorKey: "name",
      header: ({ column }) => <SortHeader column={column} label={t("name")} />,
      cell: ({ row }) => (
        <div className="flex min-w-[220px] items-center gap-2 sm:min-w-0">
          {row.original.mark}
          <div className="min-w-0">
            <Link
              to={gp(toolDetailRoute(tool, row.original.initiative_id, row.original.id))}
              className="font-medium text-primary hover:underline"
              onClick={(event) => {
                if (!onOpen || event.metaKey || event.ctrlKey || event.shiftKey) return;
                event.preventDefault();
                onOpen(row.original);
              }}
            >
              {row.original.name}
            </Link>
            <RowFolderPath
              tool={tool}
              initiativeId={row.original.initiative_id}
              folderId={row.original.folder_id}
            />
          </div>
          {unread.hasResource(communityId, tool, row.original.id) ? <UnreadDot /> : null}
          <BookmarkButton
            tool={tool}
            entityId={row.original.id}
            name={row.original.name}
            initiativeId={row.original.initiative_id}
            iconSize="sm"
            className="-my-1.5"
          />
          {pinnable ? (
            <PinButton
              tool={tool}
              entityId={row.original.id}
              initiativeId={row.original.initiative_id}
              iconSize="sm"
              className="-my-1.5"
            />
          ) : null}
        </div>
      ),
      enableSorting: true,
      enableHiding: false,
      // For a virtualized table's fixed layout, which shares out spare width
      // by size: the widest column, and wide enough for the name's minimum on
      // a narrow screen.
      size: 240,
    };
    return [
      ...(reorderable
        ? [
            {
              id: "drag",
              header: () => null,
              cell: () => <ToolIndexDragHandle label={t("reorder.label")} iconSize="sm" />,
              enableSorting: false,
              enableHiding: false,
              size: 44,
            } satisfies AppColumnDef<ToolIndexRow>,
          ]
        : []),
      ...(active
        ? [
            {
              id: "select",
              header: () => (
                <Checkbox
                  checked={allSelected || (someSelected && "indeterminate")}
                  onCheckedChange={(value) => setMany(rows, value === true)}
                  aria-label={t("selectAll")}
                />
              ),
              cell: ({ row }) => (
                <Checkbox
                  checked={selectedIds.has(row.original.id)}
                  // Shift extends from the last row clicked, as on the cards.
                  onClick={(event) => {
                    event.preventDefault();
                    toggle(row.original, { extend: event.shiftKey });
                  }}
                  aria-label={t("selectRow")}
                />
              ),
              enableSorting: false,
              enableHiding: false,
              size: 40,
            } satisfies AppColumnDef<ToolIndexRow>,
          ]
        : []),
      ...(laidOut
        ? laidOut.map((column) =>
            // The name cell is the shared one; the layout's header names it.
            column.id === "name" ? { ...name, header: column.header ?? name.header } : column
          )
        : ([
            name,
            {
              id: "updated_at",
              accessorKey: "updated_at",
              header: ({ column }) => (
                <SortHeader column={column} label={t("toolIndex.lastUpdated")} />
              ),
              cell: ({ row }) => (
                <div className="min-w-[100px] sm:min-w-0">
                  <RelativeTime date={row.original.updated_at} className="text-muted-foreground" />
                </div>
              ),
              enableSorting: true,
            },
            {
              id: "tags",
              header: t("toolIndex.tags"),
              cell: ({ row }) =>
                row.original.tags?.length ? (
                  <TagBadgeList tags={row.original.tags} tagHref={(tag) => gp(`/tags/${tag.id}`)} />
                ) : (
                  <span className="text-muted-foreground text-sm">—</span>
                ),
              size: 150,
              enableSorting: false,
            },
            ...buildPropertyColumns<ToolIndexRow>(
              definitions,
              (row) => row.properties,
              (row) => row.tags
            ),
            ...columns,
          ] satisfies AppColumnDef<ToolIndexRow>[])),
    ];
  }, [
    active,
    selectedIds,
    toggle,
    setMany,
    allSelected,
    someSelected,
    rows,
    t,
    gp,
    tool,
    unread,
    communityId,
    definitions,
    columns,
    laidOut,
    onOpen,
    pinnable,
    reorderable,
  ]);

  return (
    <DataTable
      columns={tableColumns}
      data={rows}
      columnVisibility={columnVisibility}
      onColumnVisibilityChange={setColumnVisibility}
      enableColumnVisibilityDropdown
      manualSorting
      sorting={sorting}
      onSortingChange={onSortingChange}
      enableResetSorting
      getRowId={(row) => String(row.id)}
      enableVirtualization={virtualize}
      rowWrapper={reorderable ? sortableRow : rowWrapper}
      rowMenu={rowMenu}
    />
  );
};
