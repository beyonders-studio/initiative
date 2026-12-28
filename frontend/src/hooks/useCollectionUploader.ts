import { useCallback, useSyncExternalStore } from "react";

import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useAppConfig } from "@/hooks/useAppConfig";
import {
  dismissUploads,
  enqueueUploads,
  subscribeToUploads,
  type UploadBatch,
  uploadsIn,
} from "@/lib/uploadQueue";

/** The upload queue as the open community sees it, and what puts files in it. */
export function useCollectionUploader() {
  const communityId = useActiveCommunityId();
  const queue = useSyncExternalStore(
    subscribeToUploads,
    () => uploadsIn(communityId),
    () => uploadsIn(communityId)
  );
  const { maxUploadBytes } = useAppConfig();

  const enqueue = useCallback(
    (batch: UploadBatch) => enqueueUploads(batch, communityId, maxUploadBytes),
    [communityId, maxUploadBytes]
  );
  const dismiss = useCallback(() => dismissUploads(communityId), [communityId]);

  return { ...queue, enqueue, dismiss };
}

/** The queue a dialog hands its files to. */
export type Uploads = ReturnType<typeof useCollectionUploader>;
