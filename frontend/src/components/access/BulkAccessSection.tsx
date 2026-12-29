import { Copy, Shield, Tags, Trash2 } from "lucide-react";
import { type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";

import type { ContentKind, FileType, TagSummary } from "@/api/generated/initiativeAPI.schemas";
import {
  type BulkAccessItem,
  BulkEditAccessDialog,
} from "@/components/access/BulkEditAccessDialog";
import { useBulkExport } from "@/components/exports/BulkExportButton";
import { BulkEditTagsDialog } from "@/components/shared/BulkEditTagsDialog";
import { menuGroups } from "@/components/tools/ItemMenuEntries";
import { useDuplicateTools } from "@/hooks/toolHooks";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { doneBefore, useDeleteMany } from "@/hooks/useBulk";
import { toast } from "@/lib/mascotToast";
import { everyCan } from "@/lib/permissions";
import { Button } from "@/ui/button";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import { ContextMenuContent } from "@/ui/context-menu";
import { DropdownMenuItem } from "@/ui/dropdown-menu";
import { SelectionBar } from "@/ui/selection-bar";

/** The slice of {@link useGridSelection} this section drives. */
interface GridSelectionLike<T> {
  active: boolean;
  selectedItems: T[];
  exit: () => void;
}

/** A selected row, as the bulk actions read it. */
type BulkItem = BulkAccessItem & {
  tags?: TagSummary[] | null;
  /** A file's type, which decides the formats it exports to. */
  file_type?: FileType;
};

interface BulkAccessSectionProps<T extends BulkItem> {
  /** The grid selection driving this page's cards. Its state stays on the page. */
  selection: GridSelectionLike<T>;
  /** The tool being listed, a built-in tool or a tool plug-in's kind —
   *  routes every bulk endpoint. */
  tool: string;
  /** Invalidate the tool's list caches after a successful change. */
  invalidate: () => void;
  /** The page's own actions, before the shared ones; null where the viewer
   *  may not take one. */
  actions?: (PageBulkAction | null)[];
}

/** A page's own action on its selection: its bar's button and its menu's
 *  item (keyed), with the dialog they open. A destructive one goes last in
 *  the menu, with Delete. */
export interface PageBulkAction {
  button: ReactNode;
  item: ReactNode;
  dialog?: ReactNode;
  destructive?: boolean;
}

/** One of the selection's actions, as its bar's button and its menu's item. */
interface BulkAction {
  key: string;
  icon: ReactNode;
  label: string;
  run: () => void;
  /** The viewer may do it to every selected item. */
  can: boolean;
  /** Why not, on the bar's dimmed button. */
  why: string;
  pending?: boolean;
  destructive?: boolean;
}

/**
 * The bulk actions shared by the tool-list pages, for the items selected:
 * tags, duplicate, delete and access, each offered only when the viewer may
 * do it to every selected item. The bar shows them while selecting, after the
 * page's own actions and export, dimming what can't be done and saying why;
 * `menu`, for a right click on a picked item, holds only what can (null when
 * nothing can). An archived item's sharing cannot change, so a selection
 * holding one says so. The dialogs they open are drawn outside both.
 */
export function useBulkAccess<T extends BulkItem>({
  selection,
  tool,
  invalidate,
  actions: given = [],
}: BulkAccessSectionProps<T>): { bar: ReactNode; menu: ReactNode; dialogs: ReactNode } {
  const { t } = useTranslation(["access", "common"]);
  const own = given.filter((action): action is PageBulkAction => action !== null);
  const communityId = useActiveCommunityId();
  const [accessOpen, setAccessOpen] = useState(false);
  const [tagsOpen, setTagsOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const items = selection.selectedItems;
  const count = items.length;
  const ids = items.map((item) => item.id);
  const archived = items.some((item) => item.archived_at);
  // Duplicating and tagging both ask for edit on every selected item.
  const canEdit = count > 0 && everyCan(items, "edit");
  const canDelete = count > 0 && everyCan(items, "delete");
  const canShare = count > 0 && everyCan(items, "share");
  // Read is enough to copy a template; anything else needs edit.
  const canDuplicate = count > 0 && items.every((item) => item.is_template || item.can.edit);

  const exporting = useBulkExport({ tool, items });
  const duplicate = useDuplicateTools(tool, {
    onSuccess: (copies) => {
      toast.success(t("common:bulkActions.duplicated", { count: copies.length }));
      selection.exit();
    },
  });
  const remove = useDeleteMany(tool, {
    onSuccess: ({ updated_count: count }) => {
      toast.success(t("common:bulkActions.deleted", { count }));
      selection.exit();
    },
    // Some went through before it stopped: the list has changed under the
    // selection, so it starts again from the refreshed list.
    onError: (error) => {
      if (doneBefore(error).size > 0) selection.exit();
    },
  });

  const bulkActions: BulkAction[] = [
    {
      key: "tags",
      icon: <Tags />,
      label: t("common:bulkActions.editTags"),
      run: () => setTagsOpen(true),
      can: canEdit,
      why: t("common:bulkActions.needEdit"),
    },
    {
      key: "duplicate",
      icon: <Copy />,
      label: t("common:bulkActions.duplicate"),
      run: () => duplicate.mutate(ids),
      can: canDuplicate,
      why: t("common:bulkActions.needEdit"),
      pending: duplicate.isPending,
    },
    {
      key: "delete",
      icon: <Trash2 />,
      label: t("common:delete"),
      run: () => setDeleteOpen(true),
      can: canDelete,
      why: t("common:bulkActions.needDelete"),
      pending: remove.isPending,
      destructive: true,
    },
    {
      key: "access",
      icon: <Shield />,
      label: t("bulkBar.editAccess"),
      run: () => setAccessOpen(true),
      can: canShare,
      why: t(archived ? "bulkBar.archived" : "bulkBar.needManage"),
    },
  ];

  const bar = selection.active ? (
    <SelectionBar label={t("bulkBar.selected", { count })}>
      {own.map((action) => action.button)}
      {exporting.button}
      {bulkActions.map((action) => (
        <Button
          key={action.key}
          variant={action.destructive ? "destructive" : "outline"}
          size="sm"
          onClick={action.run}
          pending={action.pending}
          disabled={!action.can}
          title={count > 0 && !action.can ? action.why : undefined}
        >
          {action.icon}
          {action.label}
        </Button>
      ))}
      <Button variant="ghost" size="sm" onClick={selection.exit}>
        {t("common:cancel")}
      </Button>
    </SelectionBar>
  ) : null;

  const entry = (action: BulkAction) => (
    <DropdownMenuItem
      key={action.key}
      className={action.destructive ? "text-destructive" : undefined}
      disabled={action.pending}
      onSelect={action.run}
    >
      {action.icon}
      {action.label}
    </DropdownMenuItem>
  );
  // Delete last, apart from the rest.
  const groups = menuGroups([
    [
      ...own.filter((action) => !action.destructive).map((action) => action.item),
      exporting.item,
      ...bulkActions.filter((action) => action.can && !action.destructive).map(entry),
    ],
    [
      ...own.filter((action) => action.destructive).map((action) => action.item),
      ...bulkActions.filter((action) => action.can && action.destructive).map(entry),
    ],
  ]);
  const menu = groups.length ? <ContextMenuContent>{groups}</ContextMenuContent> : null;

  const dialogs = (
    <>
      {own.map((action) => action.dialog)}
      {exporting.wizard}
      <ConfirmDialog
        open={deleteOpen}
        onOpenChange={setDeleteOpen}
        title={t("common:bulkActions.deleteConfirm", { count })}
        confirmLabel={t("common:delete")}
        destructive
        onConfirm={() => remove.mutate(ids)}
      />
      <BulkEditTagsDialog
        open={tagsOpen}
        onOpenChange={setTagsOpen}
        items={items}
        targetType={tool as ContentKind}
        communityId={communityId}
        onInvalidate={invalidate}
        onSuccess={selection.exit}
      />
      <BulkEditAccessDialog
        open={accessOpen}
        onOpenChange={setAccessOpen}
        items={items}
        resourceType={tool}
        invalidate={invalidate}
        onSuccess={selection.exit}
      />
    </>
  );

  return { bar, menu, dialogs };
}
