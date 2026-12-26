import { useRouter, useSearch } from "@tanstack/react-router";
import { useCallback, useMemo } from "react";

import type { FolderRead, Tool } from "@/api/generated/initiativeAPI.schemas";
import { useFolders } from "@/hooks/useFolders";
import { type FolderPlace, UNFILED } from "@/lib/folders";

const NONE: FolderRead[] = [];

/**
 * Which folder a tool's list is open on, kept in the URL so a link lands on it
 * and Back walks out of it, and the folders beside it. `initiativeId` is null
 * for a list that has none; `kept` is whether the reader shows them. A link
 * to a folder shows them whatever they keep, and one to a folder the reader
 * is not shown opens on all the rows.
 */
export const useOpenFolder = (tool: Tool, initiativeId: number | null, kept: boolean) => {
  const router = useRouter();
  const search = useSearch({ strict: false }) as { folder?: FolderPlace };
  const asked = initiativeId === null ? null : (search.folder ?? null);
  const shown = initiativeId !== null && (kept || asked !== null);
  const query = useFolders(tool, shown ? initiativeId : null);
  const folders = query.data ?? NONE;

  const folder = useMemo(() => folders.find(({ id }) => id === asked) ?? null, [folders, asked]);
  const place: FolderPlace = folder?.id ?? (asked === UNFILED && folders.length ? UNFILED : null);

  const open = useCallback(
    (next: FolderPlace) =>
      void router.navigate({
        to: ".",
        // Another folder's page means nothing in this one.
        search: ((prev: Record<string, unknown>) => ({
          ...prev,
          folder: next ?? undefined,
          page: undefined,
        })) as never,
      }),
    [router]
  );

  return {
    /** The reader shows folders, whether or not there are any. */
    shown,
    folders,
    folder,
    place,
    /** Whether the folder asked for is still to be found. */
    settling: asked !== null && query.isLoading,
    open,
    /** What the list asks for, being open there. */
    params:
      typeof place === "number"
        ? { folder_id: place }
        : place === UNFILED
          ? { unfiled: true as const }
          : {},
  };
};
