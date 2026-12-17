import { FileText, LayoutList as LayoutsIcon, Plus } from "lucide-react";
import { type ReactNode, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { ToolListToolbar } from "@/components/tools/ToolListToolbar";
import { ToolPresetSelect } from "@/components/tools/ToolPresetSelect";
import { ToolViewFilter } from "@/components/tools/ToolViewFilter";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { layoutViewSpec, useListView, viewKey } from "@/hooks/useListView";
import { usePluginToolRows } from "@/hooks/usePluginToolRows";
import { useSaveLayouts, useToolLayouts } from "@/hooks/useToolLayouts";
import { useCommunityPath } from "@/lib/communityUrl";
import {
  type InstalledTool,
  type ToolTable,
  toolLayoutTarget,
  toolPluginLayoutsRoute,
  toolText,
} from "@/lib/toolPlugins";
import { type ToolView, toolViewParams } from "@/lib/tools";
import type { TranslateFn } from "@/types/i18n";
import { Button } from "@/ui/button";
import { DropdownMenuItem } from "@/ui/dropdown-menu";
import { sameJson } from "@/ui/layouts/editing";
import { LayoutsDialog } from "@/ui/layouts/LayoutList";
import { laidOutLists, shippedLists } from "@/ui/layouts/layoutSet";
import { listLayoutLooks } from "@/ui/layouts/looks";
import { fieldSorting, presetName, presetsOf } from "@/ui/layouts/presets";
import { CardGridSkeleton, SkeletonRegion } from "@/ui/page-skeletons";
import { StatusMessage } from "@/ui/status-message";

import { AddToolRowDialog } from "./AddToolRowDialog";
import { ToolRows } from "./ToolRows";

type ListView = ReturnType<typeof useListView>;

/**
 * The lists a tool plug-in's table declares where its rows are listed, each
 * as that place laid it out or as shipped, and the one this person picked in
 * `listView`; its presets, which sort it; and the dialog its layouts are
 * changed from. The tool's own rows' page (`ToolIndexPage`) and an item
 * table's rows under a row both list through it; with no table, a built-in
 * tool's page, it lists nothing.
 */
export const useToolLists = (
  table: ToolTable | null,
  initiativeId: number,
  parentId: number | null,
  listView: Pick<ListView, "layout" | "rememberLayout" | "sorting" | "setSorting">
) => {
  const { t, i18n } = useTranslation(["plugins", "layouts", "projects"]);
  const gp = useCommunityPath();
  const kind = table?.kind;
  const target = useMemo(
    () => (kind ? toolLayoutTarget(kind, initiativeId, parentId) : null),
    [kind, initiativeId, parentId]
  );
  const layouts = useToolLayouts(target);
  const save = useSaveLayouts(target ?? { tool: "" });
  const [open, setOpen] = useState(false);
  const declared = table?.layouts.lists;
  const lists = useMemo(
    () =>
      declared
        ? laidOutLists(shippedLists(declared), layouts.data).filter((each) => !each.hidden)
        : [],
    [declared, layouts.data]
  );
  const list =
    lists.find((each) => each.kind === listView.layout) ??
    lists.find((each) => each.is_default) ??
    lists[0];
  // Its presets sort it as a view: the rows keep their own order.
  const presets = useMemo(
    () => presetsOf(list?.definition, { shipped: [], read: () => null, sorting: fieldSorting }),
    [list]
  );
  const active = presets.find((preset) => sameJson(preset.sorting, listView.sorting)) ?? null;
  const configurable = table && layouts.data?.can_configure ? layouts.data : null;
  const sorts = presets.map((preset) => ({
    slug: preset.slug,
    name: presetName(preset, t as TranslateFn, i18n.language),
  }));
  const pick = (slug: string) => {
    const picked = presets.find((preset) => preset.slug === slug);
    if (picked) listView.setSorting(picked.sorting);
  };
  return {
    list,
    /** Its presets as plain choices, for a menu of its own. */
    sorts,
    activeSort: active?.slug ?? null,
    pickSort: pick,
    /** Back to the order people drag, where a sort is picked. */
    unsort: listView.sorting.length > 0 ? () => listView.setSorting([]) : null,
    view:
      lists.length > 1 && list
        ? {
            value: list.kind,
            onChange: listView.rememberLayout,
            label: t("layouts:views"),
            options: lists.map((each) => ({
              value: each.kind,
              label: t(listLayoutLooks[each.kind].labelKey as never),
              icon: listLayoutLooks[each.kind].icon,
            })),
          }
        : undefined,
    presetSelect:
      presets.length > 0 ? (
        <ToolPresetSelect
          presets={sorts}
          activeSlug={active?.slug ?? null}
          onSelect={pick}
          label={t("projects:presets.label")}
          placeholder={t("projects:presets.placeholder")}
        />
      ) : null,
    menuItem: configurable ? (
      <DropdownMenuItem onSelect={() => setOpen(true)}>
        <LayoutsIcon className="h-4 w-4" />
        {t("layouts:tab")}
      </DropdownMenuItem>
    ) : undefined,
    dialog:
      table && configurable ? (
        <LayoutsDialog
          open={open}
          onOpenChange={setOpen}
          layouts={configurable.layouts}
          pageLooks={{
            [table.kind]: {
              icon: FileText,
              labelKey: "",
              label: t("tool.layout.name", { name: toolText(table.name, i18n.language) }),
            },
          }}
          save={save.mutateAsync}
          editor={gp(toolPluginLayoutsRoute(initiativeId, table.kind, parentId))}
        />
      ) : null,
  };
};

/**
 * The rows of an item table under one row, on that row's page: every one of
 * them or its archived ones, in the list this person picked of those it
 * declares, sorted by the preset they picked; and adding one, which stays on
 * the page. With no table, the hooks it calls read nothing.
 */
export const useItems = (
  table: ToolTable | null,
  initiativeId: number,
  parentId: number,
  canCreate: boolean
) => {
  const communityId = useActiveCommunityId();
  const kind = table?.kind ?? "";
  const [view, setView] = useState<ToolView>("active");
  const rows = usePluginToolRows(
    { kind, items: table?.items ?? [] },
    { parent_id: parentId, ...toolViewParams(kind, view) },
    { enabled: table !== null }
  );
  // How many are put away, so the way to them shows only where there are any.
  const archived = usePluginToolRows(
    { kind, items: [] },
    { parent_id: parentId, ...toolViewParams(kind, "archived"), page_size: 1 },
    { enabled: table !== null }
  );
  const [adding, setAdding] = useState(false);
  const listView = useListView(
    useMemo(
      () => layoutViewSpec(communityId, viewKey("tool", kind, parentId), () => undefined),
      [communityId, kind, parentId]
    )
  );
  return {
    table,
    initiativeId,
    parentId,
    view,
    setView,
    rows,
    archivedCount: archived.data?.total_count ?? 0,
    // Nothing is made into the archive.
    canAdd: canCreate && view !== "archived",
    adding,
    setAdding,
    listView,
    lists: useToolLists(table, initiativeId, parentId, listView),
  };
};

type Items = ReturnType<typeof useItems>;

/** An item table's rows as `items` reads them, `empty` where there are none
 *  to show, and its add dialog. */
export const ItemList = ({
  tool,
  table,
  items,
  empty,
}: {
  tool: InstalledTool;
  table: ToolTable;
  items: Items;
  empty: ReactNode;
}) => {
  const { t } = useTranslation(["plugins", "common"]);
  const { rows, lists, listView } = items;
  return (
    <>
      {rows.isLoading ? (
        <SkeletonRegion>
          <CardGridSkeleton count={3} />
        </SkeletonRegion>
      ) : rows.isError || !rows.data ? (
        <StatusMessage title={t("tool.loadError")} onRetry={() => void rows.refetch()} />
      ) : rows.data.items.length === 0 ? (
        items.view === "archived" ? (
          <p className="rounded-lg border border-dashed p-8 text-center text-muted-foreground text-sm">
            {t("common:toolIndex.emptyArchivedBody")}
          </p>
        ) : (
          empty
        )
      ) : (
        lists.list && (
          <ToolRows
            tool={tool}
            table={table}
            list={lists.list}
            rows={rows.data.items}
            initiativeId={items.initiativeId}
            parentId={items.parentId}
            sorting={listView.sorting}
            onSortingChange={listView.setSorting}
          />
        )
      )}
      {lists.dialog}
      {items.canAdd ? (
        <AddToolRowDialog
          open={items.adding}
          onOpenChange={items.setAdding}
          table={table}
          initiativeId={items.initiativeId}
          parentId={items.parentId}
          onAdded={() => items.setAdding(false)}
        />
      ) : null}
    </>
  );
};

/** The way to an item table's archived rows and back, where it has any. */
export const ArchivedItems = ({ items }: { items: Items }) =>
  items.table && (items.archivedCount > 0 || items.view === "archived") ? (
    <ToolViewFilter tool={items.table.kind} value={items.view} onChange={items.setView} />
  ) : null;

/**
 * An item table's rows under a row that is itself an item, with the control
 * row every tool's list has above them.
 */
export const ItemRows = ({
  tool,
  table,
  initiativeId,
  parentId,
  canCreate,
}: {
  tool: InstalledTool;
  table: ToolTable;
  initiativeId: number;
  parentId: number;
  canCreate: boolean;
}) => {
  const { t, i18n } = useTranslation("plugins");
  const items = useItems(table, initiativeId, parentId, canCreate);
  return (
    <div className="space-y-4">
      <ToolListToolbar
        leading={
          <div className="flex items-center gap-2">
            <ToolViewFilter tool={table.kind} value={items.view} onChange={items.setView} />
            {items.lists.presetSelect}
          </div>
        }
        view={items.lists.view}
        menuItems={items.lists.menuItem}
        trailing={
          items.canAdd ? (
            <Button size="sm" onClick={() => items.setAdding(true)}>
              <Plus className="h-4 w-4" />
              {t("tool.item.add", { name: toolText(table.name, i18n.language) })}
            </Button>
          ) : null
        }
      />
      <ItemList
        tool={tool}
        table={table}
        items={items}
        empty={
          <p className="rounded-lg border border-dashed p-8 text-center text-muted-foreground text-sm">
            {t("tool.empty")}
          </p>
        }
      />
    </div>
  );
};
