import { Link } from "@tanstack/react-router";
import { useTranslation } from "react-i18next";

import type { FileRead } from "@/api/generated/initiativeAPI.schemas";
import { MoveToFolderButton } from "@/components/tools/files/folders/MoveToFolderButton";
import { useFolders } from "@/hooks/useFolders";
import { useCommunityPath } from "@/lib/communityUrl";
import { folderPath } from "@/lib/folders";
import { folderRoute } from "@/lib/tools";

/** The folder a file is in, a way to it, and the way to move the file to
 *  another for whoever may. */
export const FileFolder = ({
  file,
}: {
  file: Pick<FileRead, "id" | "initiative_id" | "folder_id" | "can">;
}) => {
  const { t } = useTranslation("files");
  const gp = useCommunityPath();
  const { data: folders } = useFolders(file.folder_id === null ? null : file.initiative_id);
  const path = folderPath(folders ?? [], file.folder_id);

  return (
    <>
      {path.length > 0 ? (
        <Link
          to={gp(folderRoute(file.initiative_id, path[path.length - 1].id))}
          className="min-w-0 truncate hover:underline"
        >
          {path.map(({ name }) => name).join(" / ")}
        </Link>
      ) : (
        <span className="text-muted-foreground">{t("folders.unfiled")}</span>
      )}
      {file.can.edit ? (
        <MoveToFolderButton initiativeId={file.initiative_id} fileIds={[file.id]} />
      ) : null}
    </>
  );
};
