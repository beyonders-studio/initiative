/**
 * Changing and deleting many things of one kind: tasks, tags, a built-in
 * tool's rows or a tool plug-in's. Each request (`/edit/{kind}/bulk`,
 * `/delete/{kind}/bulk`) changes every thing it names or none of them, each
 * as its own route would; a selection larger than one request takes goes in
 * turns.
 */
import { deleteEntities, editEntities } from "@/api/generated/bulk/bulk";
import {
  type BulkEditRequestChanges,
  type BulkResponse,
  ContentKind,
  SearchEntityType,
} from "@/api/generated/initiativeAPI.schemas";
import { invalidate, q, type Spec } from "@/api/query-keys";
import { listsOf } from "@/hooks/toolHooks";
import { useCommunityMutation } from "@/hooks/useApiMutation";
import { tagBearers } from "@/hooks/useTags";
import { StoppedPartway } from "@/lib/errorMessage";
import type { MutationOpts } from "@/types/mutation";

/** The most things one bulk request names (`BULK_IDS_MAX` on the server). */
const BULK_CHUNK = 500;

/** `ids` sent `BULK_CHUNK` at a time, in turns, and how many the answers
 *  count between them. A turn refused after others went through refreshes
 *  what they made stale (`refresh`) and throws `StoppedPartway`, naming them. */
export const inTurns = async (
  ids: number[],
  send: (entityIds: number[]) => Promise<BulkResponse>,
  refresh: () => unknown
): Promise<BulkResponse> => {
  let updated_count = 0;
  for (let start = 0; start < ids.length; start += BULK_CHUNK) {
    try {
      updated_count += (await send(ids.slice(start, start + BULK_CHUNK))).updated_count;
    } catch (reason) {
      if (start === 0) throw reason;
      void refresh();
      throw new StoppedPartway(ids.slice(0, start), ids.length, reason);
    }
  }
  return { updated_count };
};

/** The ids a bulk action changed before it stopped partway; none otherwise. */
export const doneBefore = (error: unknown): Set<number> =>
  new Set(error instanceof StoppedPartway ? error.done : []);

/** What a change to many of `kind` makes stale. */
const staleAfter = (kind: string): Spec[] => {
  if (kind === ContentKind.task) return [q.allTasks()];
  // A file shows in its collections and folders too.
  if (kind === ContentKind.file) return [q.allFiles()];
  if (kind === SearchEntityType.tag) return [q.allTags(), ...tagBearers()];
  return [listsOf(kind)];
};

/** Things of one kind, and the change for every one of them: the kind's own
 *  update, as its single route takes it. */
export interface EditMany {
  ids: number[];
  changes: BulkEditRequestChanges;
}

/** Make one change to every one of `ids`, things of `kind`. */
export const useEditMany = (kind: string, options?: MutationOpts<BulkResponse, EditMany>) =>
  useCommunityMutation<BulkResponse, EditMany>(
    {
      mutationFn: (communityId, { ids, changes }) =>
        inTurns(
          ids,
          (entity_ids) => editEntities(communityId, kind, { entity_ids, changes }),
          () => invalidate(...staleAfter(kind))
        ),
      invalidate: () => invalidate(...staleAfter(kind)),
      errorKey: "common:bulkActions.editError",
    },
    options
  );

/** Put every one of `ids`, things of `kind`, in the trash. */
export const useDeleteMany = (kind: string, options?: MutationOpts<BulkResponse, number[]>) =>
  useCommunityMutation<BulkResponse, number[]>(
    {
      mutationFn: (communityId, ids) =>
        inTurns(
          ids,
          (entity_ids) => deleteEntities(communityId, kind, { entity_ids }),
          () => invalidate(...staleAfter(kind))
        ),
      invalidate: () => invalidate(...staleAfter(kind)),
      errorKey: "common:bulkActions.deleteError",
    },
    options
  );
