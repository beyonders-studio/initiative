import {
  type InfiniteData,
  keepPreviousData,
  useInfiniteQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

import {
  addCollectionFiles,
  createCollection,
  deleteCollection,
  getListCollectionFilesQueryKey,
  getListCollectionShapesQueryKey,
  listCollectionFiles,
  moveCollectionFile,
  removeCollectionFiles,
  setCollectionFileProperties,
  updateCollection,
  uploadFile,
  useGetCollectionFilesTimeline,
  useListCollectionShapes,
  useListCollections,
  useReadCollection,
} from "@/api/generated/files/files";
import type {
  CollectionCreate,
  CollectionFileListResponse,
  CollectionRead,
  CollectionUpdate,
  FileRead,
  GetCollectionFilesTimelineParams,
  ListCollectionFilesParams,
  PropertySummary,
  PropertyValueInput,
  TimelineResponse,
} from "@/api/generated/initiativeAPI.schemas";
import { ContentKind } from "@/api/generated/initiativeAPI.schemas";
import { itemsOf } from "@/api/items";
import { invalidate, q } from "@/api/query-keys";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useCommunityMutation, useOptimisticMutation } from "@/hooks/useApiMutation";
import { type FieldSaveKind, heldKey } from "@/hooks/useFieldSave";
import type { MutationOpts } from "@/types/mutation";
import type { QueryOpts } from "@/types/query";
import { nameWithoutExtension } from "@/ui/lib/fileUtils";

/** How many files a page of a collection's wall brings. */
const PAGE_SIZE = 60;

/** What a change to what is in a collection makes stale: every collection's
 *  card and list, and every file's read, which names its collections. */
export const invalidateCollectionContents = () => invalidate(q.allCollections(), q.allFiles());

/** An initiative's collections the reader can see, most recently changed
 *  first. */
export const useCollections = (initiativeId: number | null) => {
  const communityId = useActiveCommunityId();
  const params = { initiative_id: initiativeId ?? 0 };
  return useListCollections(communityId, params, { query: { enabled: initiativeId !== null } });
};

/** The ready-made shapes a new collection can start as, in the reader's
 *  language, read again when it changes. They change only with a release. */
export const useCollectionShapes = (enabled: boolean) => {
  const communityId = useActiveCommunityId();
  const { i18n } = useTranslation();
  return useListCollectionShapes(communityId, {
    query: {
      queryKey: [...getListCollectionShapesQueryKey(communityId), i18n.language],
      staleTime: Number.POSITIVE_INFINITY,
      enabled,
      select: itemsOf,
    },
  });
};

export const useCollection = (collectionId: number | null) => {
  const communityId = useActiveCommunityId();
  return useReadCollection(communityId, collectionId ?? 0, {
    query: { enabled: collectionId !== null && Number.isFinite(collectionId) },
  });
};

/** The filters a collection's file list takes, without the page. */
export type CollectionFilesParams = Omit<ListCollectionFilesParams, "page" | "page_size">;

/**
 * A collection's files, page by page, as somebody scrolls the wall.
 *
 * An infinite query rather than a page in the URL: a wall is scrolled, not
 * paged through, and what a page bounds is how much is fetched ahead of the
 * reader. `keepPreviousData` keeps the wall on screen while a changed filter
 * loads rather than blanking it.
 */
export const useCollectionFilesFeed = (
  collectionId: number | null,
  params?: CollectionFilesParams
) => {
  const communityId = useActiveCommunityId();
  return useInfiniteQuery({
    queryKey: getListCollectionFilesQueryKey(communityId, collectionId ?? 0, params),
    queryFn: ({ pageParam }) =>
      listCollectionFiles(communityId, collectionId ?? 0, {
        ...params,
        page: pageParam as number,
        page_size: PAGE_SIZE,
      }),
    initialPageParam: 1,
    getNextPageParam: (last: CollectionFileListResponse) =>
      last.has_next ? last.page + 1 : undefined,
    placeholderData: keepPreviousData,
    enabled: collectionId !== null && Number.isFinite(collectionId),
  });
};

/**
 * The months files were added to a collection in — what the timeline rail is
 * drawn from. Takes the list's filters, without its anchor: the rail is the
 * map, whichever month the list was jumped to.
 */
export const useCollectionFilesTimeline = (
  collectionId: number | null,
  params?: GetCollectionFilesTimelineParams,
  options?: QueryOpts<TimelineResponse>
) => {
  const communityId = useActiveCommunityId();
  const { enabled = true, ...rest } = options ?? {};
  return useGetCollectionFilesTimeline(communityId, collectionId ?? 0, params, {
    query: { enabled: collectionId !== null && Number.isFinite(collectionId) && enabled, ...rest },
  });
};

const collectionSaves = new Map<number, FieldSaveKind<{ properties: PropertySummary[] }, never>>();

/**
 * How a file's values of a collection's properties are saved, one at a time:
 * they are the collection's, so whoever may change it sets them, and its
 * lists and the file's own read show them.
 */
export const collectionPropertySaves = (collectionId: number) => {
  let kind = collectionSaves.get(collectionId);
  if (!kind) {
    const name = `collection-properties-${collectionId}`;
    kind = {
      name,
      readKey: (communityId, id) => heldKey(name, communityId, id),
      patch: () => Promise.reject(new Error("a file's collection properties take no patch")),
      properties: ContentKind.file,
      setProperties: (communityId, fileId, body) =>
        setCollectionFileProperties(communityId, collectionId, fileId, body).then(itemsOf),
      lists: () => q.allCollections(),
      itself: (fileId) => q.file(fileId),
    };
    collectionSaves.set(collectionId, kind);
  }
  return kind;
};

/** Make a collection of the files named: a collection never starts empty. */
export const useCreateCollection = (options?: MutationOpts<CollectionRead, CollectionCreate>) =>
  useCommunityMutation<CollectionRead, CollectionCreate>(
    {
      mutationFn: (communityId, body) => createCollection(communityId, body),
      invalidate: invalidateCollectionContents,
      errorKey: "files:collections.error",
    },
    options
  );

export const useUpdateCollection = (
  collectionId: number,
  options?: MutationOpts<CollectionRead, CollectionUpdate>
) =>
  useCommunityMutation<CollectionRead, CollectionUpdate>(
    {
      mutationFn: (communityId, body) => updateCollection(communityId, collectionId, body),
      invalidate: () => invalidate(q.allCollections()),
      errorKey: "files:collections.error",
    },
    options
  );

/** Send a collection to the trash. Its files stay where they are. */
export const useDeleteCollection = (options?: MutationOpts<void, number>) =>
  useCommunityMutation<void, number>(
    {
      mutationFn: (communityId, collectionId) => deleteCollection(communityId, collectionId),
      invalidate: invalidateCollectionContents,
      errorKey: "files:collections.error",
    },
    options
  );

/** Files to put in a collection, and the values of its properties each starts
 *  with: what its file page requires. */
export interface FilesToAdd {
  fileIds: number[];
  properties?: PropertyValueInput[];
}

/** Put files in a collection. One already in it stays as it is. */
export const useAddCollectionFiles = (
  collectionId: number,
  options?: MutationOpts<CollectionRead, FilesToAdd>
) =>
  useCommunityMutation<CollectionRead, FilesToAdd>(
    {
      mutationFn: (communityId, { fileIds, properties }) =>
        addCollectionFiles(communityId, collectionId, { file_ids: fileIds, properties }),
      invalidate: invalidateCollectionContents,
      errorKey: "files:collections.error",
    },
    options
  );

/** Take files out of a collection. The files stay where they are, and a
 *  collection left with none goes to the trash. */
export const useRemoveCollectionFiles = (
  collectionId: number,
  options?: MutationOpts<void, number[]>
) =>
  useCommunityMutation<void, number[]>(
    {
      mutationFn: (communityId, fileIds) =>
        removeCollectionFiles(communityId, collectionId, { file_ids: fileIds }),
      invalidate: invalidateCollectionContents,
      errorKey: "files:collections.error",
    },
    options
  );

/** A file dropped on another in its collection's order. */
export interface FileMove {
  fileId: number;
  /** The file it was dropped on, which it goes right before or right after. */
  beside: number;
  after: boolean;
}

/** `files` with the move made, and unchanged by one already made. */
export const withMove = <T extends { id: number }>(
  files: T[],
  { fileId, beside, after }: FileMove
): T[] => {
  const file = files.find(({ id }) => id === fileId);
  const rest = files.filter((each) => each !== file);
  const at = rest.findIndex(({ id }) => id === beside);
  if (!file || at === -1) return files;
  rest.splice(after ? at + 1 : at, 0, file);
  return rest;
};

/** Move a file in its collection's order, which everybody sees. `params` are
 *  the list's it was dragged in, whose pages show it moved at once. */
export const useMoveCollectionFile = (collectionId: number, params: CollectionFilesParams) => {
  const qc = useQueryClient();
  // Moves are saved in the order they were made, each where the one before left
  // the files, and only the last refetches what is shown.
  const mutationKey = ["moveCollectionFile", collectionId];
  return useOptimisticMutation<InfiniteData<CollectionFileListResponse>, void, FileMove>(
    {
      queryKey: (communityId) => getListCollectionFilesQueryKey(communityId, collectionId, params),
      apply: (feed, move) => {
        const moved = withMove(
          feed.pages.flatMap((page) => page.items),
          move
        );
        let start = 0;
        return {
          ...feed,
          pages: feed.pages.map((page) => {
            const items = moved.slice(start, start + page.items.length);
            start += page.items.length;
            return { ...page, items };
          }),
        };
      },
      mutationFn: (communityId, { fileId, beside, after }) =>
        moveCollectionFile(
          communityId,
          collectionId,
          fileId,
          after ? { after_file_id: beside } : { before_file_id: beside }
        ),
      invalidate: () => {
        if (qc.isMutating({ mutationKey }) <= 1) void invalidate(q.allCollections());
      },
      errorKey: "common:reorder.error",
    },
    { mutationKey, scope: { id: `moveCollectionFile:${collectionId}` } }
  );
};

/** A file to upload into a collection, with the values of its properties it
 *  starts with there. */
export interface FileToUpload {
  file: File;
  properties?: PropertyValueInput[];
}

/**
 * Upload one file into the collection's initiative and put it in the
 * collection. One pair of requests per file — a drop of forty is forty of
 * these, run a few at a time by the uploader, so one failure does not take the
 * rest with it.
 *
 * Deliberately invalidates nothing and toasts nothing: the uploader refreshes
 * the wall a few times over a drop rather than once per file, and reports
 * failures per file.
 */
export const useUploadToCollection = (
  collection: Pick<CollectionRead, "id" | "initiative_id"> | undefined,
  options?: MutationOpts<FileRead, FileToUpload>
) =>
  useCommunityMutation<FileRead, FileToUpload>(
    {
      mutationFn: async (communityId, { file, properties }) => {
        if (!collection) throw new Error("no collection to upload into");
        const uploaded = await uploadFile(communityId, {
          file,
          name: nameWithoutExtension(file.name),
          initiative_id: collection.initiative_id,
        });
        await addCollectionFiles(communityId, collection.id, {
          file_ids: [uploaded.id],
          properties,
        });
        return uploaded;
      },
    },
    options
  );
