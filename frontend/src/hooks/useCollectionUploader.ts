import { useCallback, useSyncExternalStore } from "react";

import { addCollectionFiles, createFolder, listFolders } from "@/api/generated/files/files";
import {
  type FolderRead,
  type PropertyValueInput,
  type ResourceGrantSchema,
  Tool,
} from "@/api/generated/initiativeAPI.schemas";
import { itemsOf } from "@/api/items";
import { invalidate, q } from "@/api/query-keys";
import { relateMany } from "@/api/relationships";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useAppConfig } from "@/hooks/useAppConfig";
import { uploadOne } from "@/hooks/useFiles";
import { getErrorMessage, getHttpStatus } from "@/lib/errorMessage";
import { RESERVED_SIGILS } from "@/lib/mentions";
import { EndpointKind, type LinkedRef } from "@/lib/relationships";
import { nameWithoutExtension } from "@/ui/lib/fileUtils";
import type { DroppedFile } from "@/ui/lib/useFileDrop";

/** What one press of Upload sends, and where each of its files goes. */
export interface UploadBatch {
  initiativeId: number;
  files: DroppedFile[];
  /** The folder its loose files go in, and its dropped folders are made in;
   *  none for the top. */
  folderId: number | null;
  /** Who each file is shared with besides its owner. */
  grants: ResourceGrantSchema[];
  /** What each file is linked to. */
  links: LinkedRef[];
  /** The collection each file goes in, with the values it starts with there. */
  collection?: { id: number; properties?: PropertyValueInput[] };
  /** The name of a batch's one file, where somebody typed one. */
  name?: string;
}

/** A batch under way: its files' folders as they are found or made, and the
 *  files made that are not yet in its collection or linked. */
interface Running extends UploadBatch {
  communityId: number;
  /** Stops it when the account that queued it signs out. */
  stop: AbortController;
  /** Its puts into the collection and links still under way. */
  settling: number;
  folders: Map<string, Promise<number>>;
  beside?: Promise<FolderRead[]>;
  made: { jobId: number; fileId: number }[];
  left: number;
}

export type UploadStatus = "queued" | "uploading" | "done" | "failed";

export interface UploadJob {
  id: number;
  file: File;
  /** The folders it was in, the top one first. */
  folders: string[];
  batch: Running;
  status: UploadStatus;
  /** Why it failed — the server's answer, or too big to send. */
  error?: string;
  tooLarge?: boolean;
}

/** How many files go up at once. Enough to fill a connection; few enough
 *  that a drop of a hundred does not open a hundred requests. */
const CONCURRENCY = 3;

/** How many files are put in their collection and linked at once, and land
 *  between refreshes of the page mid-drop. A drop of a hundred shows itself
 *  arriving in tens rather than all at once at the end — and rather than a
 *  hundred refetches, which is a rate limit. */
const SETTLE_EVERY = 10;

/** The longest name a folder can have. */
const MAX_FOLDER_NAME = 255;

let nextId = 1;

/** A dropped folder's name as a folder can have it: without the characters
 *  that start a mention, and cut short. Empty when nothing is left. */
export const folderName = (name: string): string =>
  RESERVED_SIGILS.reduce((left, sigil) => left.replaceAll(sigil, ""), name)
    .trim()
    .slice(0, MAX_FOLDER_NAME)
    .trim();

/** The folder of that name beside `parentId` the uploader is shown, whatever
 *  its case, or one made there. Made meanwhile by somebody else, it is looked
 *  for again. */
const findOrMake = async (
  batch: Running,
  parentId: number | null,
  name: string
): Promise<number> => {
  const lower = name.toLowerCase();
  const known = async (fresh: boolean) => {
    if (fresh || !batch.beside) {
      batch.beside = listFolders(batch.communityId, {
        initiative_id: batch.initiativeId,
        tool: Tool.file,
      }).then(itemsOf);
    }
    const folders = await batch.beside;
    return folders.find(
      (folder) => folder.parent_id === parentId && folder.name.toLowerCase() === lower
    )?.id;
  };
  const there = await known(false);
  if (there !== undefined) return there;
  try {
    const made = await createFolder(batch.communityId, {
      initiative_id: batch.initiativeId,
      tool: Tool.file,
      name,
      parent_id: parentId,
    });
    return made.id;
  } catch (error) {
    if (getHttpStatus(error) === 409) {
      const since = await known(true);
      if (since !== undefined) return since;
    }
    throw error;
  }
};

// Kept outside React: a drop goes on going up while somebody opens one of its
// files or goes to another page, and the Files list and a collection's page
// show the same queue. Each community sees its own, and signing out forgets
// it all.
let jobs: UploadJob[] = [];
/** Files going up now. */
let running = 0;
const listeners = new Set<() => void>();
/** What each community is shown, until the queue next changes. */
const views = new Map<number, ReturnType<typeof summarize>>();

const summarize = (communityId: number) => {
  const mine = jobs.filter((job) => job.batch.communityId === communityId);
  return {
    jobs: mine,
    total: mine.length,
    done: mine.filter((job) => job.status === "done").length,
    failed: mine.filter((job) => job.status === "failed"),
    // Under way until its last files are in their collection and linked, not
    // only uploaded.
    active: mine.some(
      (job) => job.batch.settling > 0 || job.status === "queued" || job.status === "uploading"
    ),
  };
};

const view = (communityId: number) => {
  let found = views.get(communityId);
  if (!found) {
    found = summarize(communityId);
    views.set(communityId, found);
  }
  return found;
};

const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => listeners.delete(listener);
};

const changed = () => {
  views.clear();
  for (const listener of listeners) listener();
};

const mark = (ids: number[], change: Partial<UploadJob>) => {
  jobs = jobs.map((job) => (ids.includes(job.id) ? { ...job, ...change } : job));
  changed();
};

/** Put what was made in its collection and link it, then show it. */
const finish = async (batch: Running) => {
  const made = batch.made.splice(0);
  const fileIds = made.map(({ fileId }) => fileId);
  try {
    batch.stop.signal.throwIfAborted();
    if (fileIds.length > 0 && batch.collection) {
      await addCollectionFiles(batch.communityId, batch.collection.id, {
        file_ids: fileIds,
        properties: batch.collection.properties,
      });
    }
    if (fileIds.length > 0 && batch.links.length > 0) {
      await relateMany(batch.communityId, EndpointKind.file, fileIds, batch.links);
    }
  } catch (error) {
    mark(
      made.map(({ jobId }) => jobId),
      { status: "failed", error: getErrorMessage(error, "files:create.uploadError") }
    );
  } finally {
    batch.settling -= 1;
    changed();
  }
  void invalidate(q.allFiles(), q.allFolders(), q.relationships());
};

const upload = async (job: UploadJob) => {
  const { batch } = job;
  let change: Partial<UploadJob>;
  try {
    // Each folder it came in, found or made in turn, the top one first.
    let folderId = batch.folderId;
    for (const raw of job.folders) {
      const name = folderName(raw);
      // A name made only of what a folder cannot hold leaves its files in
      // the folder above.
      if (!name) continue;
      batch.stop.signal.throwIfAborted();
      const key = `${folderId}/${name.toLowerCase()}`;
      let folder = batch.folders.get(key);
      if (!folder) {
        folder = findOrMake(batch, folderId, name);
        batch.folders.set(key, folder);
      }
      folderId = await folder;
    }
    batch.stop.signal.throwIfAborted();
    const made = await uploadOne(batch.communityId, {
      file: job.file,
      name: batch.name ?? nameWithoutExtension(job.file.name),
      initiative_id: batch.initiativeId,
      folder_id: folderId ?? undefined,
      grants: batch.grants,
      signal: batch.stop.signal,
    });
    batch.made.push({ jobId: job.id, fileId: made.id });
    change = { status: "done" };
  } catch (error) {
    change = { status: "failed", error: getErrorMessage(error, "files:create.uploadError") };
  }
  batch.left -= 1;
  const settle = batch.made.length >= SETTLE_EVERY || batch.left === 0;
  // Counted before the file shows as done, so the last one does not end the
  // drop while its collection and links are still to come.
  if (settle) batch.settling += 1;
  mark([job.id], change);
  if (settle) await finish(batch);
};

/** Whenever there is room and something queued, start it. */
const pump = () => {
  const starting = jobs
    .filter((job) => job.status === "queued")
    .slice(0, Math.max(0, CONCURRENCY - running));
  if (starting.length === 0) return;
  running += starting.length;
  mark(
    starting.map((job) => job.id),
    { status: "uploading" }
  );
  for (const job of starting) {
    void upload(job).finally(() => {
      running -= 1;
      pump();
    });
  }
};

/** Stop and forget every upload: the account that queued them is leaving. */
export const forgetUploads = () => {
  for (const job of jobs) job.batch.stop.abort();
  jobs = [];
  changed();
};

/**
 * A queue of files on their way into Files, from a drop or a pick, on the
 * Files list and on a collection's page: each uploaded with its sharing, into
 * the folder it came in, made there as it is needed; then put in the
 * collection and linked, a few files at a time.
 *
 * One file at a time per slot, a few at a time, so a bad file fails on its own
 * and the rest go up. A file over the server's ceiling is refused here first,
 * in the same list, so somebody who dropped a folder sees "x.mov — too large"
 * beside the ones that worked rather than a toast per file.
 *
 * A dropped folder is made just before the first of its files goes up, its
 * parent first, so an empty folder is in view only while that file goes. One
 * of that name beside it, whatever its case, is taken instead, as a desktop
 * adds to a folder already there.
 */
export function useCollectionUploader() {
  const communityId = useActiveCommunityId();
  const queue = useSyncExternalStore(
    subscribe,
    () => view(communityId),
    () => view(communityId)
  );
  const { maxUploadBytes } = useAppConfig();

  const enqueue = useCallback(
    (batch: UploadBatch) => {
      const fits = ({ file }: DroppedFile) =>
        maxUploadBytes === null || file.size <= maxUploadBytes;
      const run: Running = {
        ...batch,
        communityId,
        stop: new AbortController(),
        settling: 0,
        folders: new Map(),
        made: [],
        left: batch.files.filter(fits).length,
      };
      jobs = [
        ...jobs,
        ...batch.files.map(
          (dropped): UploadJob => ({
            id: nextId++,
            ...dropped,
            batch: run,
            ...(fits(dropped)
              ? { status: "queued" as const }
              : { status: "failed" as const, tooLarge: true }),
          })
        ),
      ];
      changed();
      pump();
    },
    [communityId, maxUploadBytes]
  );

  const dismiss = useCallback(() => {
    jobs = jobs.filter((job) => job.batch.communityId !== communityId);
    changed();
  }, [communityId]);

  return { ...queue, enqueue, dismiss };
}

/** The queue a dialog hands its files to. */
export type Uploads = ReturnType<typeof useCollectionUploader>;
