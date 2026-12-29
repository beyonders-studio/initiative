import { closestCenter, DndContext, type DragEndEvent } from "@dnd-kit/core";
import {
  rectSortingStrategy,
  SortableContext,
  verticalListSortingStrategy,
} from "@dnd-kit/sortable";
import type { SortingState } from "@tanstack/react-table";
import { Pencil } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import type { CounterLook, PropertySummary } from "@/api/generated/initiativeAPI.schemas";
import { computeMidpoint } from "@/components/tools/projects/taskOrdering";
import { SubscribeButton } from "@/components/tools/SubscribeButton";
import { itemSaves } from "@/hooks/useFieldSave";
import type { GridToggleOptions } from "@/hooks/useGridSelection";
import { LAYOUT_NAMESPACES } from "@/hooks/useLayoutEnv";
import {
  pluginToolRowSaves,
  usePluginToolRow,
  usePluginToolSteps,
  useUpdatePluginToolRow,
} from "@/hooks/usePluginToolRows";
import { useToolLayouts } from "@/hooks/useToolLayouts";
import { useCommunityPath } from "@/lib/communityUrl";
import {
  type InstalledTool,
  type ToolRow,
  type ToolTable,
  toolLayoutTarget,
  toolPluginRowRoute,
  toolText,
} from "@/lib/toolPlugins";
import type { TranslateFn } from "@/types/i18n";
import { Card, CardContent } from "@/ui/card";
import { ContextMenuArea } from "@/ui/context-menu";
import { DataTable } from "@/ui/data-table";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/ui/dialog";
import { DropdownMenuItem } from "@/ui/dropdown-menu";
import { fieldColumn } from "@/ui/layouts/columns";
import { DetailLayoutView } from "@/ui/layouts/DetailLayoutView";
import type { StoredRegions } from "@/ui/layouts/detailLayout";
import { indexPaths } from "@/ui/layouts/draft";
import { type ItemPreview, type LayoutEnv, withDisplays } from "@/ui/layouts/fields";
import { detailLayoutOf, type ListView } from "@/ui/layouts/layoutSet";
import { sortedItems } from "@/ui/layouts/presets";
import {
  type LayoutContext,
  type LayoutNode,
  LayoutTree,
  namesField,
  tinted,
  tintOf,
} from "@/ui/layouts/tree";
import { colorInk } from "@/ui/lib/colors";
import { useDragSensors } from "@/ui/lib/useDragSensors";
import { cn } from "@/ui/lib/utils";
import { CounterFocusDialog } from "@/ui/properties/CounterFocus";
import { useSteppedCount } from "@/ui/properties/PropertyValueCell";
import { withinBounds } from "@/ui/properties/propertyHelpers";

import { SelectableGridItem } from "../SelectableGridItem";
import { ITEM_CARD_PARTS, ItemCard, ItemMenu } from "./ItemCard";
import { RowActions, RowContextMenu } from "./RowActions";
import { toolDetail } from "./toolDetail";
import { toolFields } from "./toolFields";

/** What a grid draws where its layout names no card: the row's name. */
export const NAME_CARD: LayoutNode = {
  type: "card",
  children: [{ type: "field", props: { field: "name" } }],
};

/**
 * A table's rows, drawn as one of its lists says: a grid, rows or a masonry
 * wall of its card, or a table of its columns, each field in its kind's look
 * and each scale or counter as the list's `displays` say. A row's name opens
 * its page. They are drawn in `sorting`'s order, a view that never moves the
 * rows' own order; a table's headers change it. A counter steps where its
 * reader may change the row, and a card's `items` part previews the first
 * items under its row as the list read them (`include_preview`). With
 * `editing`, as the layout editor draws them, each part of the card is marked
 * and nothing steps.
 *
 * An item table's rows, on the page of the row they sit under, are drawn as
 * the built-in tools drew theirs: tiles or rows, each card in its tint, its
 * counter large between its buttons, with a handle that drags it while no
 * sort is picked and a menu that opens its counter full screen, runs its
 * actions, edits it in a dialog, duplicates it and deletes it. A right click
 * or a long press on a row opens its menu.
 */
export const ToolRows = <R extends ToolRow>({
  tool,
  table,
  list,
  rows,
  initiativeId,
  parentId,
  sorting,
  onSortingChange,
  editing = false,
  selection,
}: {
  tool: InstalledTool;
  table: ToolTable;
  list: ListView;
  rows: R[];
  initiativeId: number;
  /** The row whose page lists them, for an item table's. */
  parentId?: number;
  sorting: SortingState;
  onSortingChange: (sorting: SortingState) => void;
  editing?: boolean;
  /** Picking cards out of a grid or a wall, as a built-in tool's list does. */
  selection?: {
    active: boolean;
    selectedIds: ReadonlySet<number>;
    toggle: (row: R, options?: GridToggleOptions) => void;
  };
}) => {
  const { t, i18n } = useTranslation(["plugins", "common", ...LAYOUT_NAMESPACES]);
  const communityPath = useCommunityPath();
  const { displays, columns: columnIds, card } = list.definition;
  const fields = useMemo(
    () => withDisplays(toolFields(table, i18n.language), displays),
    [table, i18n.language, displays]
  );
  const steps = usePluginToolSteps();
  const env = useMemo<LayoutEnv<ToolRow>>(() => {
    const envOf = (of: ToolTable): LayoutEnv<ToolRow> => ({
      t: t as TranslateFn,
      communityPath,
      itemHref: (row) => communityPath(toolPluginRowRoute(initiativeId, of.kind, row.id)),
      ...(editing ? {} : { stepCounter: steps(of) }),
    });
    // Each item table under it by its key, as a card's `items` part names it.
    const previews = new Map(
      table.items.flatMap((kind) => {
        const items = tool.tables.get(kind);
        if (!items) return [];
        const fields = withDisplays(
          toolFields(items, i18n.language),
          items.layouts.lists[0]?.displays
        );
        return [[kind.split(".")[0], { kind, fields, env: envOf(items) }] as const];
      })
    );
    return {
      ...envOf(table),
      itemPreview: (row, key): ItemPreview | null => {
        const preview = previews.get(key);
        const items = preview && row.preview?.[preview.kind];
        return items
          ? {
              items,
              fields: preview.fields as ItemPreview["fields"],
              env: preview.env as LayoutEnv,
            }
          : null;
      },
    };
  }, [t, communityPath, initiativeId, tool, table, editing, steps, i18n.language]);
  const sorted = useMemo(
    () => sortedItems(rows, sorting, fields, i18n.language) as R[],
    [rows, sorting, fields, i18n.language]
  );
  const columns = useMemo(
    () =>
      list.kind === "table"
        ? (columnIds ?? ["name"]).flatMap((id) => {
            const field = fields.get(id);
            return field ? [fieldColumn(field, env, { sortFn: "alphanumeric" })] : [];
          })
        : [],
    [list.kind, columnIds, fields, env]
  );
  const node = (card as LayoutNode | null | undefined) ?? NAME_CARD;
  // An item table's tiles and rows draw their name and counters their own way.
  const shape =
    table.parent !== null && (list.kind === "grid" || list.kind === "rows") ? list.kind : null;
  const view = useMemo<LayoutContext<ToolRow>>(
    () => ({
      fields,
      variant: "card",
      env,
      editing: editing ? indexPaths(node) : undefined,
      ...(shape ? { parts: ITEM_CARD_PARTS } : {}),
    }),
    [fields, env, editing, node, shape]
  );

  // Another row's item, listed under this one, is managed under its own.
  const rowMenu = (row: ToolRow) => (
    <RowContextMenu
      table={table}
      row={row}
      to={toolPluginRowRoute(initiativeId, table.kind, row.id)}
      elsewhere={parentId !== undefined && row.parent_id !== parentId}
    />
  );
  const menuOf = (key: string) => {
    const row = sorted.find((each) => String(each.id) === key);
    return row ? rowMenu(row) : null;
  };

  if (list.kind === "table") {
    return (
      <DataTable
        columns={columns}
        data={sorted}
        getRowId={(row) => String(row.id)}
        rowMenu={editing ? undefined : rowMenu}
        manualSorting
        sorting={sorting}
        onSortingChange={onSortingChange}
      />
    );
  }
  if (shape) {
    return (
      <ItemCards
        table={table}
        shape={shape}
        node={node}
        view={view}
        rows={sorted}
        initiativeId={initiativeId}
        parentId={parentId}
        sorted={sorting.length > 0}
        editing={editing}
      />
    );
  }
  const cardOf = (row: R) => {
    const tint = tintOf(node.props?.tint, row, fields);
    return (
      <Card className="h-full" style={tint ? tinted(tint) : undefined}>
        <CardContent className="space-y-2 p-4">
          <LayoutTree node={node} item={row} view={view} />
        </CardContent>
      </Card>
    );
  };
  const drawn = (row: R) =>
    selection ? (
      <SelectableGridItem
        active={selection.active}
        selected={selection.selectedIds.has(row.id)}
        onToggle={(options) => selection.toggle(row, options)}
        label={row.name}
      >
        {cardOf(row)}
      </SelectableGridItem>
    ) : (
      cardOf(row)
    );
  // A wall lets each card stand as tall as it is; a grid lines them up, each
  // as wide as a built-in tool's card, and rows stand one under another.
  const cards =
    list.kind === "masonry" ? (
      <ul className="columns-2xs gap-3">
        {sorted.map((row) => (
          <li key={row.id} data-menu-item={row.id} className="mb-3 break-inside-avoid">
            {drawn(row)}
          </li>
        ))}
      </ul>
    ) : (
      <ul className={list.kind === "rows" ? "space-y-2" : "grid grid-cols-fill-60/3 gap-3"}>
        {sorted.map((row) => (
          <li key={row.id} data-menu-item={row.id}>
            {drawn(row)}
          </li>
        ))}
      </ul>
    );
  return editing ? cards : <ContextMenuArea menu={menuOf}>{cards}</ContextMenuArea>;
};

/**
 * An item table's rows as tiles or rows of cards, in the order they were
 * dragged into while no sort is picked, with the one counter full screen,
 * the one item edited and the one removed that a card's menu asked for.
 */
const ItemCards = ({
  table,
  shape,
  node,
  view,
  rows,
  initiativeId,
  parentId,
  sorted,
  editing,
}: {
  table: ToolTable;
  shape: "grid" | "rows";
  node: LayoutNode;
  view: LayoutContext<ToolRow>;
  rows: ToolRow[];
  initiativeId: number;
  parentId: number | undefined;
  /** A sort is picked, so the rows are not in their own order. */
  sorted: boolean;
  editing: boolean;
}) => {
  const { t, i18n } = useTranslation(["plugins", "common"]);
  const sensors = useDragSensors();
  const update = useUpdatePluginToolRow(table.kind);
  // The order just dragged into, shown until the list is read again.
  const [moved, setMoved] = useState<number[] | null>(null);
  useEffect(() => setMoved(null), [rows]);
  const ordered = moved ? moved.flatMap((id) => rows.find((row) => row.id === id) ?? []) : rows;
  const [fullScreen, setFullScreen] = useState<number | null>(null);
  const [edited, setEdited] = useState<number | null>(null);
  // The first counter a card shows: the one its menu opens full screen.
  const counter = table.fields.find(
    (field) => field.kind === "counter" && namesField(node, field.key)
  );
  const field = counter ? view.fields.get(counter.key) : undefined;
  const tintOfRow = (row: ToolRow) => tintOf(node.props?.tint, row, view.fields);
  const setCount = (row: ToolRow) => (key: string, count: number) =>
    update.mutate({ rowId: row.id, fields: { [key]: count } });
  const name = toolText(table.name, i18n.language);

  // A row of another parent, listed as part of this one, keeps its place in
  // its own parent's order and comes after this one's own.
  const isOwn = (row: ToolRow) => row.parent_id === parentId;
  // What its ⋯ and a right click on it offer.
  const menuOptions = (row: ToolRow) => ({
    to: toolPluginRowRoute(initiativeId, table.kind, row.id),
    onFullScreen: counter ? () => setFullScreen(row.id) : undefined,
    onEdit: () => setEdited(row.id),
    elsewhere: !isOwn(row),
  });

  const drop = ({ active, over }: DragEndEvent) => {
    if (!over || active.id === over.id) return;
    const own = ordered.filter(isOwn);
    const from = own.findIndex((row) => String(row.id) === active.id);
    const to = own.findIndex((row) => String(row.id) === over.id);
    const dragged = own[from];
    if (!dragged || to === -1) return;
    const rest = own.filter((row) => row !== dragged);
    const position = computeMidpoint(rest, to);
    rest.splice(to, 0, dragged);
    setMoved([...rest, ...ordered.filter((row) => !isOwn(row))].map((row) => row.id));
    const before = rest[to - 1];
    const after = rest[to + 1];
    if ((!before || before.position < position) && (!after || position < after.position)) {
      update.mutate({ rowId: dragged.id, position });
      return;
    }
    // Rows sharing a position leave no room between them: the list is
    // numbered again in the order it now has.
    rest.forEach((row, index) => {
      if (row.position !== index) update.mutate({ rowId: row.id, position: index });
    });
  };

  const focused = rows.find((row) => row.id === fullScreen);
  const editedRow = rows.find((row) => row.id === edited);
  const cards = (
    <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={drop}>
      <SortableContext
        items={ordered.map((row) => String(row.id))}
        strategy={shape === "grid" ? rectSortingStrategy : verticalListSortingStrategy}
      >
        <div className={shape === "grid" ? "grid grid-cols-fill-36/5 gap-3" : "space-y-2"}>
          {ordered.map((row) => (
            <ItemCard
              key={row.id}
              row={row}
              shape={shape}
              node={node}
              view={view}
              tint={tintOfRow(row)}
              canMove={!editing && !sorted && isOwn(row) && row.can.edit}
              counterAt={counter?.key ?? null}
              setCount={setCount(row)}
              menu={(fg, light) =>
                editing ? null : (
                  <ItemMenu
                    table={table}
                    row={row}
                    fg={fg}
                    light={light}
                    language={i18n.language}
                    {...menuOptions(row)}
                  />
                )
              }
            />
          ))}
        </div>
      </SortableContext>
    </DndContext>
  );
  return (
    <>
      {editing ? (
        cards
      ) : (
        <ContextMenuArea
          menu={(key) => {
            const row = ordered.find((each) => String(each.id) === key);
            return row ? <RowContextMenu table={table} row={row} {...menuOptions(row)} /> : null;
          }}
        >
          <div>{cards}</div>
        </ContextMenuArea>
      )}
      {field && focused ? (
        <FullScreen
          // One row's: a step still on its way stays with the row it was for.
          key={focused.id}
          row={focused}
          summary={field.value(focused) as PropertySummary}
          look={field.displayOf?.(focused) ?? field.display}
          view={view}
          tint={tintOfRow(focused)}
          setCount={setCount(focused)}
          editLabel={t("tool.item.edit", { name })}
          onEdit={() => {
            setFullScreen(null);
            setEdited(focused.id);
          }}
          onClose={() => setFullScreen(null)}
          navigation={{
            index: ordered.indexOf(focused),
            total: ordered.length,
            onMove: (by) => {
              const index = ordered.indexOf(focused);
              setFullScreen(ordered[(index + by + ordered.length) % ordered.length]?.id ?? null);
            },
          }}
        />
      ) : null}
      {editedRow ? (
        <EditItem
          table={table}
          row={editedRow}
          initiativeId={initiativeId}
          onClose={() => setEdited(null)}
        />
      ) : null}
    </>
  );
};

/** An item's counter full screen, on the item's colour, moving between the
 *  items beside it. It steps and is typed into as on its card. */
const FullScreen = ({
  row,
  summary,
  look,
  view,
  tint,
  setCount,
  editLabel,
  onEdit,
  onClose,
  navigation,
}: {
  row: ToolRow;
  summary: PropertySummary;
  look: string | undefined;
  view: LayoutContext<ToolRow>;
  tint: string | undefined;
  setCount: (key: string, count: number) => void;
  editLabel: string;
  onEdit: () => void;
  onClose: () => void;
  navigation: { index: number; total: number; onMove: (by: 1 | -1) => void };
}) => {
  const onStep = view.env.stepCounter?.(row, summary) ?? null;
  const { count, settings, step } = useSteppedCount(summary, onStep ?? (() => Promise.resolve([])));
  const key = summary.key ?? "";
  return (
    <CounterFocusDialog
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      counter={{
        count: String(count),
        step: String(settings.step),
        min: settings.min === null ? null : String(settings.min),
        max: settings.max === null ? null : String(settings.max),
        look: (look ?? settings.look) as CounterLook,
      }}
      name={row.name}
      color={tint ?? null}
      textColor={colorInk(tint)}
      disabled={!onStep}
      onStep={step}
      onCommit={(typed) => {
        const typedCount = Number(typed);
        if (Number.isFinite(typedCount)) setCount(key, typedCount);
      }}
      onReset={onStep ? () => setCount(key, withinBounds(settings, settings.initial)) : undefined}
      actions={(className) => (
        // On the counter's colour, as the rest of the full screen is.
        <SubscribeButton
          kind={row.kind}
          entityId={row.id}
          className={cn(className, "[&_svg]:size-5 [&_svg]:text-current")}
        />
      )}
      menuItems={
        row.can.edit ? (
          <DropdownMenuItem onSelect={onEdit}>
            <Pencil className="h-4 w-4" />
            {editLabel}
          </DropdownMenuItem>
        ) : null
      }
      navigation={navigation}
    />
  );
};

/** An item in a dialog, drawn as the place it is listed in lays its page
 *  out, each field saved on its own. */
const EditItem = ({
  table,
  row: listed,
  initiativeId,
  onClose,
}: {
  table: ToolTable;
  row: ToolRow;
  initiativeId: number;
  onClose: () => void;
}) => {
  const { t, i18n } = useTranslation("plugins");
  // The listed row until its own read, which its saves show on, answers.
  const row = usePluginToolRow(table.kind, listed.id).data ?? listed;
  const detail = useMemo(() => toolDetail(table, i18n.language), [table, i18n.language]);
  const layouts = useToolLayouts(toolLayoutTarget(table.kind, initiativeId, listed.parent_id));
  const saves = useMemo(
    () => itemSaves(pluginToolRowSaves(table.kind), listed.id),
    [table.kind, listed.id]
  );
  const title = t("tool.item.edit", { name: toolText(table.name, i18n.language) });
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <DialogContent className="sm:max-w-3xl">
        <DialogTitle className="sr-only">{title}</DialogTitle>
        <DialogDescription className="sr-only">{row.name}</DialogDescription>
        <DetailLayoutView
          detail={detail}
          item={row}
          layout={detailLayoutOf(layouts.data, table.kind) as StoredRegions | null}
          context={{
            readOnly: !row.can.edit,
            initiativeId,
            saves,
            actions: <RowActions table={table} row={row} language={i18n.language} />,
          }}
        />
      </DialogContent>
    </Dialog>
  );
};
