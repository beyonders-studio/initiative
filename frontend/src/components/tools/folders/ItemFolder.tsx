import { Link } from "@tanstack/react-router";
import { useTranslation } from "react-i18next";

import type { Tool } from "@/api/generated/initiativeAPI.schemas";
import { useFolders } from "@/hooks/useFolders";
import { useCommunityPath } from "@/lib/communityUrl";
import { folderPath, folderPathText } from "@/lib/folders";
import { folderRoute } from "@/lib/tools";

import { MoveToFolderButton } from "./MoveToFolderButton";

/** The folder a tool's row is in, a way to it, and the way to move the row to
 *  another for whoever may. */
export const ItemFolder = ({
  tool,
  id,
  initiativeId,
  folderId,
  canEdit,
}: {
  tool: Tool;
  id: number;
  initiativeId: number;
  folderId: number | null;
  canEdit: boolean;
}) => {
  const { t } = useTranslation("common");
  const gp = useCommunityPath();
  const { data: folders } = useFolders(tool, folderId === null ? null : initiativeId);
  const path = folderPath(folders ?? [], folderId);

  return (
    <>
      {path.length > 0 ? (
        <Link
          to={gp(folderRoute(initiativeId, path[path.length - 1].id))}
          className="min-w-0 truncate hover:underline"
        >
          {folderPathText(path.map(({ name }) => name))}
        </Link>
      ) : (
        <span className="text-muted-foreground">{t("folders.unfiled")}</span>
      )}
      {canEdit ? <MoveToFolderButton tool={tool} initiativeId={initiativeId} ids={[id]} /> : null}
    </>
  );
};
