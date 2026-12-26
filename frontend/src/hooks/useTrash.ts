import { keepPreviousData } from "@tanstack/react-query";

import type {
  ContentKind,
  ListCommunityTrashParams,
  ListMyTrashParams,
  RestoreResponse,
  TrashListResponse,
} from "@/api/generated/initiativeAPI.schemas";
import {
  getListCommunityTrashQueryKey,
  getListMyTrashQueryKey,
  purgeTrashEntity,
  restoreTrashEntity,
  useListCommunityTrash,
  useListMyTrash,
} from "@/api/generated/trash/trash";
import { invalidate, q, type Spec } from "@/api/query-keys";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useApiMutation } from "@/hooks/useApiMutation";
import { queryClient } from "@/lib/queryClient";
import { isToolPluginKind } from "@/lib/toolPlugins";
import type { MutationOpts } from "@/types/mutation";
import type { QueryOpts } from "@/types/query";

// ── Queries ─────────────────────────────────────────────────────────────────

/**
 * One page of the current user's own trashed items across every community they
 * belong to, newest deletion first. Powers the personal trash view on the user
 * settings page — user-scoped, no community context. Restore/purge are addressed
 * per item via its `community_id`.
 */
export const useMyTrashList = (params: ListMyTrashParams, options?: QueryOpts<TrashListResponse>) =>
  useListMyTrash(params, { query: { placeholderData: keepPreviousData, ...options } });

/**
 * One page of the active community's trash, newest deletion first — the
 * community-admin settings view. Regular members never call this (the backend
 * 403s); they use {@link useMyTrashList} instead.
 */
export const useCommunityTrashList = (
  params: ListCommunityTrashParams,
  options?: QueryOpts<TrashListResponse>
) => {
  const communityId = useActiveCommunityId();
  return useListCommunityTrash(communityId, params, {
    query: { placeholderData: keepPreviousData, ...options },
  });
};

// ── Mutations ───────────────────────────────────────────────────────────────

/** What the built-in trash holds: a tool, a kind inside one, or a comment,
 * an initiative or a tag. */
export type EntityType = ContentKind | "comment" | "folder" | "initiative" | "tag";

// Maps entity_type -> what a restore makes stale, so the row reappears in
// active lists across the app without an explicit reload. Child entities (task,
// comment) name their parent tool's lists; a tool plug-in's rows are read
// again by kind.
const RESTORED: Partial<Record<string, () => Spec>> = {
  project: q.allProjects,
  wiki: q.allWikis,
  wiki_page: q.allWikis,
  task: q.allTasks,
  file: q.allFiles,
  comment: q.allComments,
  initiative: q.allInitiatives,
  tag: q.allTags,
  calendar: q.allCalendars,
  calendar_event: q.allCalendarEvents,
  post: q.allPosts,
  collection: q.allCollections,
  folder: q.folderContents,
  dashboard: q.allDashboards,
  contact: q.allContacts,
  form: q.allForms,
  form_response: q.allForms,
} satisfies Record<EntityType, () => Spec>;

export type RestoreTrashVars = {
  // The item's community — restore is community-scoped, and the cross-community /me view
  // surfaces items from several communities, so it travels with each row.
  communityId: number;
  /** A built-in kind, or a tool plug-in's. */
  entityType: string;
  entityId: number;
};

// Both trash views (personal /me and the item's community), every page of each
// (the keys without params are prefixes), so the row disappears from both.
const invalidateTrash = (communityId: number) => {
  void queryClient.invalidateQueries({ queryKey: getListMyTrashQueryKey() });
  void queryClient.invalidateQueries({ queryKey: getListCommunityTrashQueryKey(communityId) });
};

export const useRestoreTrashEntity = (options?: MutationOpts<RestoreResponse, RestoreTrashVars>) =>
  useApiMutation<RestoreResponse, RestoreTrashVars>(
    {
      mutationFn: ({ communityId, entityType, entityId }) =>
        restoreTrashEntity(communityId, entityType, entityId),
      invalidate: (_restored, { communityId, entityType }) => {
        invalidateTrash(communityId);
        const restored = isToolPluginKind(entityType) ? q.pluginToolRows : RESTORED[entityType];
        if (restored) void invalidate(restored());
      },
      errorKey: "trash:restoreError",
    },
    options
  );

export type PurgeTrashVars = {
  // Purge is community-scoped + admin-only; only reachable from the community view,
  // but it still travels with the row for consistency with restore.
  communityId: number;
  entityType: string;
  entityId: number;
};

export const usePurgeTrashEntity = (options?: MutationOpts<void, PurgeTrashVars>) =>
  useApiMutation<void, PurgeTrashVars>(
    {
      mutationFn: async ({ communityId, entityType, entityId }) => {
        await purgeTrashEntity(communityId, entityType, entityId);
      },
      invalidate: (_none, { communityId }) => invalidateTrash(communityId),
      errorKey: "trash:purgeError",
    },
    options
  );
