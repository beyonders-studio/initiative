import { useCallback, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import type {
  ContentKind,
  TagBulkEditRequest,
  TagSummary,
} from "@/api/generated/initiativeAPI.schemas";
import { bulkEditTags } from "@/api/generated/tags/tags";
import { TagPicker } from "@/components/tags/TagPicker";
import { useApiMutation } from "@/hooks/useApiMutation";
import { toast } from "@/lib/mascotToast";
import { tagsAdded } from "@/lib/tags";
import type { DialogWithSuccessProps } from "@/types/dialog";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/ui/dialog";
import { Tabs, TabsBar, TabsContent, TabsTrigger } from "@/ui/tabs";

/** Any entity that has an `id` and optional `tags`. */
interface TaggableItem {
  id: number;
  tags?: TagSummary[] | null;
}

interface BulkEditTagsDialogProps<T extends TaggableItem> extends DialogWithSuccessProps {
  items: T[];
  /** Entity type for the server-side bulk endpoint. */
  targetType: ContentKind;
  communityId: number;
  /** Called after the bulk call succeeds to invalidate relevant caches. */
  onInvalidate: () => void;
}

/** Adding tags to, or taking them off, a selection of any taggable kind. */
export function BulkEditTagsDialog<T extends TaggableItem>({
  open,
  onOpenChange,
  items,
  targetType,
  communityId,
  onInvalidate,
  onSuccess,
}: BulkEditTagsDialogProps<T>) {
  const { t } = useTranslation("common");
  const count = items.length;
  const [mode, setMode] = useState<"add" | "remove">("add");
  const [tagsToAdd, setTagsToAdd] = useState<TagSummary[]>([]);
  const [tagsToRemove, setTagsToRemove] = useState<TagSummary[]>([]);

  const existingTags = useMemo(() => {
    const tagMap = new Map<number, TagSummary>();
    for (const item of items) {
      for (const tag of item.tags ?? []) {
        if (!tagMap.has(tag.id)) {
          tagMap.set(tag.id, tag);
        }
      }
    }
    return Array.from(tagMap.values());
  }, [items]);

  const resetState = useCallback(() => {
    setTagsToAdd([]);
    setTagsToRemove([]);
    setMode("add");
  }, []);

  const handleOpenChange = useCallback(
    (value: boolean) => {
      if (!value) {
        resetState();
      }
      onOpenChange(value);
    },
    [onOpenChange, resetState]
  );

  const apply = useApiMutation(
    {
      // One atomic server-side call: adds/removals are computed against
      // current DB state, so a stale client cache can't corrupt the merge,
      // and a mid-batch failure can't leave items half-edited.
      mutationFn: (body: TagBulkEditRequest) => bulkEditTags(communityId, body),
      invalidate: onInvalidate,
      errorKey: "common:bulkTags.updateError",
    },
    {
      onSuccess: (_data, { target_ids, remove_tag_ids }) => {
        const edited = target_ids.length;
        toast.success(
          !remove_tag_ids?.length
            ? t("bulkTags.tagsAdded", { count: edited })
            : t("bulkTags.tagsRemoved", { count: edited })
        );
        resetState();
        onOpenChange(false);
        onSuccess();
      },
    }
  );

  const handleApply = () => {
    if (mode === "add" && tagsToAdd.length === 0) return;
    if (mode === "remove" && tagsToRemove.length === 0) return;
    apply.mutate({
      target_type: targetType,
      target_ids: items.map((item) => item.id),
      ...(mode === "add"
        ? tagsAdded(tagsToAdd)
        : { remove_tag_ids: tagsToRemove.map((tag) => tag.id) }),
    });
  };

  const canApply = mode === "add" ? tagsToAdd.length > 0 : tagsToRemove.length > 0;

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{t("bulkTags.title")}</DialogTitle>
          <DialogDescription>
            {mode === "add"
              ? t("bulkTags.descriptionAdd", { count })
              : t("bulkTags.descriptionRemove", { count })}
          </DialogDescription>
        </DialogHeader>

        <Tabs value={mode} onValueChange={(v) => setMode(v as "add" | "remove")}>
          <TabsBar>
            <TabsTrigger value="add">{t("bulkTags.tabAdd")}</TabsTrigger>
            <TabsTrigger value="remove">{t("bulkTags.tabRemove")}</TabsTrigger>
          </TabsBar>

          <TabsContent value="add" className="mt-4">
            <TagPicker
              selectedTags={tagsToAdd}
              onChange={setTagsToAdd}
              placeholder={t("bulkTags.addPlaceholder")}
            />
          </TabsContent>

          <TabsContent value="remove" className="mt-4">
            {existingTags.length === 0 ? (
              <p className="text-muted-foreground text-sm">{t("bulkTags.noTags")}</p>
            ) : (
              <TagPicker
                selectedTags={tagsToRemove}
                onChange={(tags) =>
                  setTagsToRemove(tags.filter((tag) => existingTags.some((e) => e.id === tag.id)))
                }
                placeholder={t("bulkTags.removePlaceholder")}
                choices={false}
              />
            )}
          </TabsContent>
        </Tabs>

        <DialogFooter
          submitLabel={t("bulkTags.apply")}
          onSubmit={handleApply}
          pending={apply.isPending}
          pendingLabel={t("bulkTags.applying")}
          disabled={!canApply}
        />
      </DialogContent>
    </Dialog>
  );
}
