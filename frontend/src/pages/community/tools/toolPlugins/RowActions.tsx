/**
 * What can be done with a row of a tool plug-in: its table's declared actions,
 * which the tool's own page offers as buttons and an item's menus list, its
 * version history, and for an item what every tool's items have, each offered
 * as the row's `can` allows it. An item is shared as its tool is; archiving
 * puts it away and takes it back out; deleting puts it in the trash with what
 * is under it.
 */

import { useNavigate } from "@tanstack/react-router";
import {
  Archive,
  ArchiveRestore,
  Copy,
  Maximize2,
  MoreHorizontal,
  Pencil,
  Trash2,
} from "lucide-react";
import { type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";

import { useVersionHistoryMenu } from "@/components/tools/history/VersionHistory";
import {
  CopyLinkEntry,
  HistoryEntry,
  menuGroups,
  OpenEntries,
  SubscribeEntry,
} from "@/components/tools/ItemMenuEntries";
import { useToolItemMenu } from "@/components/tools/ToolItemMenu";
import { useArchiveEntity, useUnarchiveEntity } from "@/hooks/useArchive";
import { useFieldRestore } from "@/hooks/useHistory";
import {
  pluginToolRowSaves,
  useDeletePluginToolRow,
  useDuplicatePluginToolRow,
  useRunPluginToolAction,
} from "@/hooks/usePluginToolRows";
import { useCommunityPath } from "@/lib/communityUrl";
import { toast } from "@/lib/mascotToast";
import {
  fieldChange,
  fieldChanges,
  fieldStart,
  fieldValue,
  type ToolActionDecl,
  type ToolRow,
  type ToolTable,
  toolPluginIcon,
  toolPluginRowRoute,
  toolText,
  withChange,
} from "@/lib/toolPlugins";
import { Button } from "@/ui/button";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import { ContextMenuContent } from "@/ui/context-menu";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/ui/dropdown-menu";
import { Label } from "@/ui/label";

import { ToolFieldInput } from "./toolDetail";

/**
 * The actions a row's table declares, as whoever may change the row runs
 * them: `start` asks first for the params one names, or what its `confirm`
 * says, in `dialog`, then runs it once, never twice at a time. `items` are
 * the same as a menu's entries.
 */
export const useDeclaredActions = (table: ToolTable, row: ToolRow, language: string) => {
  const run = useRunPluginToolAction(table.kind);
  const [asking, setAsking] = useState<ToolActionDecl | null>(null);
  // The answers to its params, as the row would hold them.
  const [answers, setAnswers] = useState<ToolRow>(row);
  const params = (asking?.params ?? []).flatMap((key) =>
    table.fields.filter((field) => field.key === key)
  );
  const go = (action: ToolActionDecl, onSuccess?: () => void) => {
    if (run.isPending) return;
    const given = (action.params ?? []).flatMap((key) =>
      table.fields
        .filter((field) => field.key === key)
        .map((field) => [field, fieldValue(answers, field)] as const)
    );
    run.mutate(
      { rowId: row.id, actionId: action.id, ...(given.length > 0 ? fieldChanges(given) : {}) },
      { onSuccess }
    );
  };
  const start = (action: ToolActionDecl) => {
    if (action.confirm || action.params?.length) {
      // Each param starts as a new row's field would.
      setAnswers(
        withChange(
          row,
          fieldChanges(
            table.fields
              .filter((field) => action.params?.includes(field.key))
              .map((field) => [field, fieldStart(table.fields, field)])
          )
        )
      );
      setAsking(action);
    } else {
      go(action);
    }
  };
  const actions = row.can.edit ? table.actions : [];
  return {
    actions,
    items: actions.map((action) => (
      <DropdownMenuItem key={action.id} disabled={run.isPending} onSelect={() => start(action)}>
        <ActionIcon action={action} />
        {toolText(action.name, language)}
      </DropdownMenuItem>
    )),
    start,
    pending: run.isPending,
    dialog: (
      <ConfirmDialog
        open={asking !== null}
        onOpenChange={(open) => {
          if (!open) setAsking(null);
        }}
        title={asking ? toolText(asking.name, language) : ""}
        description={asking?.confirm ? toolText(asking.confirm, language) : undefined}
        confirmLabel={asking ? toolText(asking.name, language) : ""}
        isLoading={run.isPending}
        onConfirm={(event) => {
          // It closes once the action has run.
          event.preventDefault();
          if (asking) go(asking, () => setAsking(null));
        }}
      >
        {params.length > 0 ? (
          <div className="space-y-4">
            {params.map((field) => {
              const label = toolText(field.name, language);
              const id = `action-param-${field.key}`;
              return (
                <div key={field.key} className="space-y-1.5">
                  <Label htmlFor={id}>{label}</Label>
                  <ToolFieldInput
                    id={id}
                    field={field}
                    row={answers}
                    label={label}
                    value={fieldValue(answers, field)}
                    onChange={(value) =>
                      setAnswers((held) => withChange(held, fieldChange(field, value)))
                    }
                    initiativeId={row.initiative_id}
                    canOpen={{ tool: table.kind, id: row.id }}
                  />
                </div>
              );
            })}
          </div>
        ) : null}
      </ConfirmDialog>
    ),
  };
};

/** A declared action's icon, as the tool's own icon is drawn. */
export const ActionIcon = ({ action }: { action: ToolActionDecl }) => {
  const Icon = action.icon ? toolPluginIcon(action.icon) : null;
  return Icon ? <Icon className="h-4 w-4" aria-hidden /> : null;
};

/** A row's version history: what it held, each declared field named as the
 *  plug-in names it, and put back as a change to that field. */
export const useRowHistory = (table: ToolTable, row: ToolRow, language: string) => {
  const fields = new Map(table.fields.map((field) => [field.key, field]));
  const restore = useFieldRestore(
    pluginToolRowSaves(table.kind),
    row.id,
    ({ name: restored, tag_ids, ...columns }) => ({
      ...(typeof restored === "string" ? { name: restored } : {}),
      ...(Array.isArray(tag_ids) ? { tag_ids: tag_ids as number[] } : {}),
      ...fieldChanges(
        Object.entries(columns).flatMap(([key, value]) => {
          const field = fields.get(key);
          return field ? [[field, value] as const] : [];
        })
      ),
    })
  );
  return useVersionHistoryMenu({
    kind: table.kind,
    item: row,
    canEdit: row.can.edit,
    initiativeId: row.initiative_id,
    save: restore,
    label: (column) => {
      const field = fields.get(column);
      return field ? toolText(field.name, language) : undefined;
    },
  });
};

export interface RowMenuOptions {
  /** Where it opens, community-relative, for a list's menu: Open leads
   *  there, and Version history opens its page with it showing. */
  to?: string;
  /** Its page's own Version history (`useRowHistory`'s `item`). */
  history?: ReactNode;
  /** Where its card shows a counter: that counter full screen. */
  onFullScreen?: () => void;
  /** On its card: the item in a dialog. */
  onEdit?: () => void;
  /** Listed under another row as part of this one: it is copied, put away
   *  and deleted under its own. */
  elsewhere?: boolean;
}

/**
 * What can be done with an item, the same from the ⋯ on its card, the ⋯ on
 * its page and a right click on it in a list: its counter full screen, its
 * table's actions, Edit, Duplicate and Version history; Subscribe and Copy
 * link; Archive and Delete, which leads back to the row it sits under. Each
 * as a built-in tool's item offers it: archiving is an edit, and the way back
 * out is its own answer while the tool it is in is archived, and an edit
 * while that tool is live and only the row is put away. An item is copied
 * and deleted as it is changed.
 */
export const useRowMenu = (
  table: ToolTable,
  row: ToolRow,
  language: string,
  { to, history, onFullScreen, onEdit, elsewhere = false }: RowMenuOptions = {}
): { items: ReactNode; dialogs: ReactNode } => {
  const { t } = useTranslation(["plugins", "common"]);
  const navigate = useNavigate();
  const gp = useCommunityPath();
  const declared = useDeclaredActions(table, row, language);
  const [deleting, setDeleting] = useState(false);

  const name = row.name || toolText(table.name, language);
  const archived = row.archived_at !== null;
  const archive = useArchiveEntity({
    onSuccess: () => toast.success(t("common:toolSettings.archive.archived", { name })),
  });
  const unarchive = useUnarchiveEntity({
    onSuccess: () => toast.success(t("common:toolSettings.archive.unarchived", { name })),
  });
  const duplicate = useDuplicatePluginToolRow(table.kind, {
    onSuccess: () => toast.success(t("common:subToolDuplicate.done")),
  });
  const remove = useDeletePluginToolRow(table.kind, {
    onSuccess: () => {
      toast.success(t("common:toolSettings.deleted", { name }));
      setDeleting(false);
      // Back to the row it is an item of.
      if (table.parent !== null && row.parent_id !== null) {
        void navigate({
          to: gp(toolPluginRowRoute(row.initiative_id, table.parent, row.parent_id)),
        });
      }
    },
  });
  const canArchive = !elsewhere && (archived ? row.can.unarchive || row.can.edit : row.can.edit);

  const items = menuGroups([
    to ? [<OpenEntries key="open" to={to} />] : [],
    [
      onFullScreen ? (
        <DropdownMenuItem key="fullScreen" onSelect={onFullScreen}>
          <Maximize2 />
          {t("tool.item.fullScreen")}
        </DropdownMenuItem>
      ) : null,
      ...declared.items,
      onEdit && row.can.edit ? (
        <DropdownMenuItem key="edit" onSelect={onEdit}>
          <Pencil />
          {t("tool.item.edit", { name: toolText(table.name, language) })}
        </DropdownMenuItem>
      ) : null,
      !elsewhere && row.can.contribute ? (
        <DropdownMenuItem
          key="duplicate"
          disabled={duplicate.isPending}
          onSelect={() => duplicate.mutate(row.id)}
        >
          <Copy />
          {t("common:subToolDuplicate.action")}
        </DropdownMenuItem>
      ) : null,
      to && row.can.edit ? <HistoryEntry key="history" to={to} /> : history,
    ],
    [
      <SubscribeEntry key="subscribe" kind={row.kind} id={row.id} />,
      <CopyLinkEntry key="link" kind={row.kind} id={row.id} />,
    ],
    [
      canArchive && archived ? (
        <DropdownMenuItem
          key="unarchive"
          disabled={unarchive.isPending}
          onSelect={() => unarchive.mutate({ entityType: row.kind, entityId: row.id })}
        >
          <ArchiveRestore />
          {t("common:toolSettings.archive.unarchive")}
        </DropdownMenuItem>
      ) : canArchive ? (
        <DropdownMenuItem
          key="archive"
          className="text-destructive"
          disabled={archive.isPending}
          onSelect={() => archive.mutate({ entityType: row.kind, entityId: row.id })}
        >
          <Archive />
          {t("common:toolSettings.archive.archive")}
        </DropdownMenuItem>
      ) : null,
      !elsewhere && row.can.contribute ? (
        <DropdownMenuItem
          key="delete"
          className="text-destructive"
          onSelect={() => setDeleting(true)}
        >
          <Trash2 />
          {t("common:delete")}
        </DropdownMenuItem>
      ) : null,
    ],
  ]);

  const dialogs = (
    <>
      {declared.dialog}
      <ConfirmDialog
        open={deleting}
        onOpenChange={setDeleting}
        title={t("common:toolSettings.deleteConfirmTitle", { name })}
        description={t("common:toolSettings.deleteConfirmDescription")}
        confirmLabel={t("common:delete")}
        onConfirm={() => remove.mutate(row.id)}
        isLoading={remove.isPending}
        destructive
      />
    </>
  );
  return { items, dialogs };
};

/** A tool's own row in a list: every tool's menu, its table's actions first. */
const ToolRowContextMenu = ({ table, row, to }: { table: ToolTable; row: ToolRow; to: string }) => {
  const { i18n } = useTranslation();
  const declared = useDeclaredActions(table, row, i18n.language);
  const { items, dialogs } = useToolItemMenu(table.kind, row, { to, own: declared.items });
  return (
    <>
      <ContextMenuContent>{items}</ContextMenuContent>
      {dialogs}
      {declared.dialog}
    </>
  );
};

const ItemContextMenu = ({
  table,
  row,
  ...options
}: { table: ToolTable; row: ToolRow } & RowMenuOptions) => {
  const { i18n } = useTranslation();
  const { items, dialogs } = useRowMenu(table, row, i18n.language, options);
  return (
    <>
      <ContextMenuContent>{items}</ContextMenuContent>
      {dialogs}
    </>
  );
};

/** A row's right-click menu in a list, for a {@link ContextMenuArea}: a tool's
 *  own row's as every tool's, an item's as its card's ⋯. */
export const RowContextMenu = (
  props: { table: ToolTable; row: ToolRow; to: string } & RowMenuOptions
) =>
  props.table.parent === null ? <ToolRowContextMenu {...props} /> : <ItemContextMenu {...props} />;

/** What can be done with an item from its page: its menu, with its history. */
export const RowActions = ({
  table,
  row,
  language,
}: {
  table: ToolTable;
  row: ToolRow;
  language: string;
}) => {
  const { t } = useTranslation("plugins");
  const history = useRowHistory(table, row, language);
  const { items, dialogs } = useRowMenu(table, row, language, { history: history.item });
  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="outline" size="icon-sm" aria-label={t("tool.actions")}>
            <MoreHorizontal className="h-4 w-4" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end">{items}</DropdownMenuContent>
      </DropdownMenu>
      {history.sheet}
      {dialogs}
    </>
  );
};
