/**
 * A tool plug-in's own row on its page, drawn as every tool's page is: the
 * header with its crumb, its Settings, its name and its description, the
 * chest with its status, the switch between its items' lists, adding one,
 * sorting them and its own actions, then its tags; its items; and the links
 * and the comments every tool's page has.
 */

import { ArrowDownUp, MoreHorizontal, Plus } from "lucide-react";
import { useTranslation } from "react-i18next";

import { ToolCommentsPanel } from "@/components/comments/ToolCommentsPanel";
import { ToolRelationsPanel } from "@/components/entities/ToolRelationsPanel";
import { useRegisterPrimaryCreateAction } from "@/components/navigation/CreateActionContext";
import { ToolChest, ToolChestSegment } from "@/components/tools/ToolChest";
import { ToolPageHeader } from "@/components/tools/ToolPageHeader";
import { itemSaves } from "@/hooks/useFieldSave";
import { useReadOnOpen } from "@/hooks/useNotifications";
import { type useItemMode, useRecordOpen } from "@/hooks/usePersonalItems";
import { pluginToolRowSaves, useUpdatePluginToolRow } from "@/hooks/usePluginToolRows";
import { useToolLayouts } from "@/hooks/useToolLayouts";
import {
  describingField,
  fieldValue,
  type InstalledTool,
  placedFields,
  type ToolRow,
  type ToolTable,
  toolLayoutTarget,
  toolPluginListRoute,
  toolPluginSettingsRoute,
  toolText,
} from "@/lib/toolPlugins";
import { Button } from "@/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/ui/dropdown-menu";
import { ModeSwitch } from "@/ui/editor/suggestions/mode-switch";
import { DetailLayoutView } from "@/ui/layouts/DetailLayoutView";
import { at, type StoredRegions } from "@/ui/layouts/detailLayout";
import { Tabs, TabsList, TabsTrigger } from "@/ui/tabs";

import { ArchivedItems, ItemList, ItemRows, useItems } from "./ItemRows";
import { ActionIcon, useDeclaredActions, useRowHistory } from "./RowActions";
import { toolDetail } from "./toolDetail";

export const ToolInstancePage = ({
  tool,
  table,
  row,
  itemMode,
}: {
  tool: InstalledTool;
  table: ToolTable;
  row: ToolRow;
  /** How the reader has it open. */
  itemMode: ReturnType<typeof useItemMode>;
}) => {
  const { t, i18n } = useTranslation(["plugins", "common", "layouts"]);
  const language = i18n.language;
  const update = useUpdatePluginToolRow(table.kind);
  const declared = useDeclaredActions(table, row, language);
  const history = useRowHistory(table, row, language);
  useRecordOpen(table.kind, row.id);
  useReadOnOpen(table.kind, row.id);
  const editing = row.can.edit && itemMode.mode !== "viewing";
  // The words under its name: the first text field its page's header
  // places, as the initiative laid the page out or as shipped.
  const layouts = useToolLayouts(toolLayoutTarget(table.kind, row.initiative_id, null));
  const stored = layouts.data?.layouts.find((each) => each.kind === table.kind)?.definition as
    | StoredRegions
    | undefined;
  const regions = stored ?? table.layouts.detail;
  const describing = describingField(table, regions.header ?? []);
  const description = describing ? fieldValue(row, describing) : null;
  // Every other field its page places, each with its editor, under the header.
  const placed = placedFields(table, [
    ...(regions.header ?? []),
    ...(regions.main ?? []),
    ...(regions.side ?? []),
  ]).filter((field) => field !== describing);
  // Its first item table's controls sit in the chest; any others list below
  // with their own.
  const [first, ...others] = table.items.flatMap((kind) => tool.tables.get(kind) ?? []);
  const items = useItems(first ?? null, row.initiative_id, row.id, row.can.contribute);
  const itemName = first ? toolText(first.name, language) : "";
  const add = () => items.setAdding(true);
  useRegisterPrimaryCreateAction(
    first && items.canAdd ? { run: add, label: t("tool.item.add", { name: itemName }) } : null
  );
  const view = items.lists.view;
  const other = view?.options.find((option) => option.value !== view.value);
  const shown = items.rows.data?.items.length ?? 0;

  return (
    <div className="space-y-6">
      <ToolPageHeader
        tool={{
          kind: table.kind,
          label: toolText(tool.name, language),
          to: toolPluginListRoute(row.initiative_id, tool.kind),
        }}
        initiativeId={row.initiative_id}
        starId={row.id}
        settingsTo={
          row.can.edit ? toolPluginSettingsRoute(row.initiative_id, table.kind, row.id) : undefined
        }
        title={row.name}
        onRename={editing ? (name) => update.mutateAsync({ rowId: row.id, name }) : undefined}
        modeSwitch={
          row.can.edit ? <ModeSwitch mode={itemMode.mode} onChange={itemMode.set} /> : undefined
        }
        titleExtras={
          history.item ? (
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button
                  type="button"
                  variant="outline"
                  size="icon"
                  aria-label={t("common:toolbar.moreActions")}
                >
                  <MoreHorizontal className="h-4 w-4" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">{history.item}</DropdownMenuContent>
            </DropdownMenu>
          ) : null
        }
        chest={
          <ToolChest
            tool={table.kind}
            entity={row}
            readOnly={!editing}
            kind={{
              archivable: table.kind,
              properties: pluginToolRowSaves(table.kind),
              saveTags: (tagIds) => update.mutateAsync({ rowId: row.id, tag_ids: tagIds }),
            }}
          >
            <ToolChestSegment>
              <div className="flex items-center gap-2">
                {view && other && view.options.length === 2 ? (
                  // Two lists: one button, showing the one it switches to.
                  <Button
                    variant="outline"
                    size="icon-sm"
                    onClick={() => view.onChange(other.value)}
                    aria-label={t("tool.page.showAs", { view: other.label })}
                    title={t("tool.page.showAs", { view: other.label })}
                  >
                    <other.icon className="h-4 w-4" />
                  </Button>
                ) : view ? (
                  <Tabs value={view.value} onValueChange={view.onChange} className="w-auto">
                    <TabsList aria-label={view.label} className="h-8">
                      {view.options.map((option) => (
                        <TabsTrigger
                          key={option.value}
                          value={option.value}
                          aria-label={option.label}
                          title={option.label}
                          className="px-2"
                        >
                          <option.icon className="h-4 w-4" />
                        </TabsTrigger>
                      ))}
                    </TabsList>
                  </Tabs>
                ) : null}
                {first && items.canAdd ? (
                  <Button variant="outline" size="sm" onClick={add}>
                    <Plus className="h-4 w-4" />
                    {t("tool.item.add", { name: itemName })}
                  </Button>
                ) : null}
                {items.lists.sorts.length > 0 && shown > 1 ? (
                  <DropdownMenu>
                    <DropdownMenuTrigger asChild>
                      <Button variant="outline" size="sm">
                        <ArrowDownUp className="h-4 w-4" />
                        {t("tool.page.sort")}
                      </Button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end">
                      {items.lists.sorts.map((sort) => (
                        <DropdownMenuItem
                          key={sort.slug}
                          onSelect={() => items.lists.pickSort(sort.slug)}
                        >
                          {sort.name}
                        </DropdownMenuItem>
                      ))}
                      {items.lists.unsort ? (
                        <>
                          <DropdownMenuSeparator />
                          <DropdownMenuItem onSelect={items.lists.unsort}>
                            {t("tool.page.dragOrder")}
                          </DropdownMenuItem>
                        </>
                      ) : null}
                    </DropdownMenuContent>
                  </DropdownMenu>
                ) : null}
                {declared.actions.map((action) => (
                  <Button
                    key={action.id}
                    variant="outline"
                    size="sm"
                    disabled={declared.pending}
                    onClick={() => declared.start(action)}
                  >
                    <ActionIcon action={action} />
                    {toolText(action.name, language)}
                  </Button>
                ))}
              </div>
            </ToolChestSegment>
          </ToolChest>
        }
      >
        {typeof description === "string" && description ? (
          <p className="max-w-2xl text-muted-foreground text-sm">{description}</p>
        ) : null}
      </ToolPageHeader>

      {placed.length > 0 ? (
        <DetailLayoutView
          detail={toolDetail(table, language)}
          item={row}
          // Only these: a region left out would be drawn as shipped.
          layout={{
            header: [],
            main: placed.map((field, order) =>
              at(order, { type: "field", props: { field: field.key } })
            ),
            side: [],
          }}
          context={{
            readOnly: !editing,
            initiativeId: row.initiative_id,
            saves: itemSaves(pluginToolRowSaves(table.kind), row.id),
            actions: null,
          }}
        />
      ) : null}

      {first ? (
        <div className="space-y-3">
          <ItemList
            tool={tool}
            table={first}
            items={items}
            empty={
              <div className="rounded-lg border border-dashed p-8 text-center">
                <p className="font-medium text-muted-foreground">
                  {t("tool.page.emptyTitle", { name: row.name })}
                </p>
                <p className="mt-1 text-muted-foreground text-sm">{t("tool.page.emptyBody")}</p>
                {items.canAdd ? (
                  <Button className="mt-4" onClick={add}>
                    <Plus className="h-4 w-4" />
                    {t("tool.item.add", { name: itemName })}
                  </Button>
                ) : null}
              </div>
            }
          />
          <ArchivedItems items={items} />
        </div>
      ) : null}
      {others.map((items) => (
        <ItemRows
          key={items.kind}
          tool={tool}
          table={items}
          initiativeId={row.initiative_id}
          parentId={row.id}
          canCreate={row.can.contribute}
        />
      ))}

      <ToolRelationsPanel tool={table.kind} entity={row} canEdit={editing} entityTitle={row.name} />
      <ToolCommentsPanel tool={table.kind} entity={row} />
      {declared.dialog}
      {history.sheet}
    </div>
  );
};
