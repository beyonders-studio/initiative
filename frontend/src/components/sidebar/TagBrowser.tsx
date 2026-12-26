import { Link } from "@tanstack/react-router";
import { CircleChevronRight, Pencil, Trash2 } from "lucide-react";
import { createContext, memo, useCallback, useContext, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  type InitiativeRead,
  SearchEntityType,
  type TagRead,
  type TagSummary,
} from "@/api/generated/initiativeAPI.schemas";
import { InitiativeHeader } from "@/components/sidebar/InitiativeHeader";
import { TagEditDialog, TagMenuItems } from "@/components/tags/TagMenu";
import { doneBefore, useDeleteMany } from "@/hooks/useBulk";
import { useCanManageTag } from "@/hooks/useCanManageTag";
import { useStoredOpen } from "@/hooks/useStoredOpen";
import { useDeleteTag } from "@/hooks/useTags";
import { communityPath, useCommunityPath } from "@/lib/communityUrl";
import { resolveInitiativeColor } from "@/lib/initiativeColors";
import { toast } from "@/lib/mascotToast";
import { onThing, tagRows } from "@/lib/tags";
import { buildTagTree, type TagTreeNode } from "@/lib/tagTree";
import { Button } from "@/ui/button";
import { Checkbox } from "@/ui/checkbox";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/ui/collapsible";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import { ContextMenuArea, ContextMenuContent } from "@/ui/context-menu";
import { DropdownMenuItem } from "@/ui/dropdown-menu";
import { colorCss } from "@/ui/lib/colors";
import { cn } from "@/ui/lib/utils";
import { holdsChoices } from "@/ui/properties/propertyHelpers";
import { Skeleton } from "@/ui/skeleton";

// Maximum visual indentation depth (children still render, just don't indent further)
const MAX_TAG_INDENT = 3;

/** Where the open "a/b" groups are kept, by `tagGroupKey`. */
export const TAG_GROUPS_KEY = "tag-group-collapsed-states";
/** Where the open initiatives of the tags tree are kept, by id. */
export const TAG_LEVELS_KEY = "tag-initiative-collapsed-states";

/** A group's key in `TAG_GROUPS_KEY`: its path, under its initiative's id for
 *  an initiative's tags, so two levels' "a" fold apart. */
export const tagGroupKey = (initiativeId: number | null, path: string) =>
  initiativeId === null ? path : `${initiativeId}:${path}`;

/**
 * When present, the tag tree renders in edit mode: each tag row exposes a
 * selection checkbox plus rename/delete affordances instead of a navigation
 * link. A `null` value means normal, navigable mode.
 */
interface TagEditContextValue {
  /** Whether the reader may change this tag; one they may not is only shown. */
  canManage: (tag: TagSummary) => boolean;
  selectedIds: Set<number>;
  toggleSelect: (id: number) => void;
  onEditTag: (tag: TagSummary) => void;
  onDeleteTag: (tag: TagSummary) => void;
}

const TagEditContext = createContext<TagEditContextValue | null>(null);

export interface TagBrowserProps {
  tags: TagRead[];
  /** The reader's initiatives: each holding a tag they see folds its own under
   *  the community's. */
  initiatives: InitiativeRead[];
  isLoading: boolean;
  activeCommunityId: number | null;
  /** Changing this value re-syncs the open/closed state from storage. */
  collapseKey?: number;
  /** Edit mode is controlled by the sidebar header's pencil toggle. */
  editMode?: boolean;
  /** Select-all also expands every group so the selection is visible. */
  onExpandAll?: () => void;
}

export const TagBrowser = ({
  tags,
  initiatives,
  isLoading,
  activeCommunityId,
  collapseKey,
  editMode = false,
  onExpandAll,
}: TagBrowserProps) => {
  const { t } = useTranslation(["tags", "nav", "common"]);
  const canManage = useCanManageTag(initiatives);
  // The community's tags, then each initiative's under it, each its own tree.
  const { communityTree, levels, shown } = useMemo(() => {
    const byLevel = new Map<number | null, TagSummary[]>();
    for (const tag of tags) {
      const level = byLevel.get(tag.initiative_id) ?? [];
      level.push(onThing(tag));
      byLevel.set(tag.initiative_id, level);
    }
    const held = initiatives.filter((initiative) => byLevel.has(initiative.id));
    return {
      communityTree: buildTagTree(byLevel.get(null) ?? []),
      levels: held.map((initiative) => ({
        initiative,
        tree: buildTagTree(byLevel.get(initiative.id) ?? []),
      })),
      shown: [null, ...held.map((initiative) => initiative.id)].flatMap(
        (level) => byLevel.get(level) ?? []
      ),
    };
  }, [tags, initiatives]);
  // What select-all takes: the tags shown that the reader may change.
  const selectable = useMemo(() => shown.filter(canManage), [shown, canManage]);

  const deleteTag = useDeleteTag();
  const gp = useCommunityPath();
  const [selectedIds, setSelectedIds] = useState<Set<number>>(() => new Set());

  const deleteTags = useDeleteMany(SearchEntityType.tag, {
    onSuccess: ({ updated_count: count }) => toast.success(t("manage.bulkDeleted", { count })),
    // What went through before it stopped leaves the selection.
    onError: (error) => {
      const done = doneBefore(error);
      setSelectedIds((selected) => new Set([...selected].filter((id) => !done.has(id))));
    },
  });

  // Leaving edit mode discards the selection.
  if (!editMode && selectedIds.size > 0) {
    setSelectedIds(new Set());
  }

  // Rename + recolor dialog state.
  const [renameTag, setRenameTag] = useState<TagSummary | null>(null);

  // Delete confirmation state (single row and bulk).
  const [deleteTarget, setDeleteTarget] = useState<TagSummary | null>(null);
  const [bulkDeleteOpen, setBulkDeleteOpen] = useState(false);

  const toggleSelect = useCallback((id: number) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) {
        next.delete(id);
      } else {
        next.add(id);
      }
      return next;
    });
  }, []);

  const allSelected = selectable.length > 0 && selectedIds.size === selectable.length;

  const toggleSelectAll = useCallback(() => {
    if (allSelected) {
      setSelectedIds(new Set());
      return;
    }
    setSelectedIds(new Set(selectable.map((tag) => tag.id)));
    // Expand every group so the nested selections are visible.
    onExpandAll?.();
  }, [allSelected, selectable, onExpandAll]);

  const handleSingleDelete = useCallback(async () => {
    if (!deleteTarget) return;
    const { id } = deleteTarget;
    try {
      await deleteTag.mutateAsync(id);
      setSelectedIds((prev) => {
        const next = new Set(prev);
        next.delete(id);
        return next;
      });
    } catch {
      // Error surfaced by the mutation.
    }
    setDeleteTarget(null);
  }, [deleteTarget, deleteTag]);

  const handleBulkDelete = useCallback(async () => {
    try {
      await deleteTags.mutateAsync(Array.from(selectedIds));
      setSelectedIds(new Set());
    } catch {
      // Error surfaced by the mutation; nothing was deleted.
    }
    setBulkDeleteOpen(false);
  }, [selectedIds, deleteTags]);

  const editContextValue = useMemo<TagEditContextValue | null>(
    () =>
      editMode
        ? {
            canManage,
            selectedIds,
            toggleSelect,
            onEditTag: setRenameTag,
            onDeleteTag: setDeleteTarget,
          }
        : null,
    [editMode, canManage, selectedIds, toggleSelect]
  );

  if (isLoading) {
    return (
      <div className="space-y-2 px-4">
        <Skeleton className="h-8 w-full" />
        <Skeleton className="h-8 w-full" />
        <Skeleton className="h-8 w-full" />
      </div>
    );
  }

  if (shown.length === 0) {
    return <div className="px-4 py-2 text-muted-foreground text-sm">{t("nav:noTagsCreated")}</div>;
  }

  const selectedCount = selectedIds.size;

  return (
    <div className="space-y-1">
      {editMode && (
        <div className="flex items-center justify-between gap-1">
          <Checkbox
            checked={allSelected ? true : selectedCount > 0 ? "indeterminate" : false}
            onCheckedChange={toggleSelectAll}
            aria-label={t("manage.selectAll")}
            className="ml-1"
          />
          <Button
            variant="ghost"
            size="sm"
            className="h-7 gap-1 px-2 text-destructive text-xs hover:bg-destructive/10 hover:text-destructive"
            disabled={selectedCount === 0 || deleteTag.isPending}
            onClick={() => setBulkDeleteOpen(true)}
          >
            <Trash2 className="h-3.5 w-3.5" />
            {t("manage.deleteSelected", { count: selectedCount })}
          </Button>
        </div>
      )}

      <TagEditContext.Provider value={editContextValue}>
        {/* Every row, in either mode, opens the tag's menu, whose Edit and
            Delete open the dialogs below; a picked one, the selection's. */}
        <ContextMenuArea
          menu={(key) => {
            const tag = shown.find((each) => String(each.id) === key);
            if (tag && editMode && selectedIds.has(tag.id)) {
              return (
                <ContextMenuContent>
                  <DropdownMenuItem
                    className="text-destructive"
                    onSelect={() => setBulkDeleteOpen(true)}
                  >
                    <Trash2 />
                    {t("manage.deleteSelected", { count: selectedCount })}
                  </DropdownMenuItem>
                </ContextMenuContent>
              );
            }
            return tag ? (
              <ContextMenuContent>
                <TagMenuItems
                  tag={tag}
                  to={gp(`/tags/${tag.id}`)}
                  onEdit={() => setRenameTag(tag)}
                  onDelete={() => setDeleteTarget(tag)}
                />
              </ContextMenuContent>
            ) : null;
          }}
        >
          <div className="space-y-1">
            {communityTree.map((node) => (
              <TagTreeNodeComponent
                key={node.fullPath}
                node={node}
                level={null}
                depth={0}
                activeCommunityId={activeCommunityId}
                collapseKey={collapseKey}
              />
            ))}
            {levels.map(({ initiative, tree }) => (
              <TagLevel
                key={initiative.id}
                initiative={initiative}
                tree={tree}
                activeCommunityId={activeCommunityId}
                collapseKey={collapseKey}
              />
            ))}
          </div>
        </ContextMenuArea>
      </TagEditContext.Provider>

      <TagEditDialog tag={renameTag} onOpenChange={(open) => !open && setRenameTag(null)} />

      {/* Single-tag delete confirmation */}
      <ConfirmDialog
        open={deleteTarget !== null}
        onOpenChange={(open) => !open && setDeleteTarget(null)}
        title={t("detail.deleteTitle")}
        description={t("detail.deleteDescription", { name: deleteTarget?.name ?? "" })}
        confirmLabel={t("detail.delete")}
        destructive
        onConfirm={() => void handleSingleDelete()}
      />

      {/* Bulk delete confirmation */}
      <ConfirmDialog
        open={bulkDeleteOpen}
        onOpenChange={setBulkDeleteOpen}
        title={t("manage.bulkDeleteTitle")}
        description={t("manage.bulkDeleteDescription", { count: selectedCount })}
        confirmLabel={t("detail.delete")}
        destructive
        onConfirm={() => void handleBulkDelete()}
      />
    </div>
  );
};

interface EditableTagRowProps {
  tag: TagSummary;
  label: string;
  count?: number;
  bold?: boolean;
  edit: TagEditContextValue;
}

/** A tag row in edit mode: select checkbox, color dot, rename + delete, for a
 *  tag the reader may change; its dot and name for one they may not. */
const EditableTagRow = ({ tag, label, count, bold, edit }: EditableTagRowProps) => {
  const { t } = useTranslation("tags");
  const checked = edit.selectedIds.has(tag.id);
  const manages = edit.canManage(tag);

  return (
    <div
      className="flex min-w-0 flex-1 items-center gap-2 rounded-md px-1 py-1.5 text-sm"
      data-menu-item={tag.id}
    >
      {manages && (
        <Checkbox
          checked={checked}
          onCheckedChange={() => edit.toggleSelect(tag.id)}
          aria-label={t("manage.selectTag", { name: tag.name })}
          className="shrink-0"
        />
      )}
      <span
        className="h-3 w-3 shrink-0 rounded-full"
        style={{ backgroundColor: colorCss(tag.color) ?? "var(--muted-foreground)" }}
      />
      <span className={cn("min-w-0 flex-1 truncate", bold && "font-medium")}>{label}</span>
      {count !== undefined && (
        <span className="shrink-0 text-muted-foreground text-xs">{count}</span>
      )}
      {manages && (
        <>
          <Button
            variant="ghost"
            size="icon"
            className="h-6 w-6 shrink-0"
            onClick={() => edit.onEditTag(tag)}
            aria-label={t("manage.editTag", { name: tag.name })}
          >
            <Pencil className="h-3.5 w-3.5" />
          </Button>
          <Button
            variant="ghost"
            size="icon"
            className="h-6 w-6 shrink-0 text-muted-foreground hover:text-destructive"
            onClick={() => edit.onDeleteTag(tag)}
            aria-label={t("manage.deleteTag", { name: tag.name })}
          >
            <Trash2 className="h-3.5 w-3.5" />
          </Button>
        </>
      )}
    </div>
  );
};

interface TagLevelProps {
  initiative: InitiativeRead;
  tree: TagTreeNode[];
  activeCommunityId: number | null;
  collapseKey?: number;
}

/** An initiative's tags, under its row as the initiatives tab draws it. */
const TagLevel = ({ initiative, tree, activeCommunityId, collapseKey }: TagLevelProps) => {
  const [isOpen, setIsOpen] = useStoredOpen(TAG_LEVELS_KEY, initiative.id, true, collapseKey);
  return (
    <Collapsible open={isOpen} onOpenChange={setIsOpen}>
      <InitiativeHeader
        initiative={initiative}
        isOpen={isOpen}
        activeCommunityId={activeCommunityId}
      />
      {isOpen && (
        <CollapsibleContent
          className="ml-3 space-y-0.5 border-l pl-2"
          style={{ borderColor: resolveInitiativeColor(initiative.color) }}
          forceMount
        >
          {tree.map((node) => (
            <TagTreeNodeComponent
              key={node.fullPath}
              node={node}
              level={initiative.id}
              depth={0}
              activeCommunityId={activeCommunityId}
              collapseKey={collapseKey}
            />
          ))}
        </CollapsibleContent>
      )}
    </Collapsible>
  );
};

/** A choice tag's rows, one per choice ("Approval: Draft"), each opening the
 *  tag's page narrowed to it. */
const ChoiceRows = ({ node, gp }: { node: TagTreeNode; gp: (path: string) => string }) => {
  const { tag } = node;
  if (!tag) return null;
  return tagRows([tag]).map((row) => (
    <Link
      key={row.key}
      to={gp(`/tags/${tag.id}`)}
      search={{ choice: row.option }}
      className="flex items-center gap-2 rounded-md px-2 py-1.5 text-sm transition-colors hover:bg-accent"
      data-menu-item={tag.id}
    >
      <span
        className="h-3 w-3 shrink-0 rounded-full"
        style={{ backgroundColor: colorCss(tag.color) ?? "var(--muted-foreground)" }}
      />
      {/* The name as the tree has it, "a/Approval" as "Approval". */}
      <span className="min-w-0 flex-1 truncate">
        {node.segment}
        {row.label.slice(tag.name.length)}
      </span>
    </Link>
  ));
};

interface TagTreeNodeComponentProps {
  node: TagTreeNode;
  /** The initiative whose tags these are; null for the community's. */
  level: number | null;
  depth: number;
  activeCommunityId: number | null;
  collapseKey?: number;
}

const TagTreeNodeComponent = memo(
  ({ node, level, depth, activeCommunityId, collapseKey }: TagTreeNodeComponentProps) => {
    const { t } = useTranslation("nav");
    const edit = useContext(TagEditContext);
    // Helper to create community-scoped paths
    const gp = (path: string) =>
      activeCommunityId ? communityPath(activeCommunityId, path) : path;
    const [isOpen, setIsOpen] = useStoredOpen(
      TAG_GROUPS_KEY,
      tagGroupKey(level, node.fullPath),
      false,
      collapseKey
    );

    const hasChildren = node.children.length > 0;
    const canExpand = hasChildren;
    // Outside edit mode a choice tag is a row per choice.
    const choices = Boolean(
      !edit && node.tag && holdsChoices(node.tag) && node.tag.options?.length
    );

    // Get color from this node's tag, or first descendant with a tag
    const getNodeColor = (n: TagTreeNode): string | undefined => {
      if (n.tag?.color) return n.tag.color;
      for (const child of n.children) {
        const color = getNodeColor(child);
        if (color) return color;
      }
      return undefined;
    };
    const nodeColor = getNodeColor(node);

    // Count all descendant tags (for display)
    const countDescendants = (n: TagTreeNode): number => {
      let count = 0;
      for (const child of n.children) {
        if (child.tag) count++;
        count += countDescendants(child);
      }
      return count;
    };
    const descendantCount = countDescendants(node);

    // Leaf node (no children) - simple clickable item
    if (!hasChildren) {
      if (!node.tag) return null; // Ghost node with no tag and no children
      if (edit) {
        return <EditableTagRow tag={node.tag} label={node.segment} edit={edit} />;
      }
      if (choices) return <ChoiceRows node={node} gp={gp} />;
      return (
        <Link
          to={gp(`/tags/${node.tag.id}`)}
          className="flex items-center gap-2 rounded-md px-2 py-1.5 text-sm transition-colors hover:bg-accent"
          data-menu-item={node.tag.id}
        >
          <span
            className="h-3 w-3 shrink-0 rounded-full"
            style={{ backgroundColor: colorCss(node.tag.color) ?? "var(--muted-foreground)" }}
          />
          <span className="min-w-0 flex-1 truncate">{node.segment}</span>
        </Link>
      );
    }

    // Node with children - collapsible
    return (
      <Collapsible open={isOpen} onOpenChange={canExpand ? setIsOpen : undefined}>
        <div className="flex items-center" data-menu-item={node.tag?.id}>
          {canExpand ? (
            <CollapsibleTrigger asChild>
              <Button
                variant="ghost"
                size="icon"
                className="h-7 w-7 shrink-0"
                aria-label={isOpen ? t("collapse") : t("expand")}
              >
                <CircleChevronRight
                  className={cn("h-4 w-4 transition-transform", isOpen && "rotate-90")}
                  style={{ color: colorCss(nodeColor) }}
                />
              </Button>
            </CollapsibleTrigger>
          ) : (
            <span className="flex h-7 w-7 shrink-0 items-center justify-center">
              <span
                className="h-3 w-3 rounded-full"
                style={{ backgroundColor: colorCss(nodeColor) ?? "var(--muted-foreground)" }}
              />
            </span>
          )}
          {node.tag ? (
            edit ? (
              <EditableTagRow
                tag={node.tag}
                label={node.segment}
                count={descendantCount}
                bold
                edit={edit}
              />
            ) : (
              <Link
                to={gp(`/tags/${node.tag.id}`)}
                className="flex min-w-0 flex-1 items-center gap-2 rounded-md px-1 py-1.5 text-sm transition-colors hover:bg-accent"
              >
                <span className="min-w-0 flex-1 truncate font-medium">{node.segment}</span>
                <span className="shrink-0 text-muted-foreground text-xs">{descendantCount}</span>
              </Link>
            )
          ) : (
            <span className="flex min-w-0 flex-1 items-center gap-2 px-1 py-1.5 text-sm">
              <span className="min-w-0 flex-1 truncate font-medium">{node.segment}</span>
              <span className="shrink-0 text-muted-foreground text-xs">{descendantCount}</span>
            </span>
          )}
        </div>
        {canExpand && isOpen && (
          <CollapsibleContent
            className={cn("space-y-0.5 border-l pl-2", depth < MAX_TAG_INDENT && "ml-3")}
            style={{ borderColor: colorCss(nodeColor) }}
            forceMount
          >
            {choices ? <ChoiceRows node={node} gp={gp} /> : null}
            {node.children.map((child) => (
              <TagTreeNodeComponent
                key={child.fullPath}
                node={child}
                level={level}
                depth={depth + 1}
                activeCommunityId={activeCommunityId}
                collapseKey={collapseKey}
              />
            ))}
          </CollapsibleContent>
        )}
      </Collapsible>
    );
  }
);
TagTreeNodeComponent.displayName = "TagTreeNodeComponent";
