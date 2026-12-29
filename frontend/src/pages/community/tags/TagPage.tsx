import { Navigate, useNavigate, useRouter, useSearch } from "@tanstack/react-router";
import { SearchX, Settings, TagIcon, Trash2 } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import type { Tool } from "@/api/generated/initiativeAPI.schemas";
import { TagMenuItems } from "@/components/tags/TagMenu";
import { useCanManageTag } from "@/hooks/useCanManageTag";
import { useInitiatives } from "@/hooks/useInitiatives";
import { useRouteId } from "@/hooks/useRouteId";
import { useDeleteTag, useTag, useTagCounts, useUpdateTag } from "@/hooks/useTags";
import {
  TOOL_ICONS,
  TOOLS,
  toolForRouteSegment,
  toolNavLabelKey,
  toolRouteSegment,
} from "@/lib/tools";
import { Button } from "@/ui/button";
import { ColorPickerPopover } from "@/ui/color-picker-popover";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import { ContextMenu, ContextMenuContent, ContextMenuTrigger } from "@/ui/context-menu";
import { Input } from "@/ui/input";
import { colorCss } from "@/ui/lib/colors";
import { TableSkeleton, TagDetailSkeleton } from "@/ui/page-skeletons";
import { StatusMessage } from "@/ui/status-message";
import { Tabs, TabsBar, TabsContent, TabsTrigger } from "@/ui/tabs";

import { TagToolTab, toolTabCount } from "./TagToolTab";

export const TagPage = () => {
  const { t } = useTranslation(["tags", "common", "nav"]);
  const tagId = useRouteId("tagId");

  const router = useRouter();
  const navigate = useNavigate();
  const { tool: toolSegment, choice } = useSearch({ strict: false }) as {
    tool?: string;
    choice?: string;
  };

  const { data: tag, isLoading: tagLoading, error: tagError } = useTag(tagId);
  const {
    data: tagCounts,
    isError: countsFailed,
    refetch: refetchCounts,
  } = useTagCounts(tagId, choice);
  const { data: initiatives = [] } = useInitiatives();
  const canManage = useCanManageTag(initiatives);
  const deleteTagMutation = useDeleteTag();
  const updateTagMutation = useUpdateTag();

  const [isEditing, setIsEditing] = useState(false);
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const [editName, setEditName] = useState("");
  const [editColor, setEditColor] = useState("");

  // Reset edit state when navigating between tags
  const [prevTagId, setPrevTagId] = useState(tagId);
  if (prevTagId !== tagId) {
    setPrevTagId(tagId);
    setIsEditing(false);
    setEditName("");
    setEditColor("");
  }

  if (tagId === null) {
    return <Navigate to="/" replace />;
  }

  if (tagLoading) {
    return <TagDetailSkeleton />;
  }

  if (tagError || !tag) {
    return (
      <StatusMessage
        icon={<SearchX />}
        title={t("detail.notFound")}
        description={t("detail.notFoundDescription")}
        backTo="/"
        backLabel={t("detail.backToTags")}
      />
    );
  }

  const handleStartEdit = () => {
    setEditName(tag.name);
    setEditColor(tag.color ?? "");
    setIsEditing(true);
  };

  const handleCancelEdit = () => {
    setIsEditing(false);
    setEditName("");
    setEditColor("");
  };

  const handleSaveEdit = async () => {
    if (!editName.trim()) return;

    try {
      await updateTagMutation.mutateAsync({
        tagId: tag.id,
        data: {
          name: editName.trim(),
          color: editColor,
        },
      });
      setIsEditing(false);
    } catch {
      // Error handled by mutation
    }
  };

  const handleDelete = async () => {
    try {
      await deleteTagMutation.mutateAsync(tag.id);
      router.navigate({ to: "/" });
    } catch {
      // Error handled by mutation
    }
  };

  const counts = tagCounts?.counts ?? {};
  const totalCount = Object.values(counts).reduce((sum, count) => sum + count, 0);
  // One tab per tool holding something with this tag — its own rows or what
  // is inside it, so a tagged task opens the Projects tab.
  const groups = TOOLS.map((tool) => ({ tool, count: toolTabCount(tool, counts) })).filter(
    ({ count }) => count > 0
  );
  const requested = toolSegment ? toolForRouteSegment(toolSegment) : null;
  // Narrowed to one choice of a choice tag, it is named as its row is.
  const choiceLabel = choice
    ? (tag.options?.find((option) => option.value === choice)?.label ?? choice)
    : null;
  const selected = groups.find(({ tool }) => tool === requested)?.tool ?? groups[0]?.tool ?? null;

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex items-start justify-between gap-4">
        {/* The tag's menu, whose Edit and Delete are the buttons beside it. */}
        <ContextMenu>
          <ContextMenuTrigger asChild disabled={isEditing}>
            <div className="flex items-center gap-3">
              <TagIcon className="h-8 w-8 shrink-0" style={{ color: colorCss(tag.color) }} />
              <div>
                {isEditing ? (
                  <div className="flex items-center gap-2">
                    <Input
                      value={editName}
                      onChange={(e) => setEditName(e.target.value)}
                      className="h-9 w-64"
                      autoFocus
                    />
                    <ColorPickerPopover required value={editColor} onChange={setEditColor} />
                    <Button
                      size="sm"
                      onClick={() => void handleSaveEdit()}
                      disabled={!editName.trim() || updateTagMutation.isPending}
                    >
                      {updateTagMutation.isPending ? t("detail.saving") : t("detail.save")}
                    </Button>
                    <Button size="sm" variant="ghost" onClick={handleCancelEdit}>
                      {t("common:cancel")}
                    </Button>
                  </div>
                ) : (
                  <>
                    <h1 className="font-semibold text-3xl tracking-tight">
                      {choiceLabel ? `${tag.name}: ${choiceLabel}` : tag.name}
                    </h1>
                    <p className="text-muted-foreground text-sm">
                      {t("detail.taggedItems", { count: totalCount })}
                    </p>
                  </>
                )}
              </div>
            </div>
          </ContextMenuTrigger>
          {/* Edit focuses the name field it opens, which closing would take back. */}
          <ContextMenuContent onCloseAutoFocus={(event) => event.preventDefault()}>
            <TagMenuItems
              tag={tag}
              onEdit={handleStartEdit}
              onDelete={() => setConfirmingDelete(true)}
            />
          </ContextMenuContent>
        </ContextMenu>

        {!isEditing && canManage(tag) && (
          <div className="flex items-center gap-2">
            <Button variant="outline" size="sm" onClick={handleStartEdit}>
              <Settings className="h-4 w-4" />
              {t("detail.edit")}
            </Button>
            <Button variant="destructive" size="sm" onClick={() => setConfirmingDelete(true)}>
              <Trash2 className="h-4 w-4" />
              {t("detail.delete")}
            </Button>
            <ConfirmDialog
              open={confirmingDelete}
              onOpenChange={setConfirmingDelete}
              title={t("detail.deleteTitle")}
              description={t("detail.deleteDescription", { name: tag.name })}
              confirmLabel={t("detail.delete")}
              destructive
              onConfirm={() => void handleDelete()}
            />
          </div>
        )}
      </div>

      {!tagCounts && countsFailed ? (
        <StatusMessage onRetry={refetchCounts} />
      ) : !tagCounts ? (
        <TableSkeleton rows={6} columns={5} />
      ) : selected === null ? (
        <p className="text-muted-foreground text-sm">{t("detail.empty")}</p>
      ) : (
        <Tabs
          value={selected}
          onValueChange={(value) =>
            void navigate({
              to: ".",
              search: { tool: toolRouteSegment(value as Tool), choice },
              replace: true,
            })
          }
          className="space-y-4"
        >
          <TabsBar>
            {groups.map(({ tool, count }) => {
              const Icon = TOOL_ICONS[tool];
              return (
                <TabsTrigger key={tool} value={tool} className="inline-flex items-center gap-2">
                  <Icon className="h-4 w-4" />
                  {t("detail.toolTab", {
                    tool: t(toolNavLabelKey(tool), { ns: "nav" }),
                    count,
                  })}
                </TabsTrigger>
              );
            })}
          </TabsBar>
          {groups.map(({ tool }) => (
            <TabsContent key={tool} value={tool}>
              <TagToolTab tool={tool} tagId={tag.id} choice={choice} counts={counts} />
            </TabsContent>
          ))}
        </Tabs>
      )}
    </div>
  );
};
