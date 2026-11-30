import { useEffect, useMemo, useRef } from "react";
import { useTranslation } from "react-i18next";

import { ActorKind, type PluginToolRowCreate } from "@/api/generated/initiativeAPI.schemas";
import { setProperties } from "@/api/generated/properties/properties";
import records from "@/api/generated/tools.json";
import { invalidate, q } from "@/api/query-keys";
import { AddItemDialog } from "@/components/layouts/AddItemDialog";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { itemSaves } from "@/hooks/useFieldSave";
import { pluginToolRowSaves, useCreatePluginToolRow } from "@/hooks/usePluginToolRows";
import {
  fieldChanges,
  fieldStart,
  fieldValue,
  type ToolRow,
  type ToolTable,
  toolText,
  withChange,
} from "@/lib/toolPlugins";
import type { DialogProps } from "@/types/dialog";
import { sameJson } from "@/ui/layouts/editing";

import { toolDetail } from "./toolDetail";

/** A row of `table` not yet added, each field shown as the server starts it. */
export const blankRow = (table: ToolTable, initiativeId: number): ToolRow => ({
  kind: table.kind,
  id: 0,
  community_id: 0,
  initiative_id: initiativeId,
  parent_id: null,
  name: "",
  position: 0,
  ...fieldChanges(table.fields.map((field) => [field, fieldStart(table.fields, field)])),
  created_by: null,
  created_by_kind: ActorKind.member,
  created_by_install: null,
  archived_at: null,
  can: { edit: true, contribute: true, delete: true, share: true, export: true, unarchive: true },
  comments_enabled: true,
  grants: [],
  tags: [],
  properties: [],
  created_at: "",
  updated_at: "",
  preview: null,
});

/** The fields `item` holds otherwise than `blank`: the ones the person set. */
export const setOn = (
  table: ToolTable,
  blank: ToolRow,
  item: ToolRow
): Required<Pick<PluginToolRowCreate, "fields" | "people">> =>
  fieldChanges(
    table.fields
      .filter((field) => !sameJson(fieldValue(item, field), fieldValue(blank, field)))
      .map((field) => [field, fieldValue(item, field)])
  );

/**
 * Adding a row to a plug-in's table, drawn as the detail layout it declared
 * lays a row out, each field with its kind's editor. Nothing is saved until
 * Add, which makes it in the initiative or under the row it is an item of.
 */
export const AddToolRowDialog = ({
  open,
  onOpenChange,
  table,
  initiativeId,
  parentId,
  onAdded,
}: DialogProps & {
  table: ToolTable;
  initiativeId: number;
  /** The row it is an item of; none for one of the tool's own. */
  parentId?: number;
  onAdded: (made: ToolRow) => void;
}) => {
  const { t, i18n } = useTranslation("plugins");
  const detail = useMemo(() => toolDetail(table, i18n.language), [table, i18n.language]);
  const blank = useMemo(() => blankRow(table, initiativeId), [table, initiativeId]);
  // A colour the server would pick is picked here, from the same palette, so
  // the one shown is the one it gets: a fresh one each time it opens.
  const start = useMemo(
    () =>
      open
        ? withChange(
            blank,
            fieldChanges(
              table.fields
                .filter((field) => field.kind === "color" && field.default === "random")
                .map((field) => [
                  field,
                  records.colors[Math.floor(Math.random() * records.colors.length)] ?? null,
                ])
            )
          )
        : blank,
    [open, table, blank]
  );
  // While it is being added its fields' saves change the draft alone.
  const saves = useMemo(() => itemSaves(pluginToolRowSaves(table.kind), 0), [table.kind]);
  const create = useCreatePluginToolRow(table.kind);
  const communityId = useActiveCommunityId();
  // A row made whose properties did not save is kept while the dialog is
  // open, so trying again sets only them.
  const made = useRef<ToolRow | null>(null);
  useEffect(() => {
    if (open) made.current = null;
  }, [open]);
  return (
    <AddItemDialog
      open={open}
      onOpenChange={onOpenChange}
      detail={detail}
      blank={start}
      context={{ readOnly: false, initiativeId, saves, actions: null }}
      // Drawn as the plug-in declared it.
      layouts={() => null}
      title={t(parentId === undefined ? "tool.create" : "tool.item.add", {
        name: toolText(table.name, i18n.language),
      })}
      ready={(row) => row.name.trim() !== ""}
      // Only what the person set is sent, so the server starts the rest.
      create={async ({ item, properties }) => {
        made.current ??= await create.mutateAsync({
          name: item.name.trim(),
          ...setOn(table, blank, item),
          ...(item.tags.length > 0 ? { tag_ids: item.tags.map((tag) => tag.id) } : {}),
          ...(parentId === undefined ? { initiative_id: initiativeId } : { parent_id: parentId }),
        });
        const row = made.current;
        // Its values of the initiative's properties are set once it exists.
        if (properties.length > 0) {
          await setProperties(communityId, table.kind, row.id, { values: properties });
          void invalidate(q.pluginToolRows());
        }
        return row;
      }}
      onAdded={onAdded}
    />
  );
};
