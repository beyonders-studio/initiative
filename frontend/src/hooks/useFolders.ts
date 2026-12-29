import { useMemo } from "react";

import {
  createFolder,
  deleteFolder,
  moveItemsToFolder,
  updateFolder,
  useListFolders,
} from "@/api/generated/files/files";
import type {
  BulkResponse,
  FolderCreate,
  FolderItemsMove,
  FolderRead,
  FolderUpdate,
  Tool,
} from "@/api/generated/initiativeAPI.schemas";
import { itemsOf } from "@/api/items";
import { invalidate, q } from "@/api/query-keys";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useCommunityMutation } from "@/hooks/useApiMutation";
import { folderPath } from "@/lib/folders";
import type { MutationOpts } from "@/types/mutation";

/** The folders of one of an initiative's tools the reader is shown, by name. */
export const useFolders = (tool: Tool, initiativeId: number | null) => {
  const communityId = useActiveCommunityId();
  return useListFolders(
    communityId,
    { initiative_id: initiativeId ?? 0, tool },
    {
      query: {
        enabled: initiativeId !== null,
        select: itemsOf,
        // Another initiative's folders, or ones since hidden, are not these.
        placeholderData: undefined,
      },
    }
  );
};

/** The names of the folders one of a tool's rows is in, the top one first.
 *  A row in none reads no folders. */
export const useFolderNames = (
  tool: Tool,
  initiativeId: number | null,
  folderId: number | null | undefined
): string[] => {
  const { data: folders } = useFolders(tool, folderId == null ? null : initiativeId);
  return useMemo(
    () => folderPath(folders ?? [], folderId ?? null).map(({ name }) => name),
    [folders, folderId]
  );
};

export const useCreateFolder = (options?: MutationOpts<FolderRead, FolderCreate>) =>
  useCommunityMutation<FolderRead, FolderCreate>(
    {
      mutationFn: (communityId, body) => createFolder(communityId, body),
      invalidate: () => invalidate(q.allFolders()),
      errorKey: "common:folders.error",
    },
    options
  );

type UpdateFolderVars = FolderUpdate & { id: number };

/** Rename a folder, or move it into another. */
export const useUpdateFolder = (options?: MutationOpts<FolderRead, UpdateFolderVars>) =>
  useCommunityMutation<FolderRead, UpdateFolderVars>(
    {
      mutationFn: (communityId, { id, ...body }) => updateFolder(communityId, id, body),
      // Moved, it is counted and listed under another.
      invalidate: () => invalidate(q.folderContents()),
      errorKey: "common:folders.error",
    },
    options
  );

/** Send a folder to the trash with what is in it. */
export const useDeleteFolder = (options?: MutationOpts<void, number>) =>
  useCommunityMutation<void, number>(
    {
      mutationFn: (communityId, id) => deleteFolder(communityId, id),
      invalidate: () => invalidate(q.folderContents()),
      errorKey: "common:folders.error",
    },
    options
  );

/** Put a tool's rows in a folder, or take them out of the one they are in. */
export const useMoveToFolder = (options?: MutationOpts<BulkResponse, FolderItemsMove>) =>
  useCommunityMutation<BulkResponse, FolderItemsMove>(
    {
      mutationFn: (communityId, body) => moveItemsToFolder(communityId, body),
      invalidate: () => invalidate(q.folderContents()),
      errorKey: "common:folders.error",
    },
    options
  );
