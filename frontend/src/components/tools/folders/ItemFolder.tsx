import { Link } from "@tanstack/react-router";

import type { Tool } from "@/api/generated/initiativeAPI.schemas";
import { useFolderNames } from "@/hooks/useFolders";
import { useCommunityPath } from "@/lib/communityUrl";
import { folderRoute } from "@/lib/tools";

import { FolderPath } from "./FolderPath";

/** The folders a thing is in, under its name on its own page, as a way to the
 *  one that holds it. Nothing for one in none. */
export const ItemFolder = ({
  tool,
  initiativeId,
  folderId,
}: {
  tool: Tool;
  initiativeId: number | null | undefined;
  folderId: number | null | undefined;
}) => {
  const gp = useCommunityPath();
  const names = useFolderNames(tool, initiativeId ?? null, folderId);
  if (!initiativeId || folderId == null || names.length === 0) return null;
  return (
    <Link
      to={gp(folderRoute(initiativeId, folderId))}
      className="flex w-fit max-w-full hover:underline"
    >
      <FolderPath names={names} />
    </Link>
  );
};
