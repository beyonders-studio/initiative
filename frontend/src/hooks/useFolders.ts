import {
  createFolder,
  deleteFolder,
  moveFilesToFolder,
  updateFolder,
  useListFolders,
} from "@/api/generated/files/files";
import type {
  BulkResponse,
  FolderCreate,
  FolderFilesMove,
  FolderRead,
  FolderUpdate,
} from "@/api/generated/initiativeAPI.schemas";
import { itemsOf } from "@/api/items";
import { invalidate, q } from "@/api/query-keys";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useCommunityMutation } from "@/hooks/useApiMutation";
import type { MutationOpts } from "@/types/mutation";

/** The folders of an initiative's Files the reader is shown, by name. */
export const useFolders = (initiativeId: number | null) => {
  const communityId = useActiveCommunityId();
  return useListFolders(
    communityId,
    { initiative_id: initiativeId ?? 0 },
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

export const useCreateFolder = (options?: MutationOpts<FolderRead, FolderCreate>) =>
  useCommunityMutation<FolderRead, FolderCreate>(
    {
      mutationFn: (communityId, body) => createFolder(communityId, body),
      invalidate: () => invalidate(q.allFolders()),
      errorKey: "files:folders.error",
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
      invalidate: () => invalidate(q.allFiles()),
      errorKey: "files:folders.error",
    },
    options
  );

/** Send a folder to the trash with what is in it. */
export const useDeleteFolder = (options?: MutationOpts<void, number>) =>
  useCommunityMutation<void, number>(
    {
      mutationFn: (communityId, id) => deleteFolder(communityId, id),
      invalidate: () => invalidate(q.allFiles()),
      errorKey: "files:folders.error",
    },
    options
  );

/** Put files in a folder, or take them out of the one they are in. */
export const useMoveFilesToFolder = (options?: MutationOpts<BulkResponse, FolderFilesMove>) =>
  useCommunityMutation<BulkResponse, FolderFilesMove>(
    {
      mutationFn: (communityId, body) => moveFilesToFolder(communityId, body),
      invalidate: () => invalidate(q.allFiles()),
      errorKey: "files:folders.error",
    },
    options
  );
