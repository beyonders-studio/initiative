/**
 * The bar under a tool page's title: what the tool is (its status, its folder
 * and its tags) and what only this tool has, side by side in one strip.
 *
 * Status and tags are on every tool, so they are always here, in that order
 * around whatever the tool adds, with the folder before the tags for a tool
 * that has them. Each tag holding a value other than a choice
 * is a row with its value below the strip. Exports and filters are not part
 * of it; they stay with the list or view they act on.
 *
 * It runs edge to edge under the page header, and on a narrow screen the strip
 * scrolls sideways rather than wrapping, with a scrollbar along its foot to say
 * so. The header sets `--chest-gutter` to where the page's own column starts,
 * so the first segment lines up with the title above it. In a column too narrow
 * for a strip (a wiki's page tree) the segments stack, one to a row.
 */
import { type ReactNode, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import type { ContentKind, TagSummary, ToolCan } from "@/api/generated/initiativeAPI.schemas";
import { TagBadge } from "@/components/tags";
import { TagChips, TagValueRows } from "@/components/tags/TagsField";
import { ItemFolder } from "@/components/tools/folders/ItemFolder";
import { useArchiveEntity, useUnarchiveEntity } from "@/hooks/useArchive";
import { type FieldSaveKind, itemSaves, useHeldItem, useItemFieldSave } from "@/hooks/useFieldSave";
import { type TagHolder, type TagsPatch, tagSaves } from "@/hooks/useToolTags";
import { useCommunityPath } from "@/lib/communityUrl";
import { toast } from "@/lib/mascotToast";
import { isBuiltInTool } from "@/lib/tools";
import { cn } from "@/ui/lib/utils";
import { drawnWithValue } from "@/ui/properties/propertyHelpers";
import { ScrollArea, ScrollBar } from "@/ui/scroll-area";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";

export interface ToolChestEntity {
  id: number;
  name: string;
  initiative_id: number | null;
  archived_at: string | null;
  tags: TagSummary[];
  /** The folder it is in, for a tool that has them. */
  folder_id?: number | null;
  updated_at?: string;
  can: Pick<ToolCan, "edit" | "unarchive">;
}

/** A tool that can be a template (projects and files): whether it is one,
 *  and how to change that. */
export interface ToolChestTemplate {
  isTemplate: boolean;
  onChange: (isTemplate: boolean) => Promise<unknown>;
}

/** A kind inside a tool that keeps its own status and tags (a collection, in
 *  Files), or a tool plug-in's row: what it is archived as, and how its tags
 *  are saved. */
export interface ToolChestKind {
  archivable: string;
  saves: FieldSaveKind<TagHolder, TagsPatch>;
}

export interface ToolChestProps {
  /** A built-in tool, or a tool plug-in's kind, which gives its `kind`. */
  tool: string;
  entity: ToolChestEntity;
  /** Adds Template to the status, for a tool that can be one. */
  template?: ToolChestTemplate;
  /** The page is of a kind inside the tool rather than of the tool itself. */
  kind?: ToolChestKind;
  /** What only this tool has: its own data and buttons, as `ToolChestSegment`s. */
  children?: ReactNode;
  /** Drawn as content, for someone viewing what they may edit. */
  readOnly?: boolean;
  /** One segment to a row, under a narrow column's heading. */
  stacked?: boolean;
}

/** One part of the strip: its label over its value, or just the tool's own
 *  buttons. */
export const ToolChestSegment = ({
  label,
  children,
}: {
  label?: ReactNode;
  children: ReactNode;
}) => (
  <div className="flex shrink-0 flex-col justify-center gap-1 px-4 py-2.5 text-sm first:pl-0 md:flex-row md:items-center md:justify-start md:gap-2 md:py-2">
    {label ? <span className="font-medium text-muted-foreground text-xs">{label}</span> : null}
    <div className="flex items-center gap-2 whitespace-nowrap">{children}</div>
  </div>
);

export const ToolChest = ({
  tool,
  entity,
  template,
  kind,
  children,
  readOnly = false,
  stacked = false,
}: ToolChestProps) => {
  const { t } = useTranslation(["common", "tags"]);
  const gp = useCommunityPath();
  const canEdit = entity.can.edit && !readOnly;
  const saves = kind ? kind.saves : tagSaves[tool as ContentKind];
  const label = t("toolSettings.tags");
  // What was saved shows until the page reads the tool again.
  const holder = useMemo(() => ({ tags: entity.tags }), [entity.tags]);
  const tags = useHeldItem(saves, entity.id, holder).tags ?? [];
  // The strip has no room to say a save failed beside the picker.
  const save = useItemFieldSave(saves, entity.id, label, {
    onFailed: () => toast.error(t("tags:toolTagsError")),
  });
  const chips = tags.filter((tag) => !drawnWithValue(tag));

  return (
    <div
      className={
        stacked ? "border-b" : "border-y bg-background/60 md:rounded-lg md:border md:bg-card"
      }
    >
      <ScrollArea type="auto" className="min-w-0">
        <div
          className={cn(
            "flex items-stretch pr-[var(--chest-gutter-right,1rem)] pl-[var(--chest-gutter,1rem)]",
            stacked ? "flex-col divide-y [&>*]:px-0" : "divide-x"
          )}
        >
          <ToolChestSegment label={t("toolChest.status")}>
            <ToolStatus
              archivable={kind?.archivable ?? tool}
              entity={entity}
              template={template}
              readOnly={readOnly}
            />
          </ToolChestSegment>
          {children}
          {isBuiltInTool(tool) && entity.folder_id !== undefined && entity.initiative_id ? (
            <ToolChestSegment label={t("folders.folder")}>
              <ItemFolder
                tool={tool}
                id={entity.id}
                initiativeId={entity.initiative_id}
                folderId={entity.folder_id}
                canEdit={canEdit}
              />
            </ToolChestSegment>
          ) : null}
          <ToolChestSegment label={label}>
            {canEdit ? (
              <TagChips
                save={save}
                tags={tags}
                initiativeId={entity.initiative_id}
                className="min-w-40 whitespace-normal"
              />
            ) : chips.length > 0 ? (
              <span className="flex gap-1">
                {chips.map((tag) => (
                  <TagBadge key={tag.id} tag={tag} size="sm" to={gp(`/tags/${tag.id}`)} />
                ))}
              </span>
            ) : tags.length === 0 ? (
              <span className="text-muted-foreground">{t("toolChest.none")}</span>
            ) : null}
          </ToolChestSegment>
        </div>
        <ScrollBar orientation="horizontal" />
      </ScrollArea>
      {tags.some(drawnWithValue) ? (
        <div className="space-y-3 border-t py-3 pr-[var(--chest-gutter-right,1rem)] pl-[var(--chest-gutter,1rem)]">
          <TagValueRows
            id={entity.id}
            tags={tags}
            saves={itemSaves(saves, entity.id)}
            readOnly={!canEdit}
            initiativeId={entity.initiative_id}
            canOpen={kind ? undefined : { tool, id: entity.id }}
            updatedAt={entity.updated_at}
          />
        </div>
      ) : null}
    </div>
  );
};

type Status = "active" | "template" | "archived";

const STATUS_DOT: Record<Status, string> = {
  active: "bg-success",
  template: "bg-primary",
  archived: "bg-muted-foreground",
};

const StatusLabel = ({ status }: { status: Status }) => {
  const { t } = useTranslation("common");
  return (
    <span className="inline-flex items-center gap-1.5 font-medium">
      <span className={cn("h-2 w-2 rounded-full", STATUS_DOT[status])} aria-hidden />
      {t(`toolChest.${status}`)}
    </span>
  );
};

/** Active, a template (for a tool that can be one), or archived; someone who
 *  may change it picks another here, the way Settings would. Archiving is an
 *  ordinary edit, and the way back out is its own permission. An archived
 *  template stays a template, so it reads as archived until it comes back. */
const ToolStatus = ({
  archivable,
  entity,
  template,
  readOnly,
}: {
  archivable: string;
  entity: ToolChestEntity;
  template?: ToolChestTemplate;
  readOnly: boolean;
}) => {
  const { t } = useTranslation("common");
  const archived = entity.archived_at !== null;
  const status: Status = archived ? "archived" : template?.isTemplate ? "template" : "active";
  const [changing, setChanging] = useState(false);
  const archive = useArchiveEntity({
    onSuccess: () => toast.success(t("toolSettings.archive.archived", { name: entity.name })),
  });
  const unarchive = useUnarchiveEntity({
    onSuccess: () => toast.success(t("toolSettings.archive.unarchived", { name: entity.name })),
  });
  const canChange = !readOnly && (archived ? entity.can.unarchive : entity.can.edit);

  if (!canChange) return <StatusLabel status={status} />;

  const change = async (next: Status) => {
    if (next === status) return;
    const target = { entityType: archivable, entityId: entity.id };
    setChanging(true);
    try {
      if (next === "archived") {
        await archive.mutateAsync(target);
        return;
      }
      // Out of the archive first: nothing on an archived row may be edited.
      if (archived) await unarchive.mutateAsync(target);
      const wantTemplate = next === "template";
      if (template && template.isTemplate !== wantTemplate) {
        await template.onChange(wantTemplate);
      }
    } catch {
      // Each mutation reports its own error.
    } finally {
      setChanging(false);
    }
  };

  const options: Status[] = template ? ["active", "template", "archived"] : ["active", "archived"];

  return (
    <Select
      value={status}
      disabled={changing}
      onValueChange={(next) => void change(next as Status)}
    >
      <SelectTrigger
        aria-label={t("toolChest.status")}
        className="h-7 w-auto gap-1 border-none bg-transparent px-1.5 shadow-none"
      >
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        {options.map((option) => (
          <SelectItem key={option} value={option}>
            <StatusLabel status={option} />
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
};
