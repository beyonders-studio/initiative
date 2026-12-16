import { useCallback, useMemo } from "react";
import { useTranslation } from "react-i18next";

import { ToolCard } from "@/components/tools/ToolCard";
import { LAYOUT_NAMESPACES } from "@/hooks/useLayoutEnv";
import { usePluginToolRows } from "@/hooks/usePluginToolRows";
import { useToolLayouts } from "@/hooks/useToolLayouts";
import { useCommunityPath } from "@/lib/communityUrl";
import {
  describingField,
  fieldValue,
  type InstalledTool,
  type ToolRow,
  type ToolTable,
  toolLayoutTarget,
  toolPluginRowRoute,
} from "@/lib/toolPlugins";
import type {
  ToolIndexCreateDialogProps,
  ToolIndexEntry,
  ToolIndexList,
} from "@/pages/community/tools/ToolIndexPage";
import type { TranslateFn } from "@/types/i18n";
import { sameJson } from "@/ui/layouts/editing";
import { type ItemPreview, type LayoutEnv, withDisplays } from "@/ui/layouts/fields";
import { laidOutLists, shippedLists } from "@/ui/layouts/layoutSet";
import { type LayoutContext, type LayoutNode, LayoutTree } from "@/ui/layouts/tree";

import { AddToolRowDialog } from "./AddToolRowDialog";
import { toolFields } from "./toolFields";

const entries = new Map<string, ToolIndexEntry>();

/** Whether `nodes` place the field `id`. */
const places = (nodes: readonly LayoutNode[], id: string): boolean =>
  nodes.some(
    (node) => (node.type === "field" && node.props?.field === id) || places(node.children ?? [], id)
  );

/** `node` without the fields `taken` names, and without a group left empty. */
const without = (node: LayoutNode, taken: ReadonlySet<string>): LayoutNode | null => {
  if (node.type === "field") return taken.has(String(node.props?.field)) ? null : node;
  if (!node.children) return node;
  const children = node.children.flatMap((child) => without(child, taken) ?? []);
  return children.length > 0 ? { ...node, children } : null;
};

/**
 * The tool's card for each of its rows, as every tool's list draws its cards
 * ({@link ToolCard}), filled from the card its first list of cards lays out in
 * this initiative: an `items` part leading it is the picture across the top,
 * its `name` the card's heading, its describing field the description under
 * it and its `tags` the tags; anything else it places sits between those and
 * the tags, as the kit draws it.
 */
const useToolCards = (tool: InstalledTool, table: ToolTable, initiativeId: number) => {
  const { t, i18n } = useTranslation(["plugins", "common", ...LAYOUT_NAMESPACES]);
  const communityPath = useCommunityPath();
  const layouts = useToolLayouts(toolLayoutTarget(table.kind, initiativeId, null)).data;
  const list = useMemo(
    () =>
      laidOutLists(shippedLists(table.layouts.lists), layouts).find(
        (each) => !each.hidden && each.definition.card
      ),
    [table, layouts]
  );
  const view = useMemo<LayoutContext<ToolRow>>(() => {
    const envOf = (of: ToolTable): LayoutEnv<ToolRow> => ({
      t: t as TranslateFn,
      communityPath,
      itemHref: (row) => communityPath(toolPluginRowRoute(initiativeId, of.kind, row.id)),
    });
    // Each item table under it by its key, as an `items` part names it.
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
      fields: withDisplays(toolFields(table, i18n.language), list?.definition.displays),
      variant: "card",
      env: {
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
      },
    };
  }, [t, communityPath, initiativeId, tool, table, list, i18n.language]);
  return useCallback(
    (row: ToolRow) => {
      const parts = (list?.definition.card as LayoutNode | null | undefined)?.children ?? [];
      const [first, ...rest] = parts;
      const preview = first?.type === "items" ? first : null;
      const body = preview ? rest : parts;
      const description = describingField(table, body);
      const taken = new Set(["name", "tags", ...(description ? [description.key] : [])]);
      const others = body.flatMap((node) => without(node, taken) ?? []);
      const said = description ? fieldValue(row, description) : null;
      return (
        <ToolCard
          to={toolPluginRowRoute(row.initiative_id, table.kind, row.id)}
          name={row.name}
          description={typeof said === "string" ? said : null}
          tags={places(body, "tags") ? row.tags : []}
          preview={
            preview ? (
              <div aria-hidden className="min-h-24 border-b bg-muted/40 p-3">
                <LayoutTree node={preview} item={row} view={view} />
              </div>
            ) : null
          }
        >
          {others.length > 0 ? (
            <LayoutTree node={{ type: "stack", children: others }} item={row} view={view} />
          ) : null}
        </ToolCard>
      );
    },
    [list, table, view]
  );
};

/**
 * A tool plug-in's tool, as the index page lists it: a page of its own rows
 * in an initiative, narrowed, sorted and paged by the server as a built-in
 * tool's are, drawn as every tool's cards from the card its table declares,
 * and added to with the dialog its detail lays out. One entry per table while
 * it is declared the same, so a refresh of the installs keeps the page's
 * hooks and an open add dialog.
 */
export const pluginIndexEntry = (tool: InstalledTool, table: ToolTable): ToolIndexEntry => {
  const known = entries.get(table.kind);
  if (known?.laidOut && sameJson([...known.laidOut.tool.tables], [...tool.tables])) return known;
  const CreateDialog = ({
    open,
    onOpenChange,
    initiativeId,
    onSuccess,
  }: ToolIndexCreateDialogProps) => (
    <AddToolRowDialog
      open={open}
      onOpenChange={onOpenChange}
      table={table}
      initiativeId={initiativeId}
      onAdded={onSuccess}
    />
  );
  const entry: ToolIndexEntry = {
    useList: (initiativeId, filters): ToolIndexList => {
      // A tool plug-in's rows are all an initiative's.
      const initiative = initiativeId ?? 0;
      const query = usePluginToolRows(table, {
        initiative_id: initiative,
        ...filters.view,
        sort: filters.sort,
        search: filters.list.search,
        tag_ids: filters.list.tag_ids,
        page: filters.page,
        page_size: filters.pageSize,
      });
      const cardOf = useToolCards(tool, table, initiative);
      const rows = useMemo(
        () => (query.data?.items ?? []).map((row) => ({ ...row, card: cardOf(row) })),
        [query.data, cardOf]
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
    },
    text: {
      create: "tool.create",
      noMatches: "tool.noMatches",
      emptyTitle: "tool.empty",
      emptyBody: "tool.emptyBody",
      createFirst: "tool.createFirst",
      search: "filters.search",
    },
    CreateDialog,
    laidOut: { tool, table },
  };
  entries.set(table.kind, entry);
  return entry;
};
