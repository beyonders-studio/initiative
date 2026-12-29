import { keepPreviousData } from "@tanstack/react-query";
import { useCallback, useMemo } from "react";
import { useTranslation } from "react-i18next";

import type {
  GetTagEntitiesParams,
  PropertyOption,
  TagCreate,
  TagRead,
  TagUpdate,
} from "@/api/generated/initiativeAPI.schemas";
import {
  createTag,
  deleteTag,
  mergeTag,
  updateTag,
  useGetTag,
  useGetTagCounts,
  useGetTagEntities,
  useListTags,
  usePreviewTagMove,
} from "@/api/generated/tags/tags";
import { itemsOf } from "@/api/items";
import { invalidate, q, type Spec } from "@/api/query-keys";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useCommunityMutation } from "@/hooks/useApiMutation";
import { toast } from "@/lib/mascotToast";
import type { MutationOpts } from "@/types/mutation";
import { buildUniqueOptionSlug, findOptionByLabel } from "@/ui/properties/propertyHelpers";

/** Every list that embeds TagSummary chips — a rename/recolor or delete must
 * reach all of them, not just the tags list. */
export const tagBearers = (): Spec[] => [
  q.allTasks(),
  q.allProjects(),
  q.allFiles(),
  q.allCalendars(),
];

const invalidateTagBearers = () => {
  void invalidate(...tagBearers());
};

/** The community's tags alone, as reach what is in no initiative. */
const communityTags = (page: { items: TagRead[] }): TagRead[] =>
  page.items.filter((tag) => tag.initiative_id === null);

/** The tags the reader sees: the community's and each initiative's, or with
 *  `initiativeId` those that reach things there, the community's and its own;
 *  with it null, the community's alone. */
export const useTags = (options?: { initiativeId?: number | null; enabled?: boolean }) => {
  const communityId = useActiveCommunityId();
  const initiativeId = options?.initiativeId;
  return useListTags(communityId, initiativeId ? { initiative_id: initiativeId } : undefined, {
    query: {
      staleTime: 60 * 1000,
      enabled: options?.enabled ?? true,
      select: initiativeId === null ? communityTags : itemsOf,
    },
  });
};

/**
 * Saved tag ids, less any the community no longer has. A deleted tag does not
 * quietly stop narrowing: sent as `tag_ids in (42)` it matches nothing, so the
 * list goes empty while the picker has no tag left to show why. While the
 * tags load the ids stand; if they can't be read they are dropped, because an
 * id that cannot be checked may be hiding everything. Derived rather than
 * written back: the next change to the filters keeps the pruned set.
 */
export const useKnownTagIds = (ids: number[]): number[] => {
  const { data: tags, isSuccess, isError } = useTags();
  return useMemo(() => {
    if (isError) return ids.length > 0 ? [] : ids;
    if (!isSuccess) return ids;
    const known = new Set(tags.map((tag) => tag.id));
    const kept = ids.filter((id) => known.has(id));
    return kept.length === ids.length ? ids : kept;
  }, [ids, tags, isSuccess, isError]);
};

export const useTag = (tagId: number | null) => {
  const communityId = useActiveCommunityId();
  return useGetTag(communityId, tagId!, undefined, {
    query: { enabled: !!tagId, staleTime: 60 * 1000 },
  });
};

export const useCreateTag = (options?: MutationOpts<TagRead, TagCreate>) =>
  useCommunityMutation<TagRead, TagCreate>(
    {
      mutationFn: (communityId, data) => createTag(communityId, data),
      invalidate: () => invalidate(q.allTags()),
      errorKey: "tags:createError",
    },
    options
  );

export const useUpdateTag = (
  options?: MutationOpts<TagRead, { tagId: number; data: TagUpdate }>
) => {
  const { t } = useTranslation("tags");
  return useCommunityMutation<TagRead, { tagId: number; data: TagUpdate }>(
    {
      mutationFn: (communityId, { tagId, data }) => updateTag(communityId, tagId, data),
      invalidate: () => {
        toast.success(t("updated"));
        void invalidate(q.allTags());
        invalidateTagBearers();
      },
      errorKey: "tags:updateError",
    },
    options
  );
};

export const useDeleteTag = (options?: MutationOpts<void, number>) => {
  const { t } = useTranslation("tags");
  return useCommunityMutation<void, number>(
    {
      mutationFn: async (communityId, tagId) => {
        await deleteTag(communityId, tagId);
      },
      invalidate: () => {
        toast.success(t("deleted"));
        void invalidate(q.allTags());
        invalidateTagBearers();
      },
      errorKey: "tags:deleteError",
    },
    options
  );
};

/** Merge a tag into another, which takes its values, its options and the
 *  filters naming it; the tag merged goes to the trash. */
export const useMergeTag = (options?: MutationOpts<TagRead, { tagId: number; into: number }>) => {
  const { t } = useTranslation("tags");
  return useCommunityMutation<TagRead, { tagId: number; into: number }>(
    {
      mutationFn: (communityId, { tagId, into }) => mergeTag(communityId, tagId, { tag_id: into }),
      invalidate: () => {
        toast.success(t("manage.merged"));
        void invalidate(q.allTags(), q.layouts(), q.communityViews());
        invalidateTagBearers();
      },
      errorKey: "tags:manage.mergeError",
    },
    options
  );
};

/** How many things outside `initiativeId` carry the tag, which moving it
 *  there takes it off: asked while the move waits to be confirmed. */
export const useTagMovePreview = (tagId: number, initiativeId: number | null) => {
  const communityId = useActiveCommunityId();
  return usePreviewTagMove(
    communityId,
    tagId,
    { initiative_id: initiativeId ?? 0 },
    { query: { enabled: initiativeId !== null, staleTime: 0, retry: false } }
  );
};

/**
 * Append an option to a choice tag and answer it, or the one it already has
 * by that label, which any member may do while picking a value: the property
 * editors' `appendOption`, for a tag.
 */
export const useAppendTagOption = () => {
  const { t } = useTranslation("properties");
  const { mutateAsync } = useCommunityMutation({
    mutationFn: async (
      communityId: number,
      { tag, label }: { tag: { id: number; options: PropertyOption[] }; label: string }
    ) => {
      const existing = findOptionByLabel(tag, label);
      if (existing) return { option: existing, created: false };
      const option = { value: buildUniqueOptionSlug(label, tag.options), label: label.trim() };
      const saved = await updateTag(communityId, tag.id, { options: [...tag.options, option] });
      // The server keeps the options it holds, so the one asked for is only
      // there if it came back under this label.
      const stored = findOptionByLabel({ options: saved.options }, label);
      if (!stored) throw new Error("Option was not added");
      return { option: stored, created: true };
    },
    invalidate: (result) => {
      void invalidate(q.allTags());
      invalidateTagBearers();
      if (result.created) toast.success(t("input.optionAdded"));
    },
    errorKey: "properties:input.optionAddFailed",
  });
  return useCallback(
    (tag: { id: number; options: PropertyOption[] }, label: string) =>
      mutateAsync({ tag, label }).then(({ option }) => option),
    [mutateAsync]
  );
};

/** How many things of each taggable kind carry the tag, keyed by kind — the
 *  tag page's tabs, before any of their tables is read. With `choice`, those
 *  whose value holds that option. */
export const useTagCounts = (tagId: number | null, choice?: string | null) => {
  const communityId = useActiveCommunityId();
  return useGetTagCounts(communityId, tagId!, choice ? { choice } : undefined, {
    query: { enabled: !!tagId },
  });
};

/** One page of the things of one kind carrying the tag. The page in hand stays
 *  up while the next one is read. */
export const useTagEntities = (tagId: number, params: GetTagEntitiesParams) => {
  const communityId = useActiveCommunityId();
  return useGetTagEntities(communityId, tagId, params, {
    query: { placeholderData: keepPreviousData },
  });
};
