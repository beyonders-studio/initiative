import { useTranslation } from "react-i18next";

import type { Tool } from "@/api/generated/initiativeAPI.schemas";
import { useFolderNames } from "@/hooks/useFolders";
import { FOLDER_ICON, folderPathText } from "@/lib/folders";

/** The folders a thing is in, the top one first, in muted text under its
 *  name: a file's name is unique only in its folder, so a list read flat, a
 *  search and a picker need it to tell two apart. Nothing for one in none. */
export const FolderPath = ({ names }: { names: readonly string[] | null | undefined }) => {
  const { t } = useTranslation("common");
  if (!names?.length) return null;
  const path = folderPathText(names);
  return (
    <span className="flex min-w-0 items-center gap-1 text-muted-foreground text-xs" title={path}>
      <FOLDER_ICON className="h-3 w-3 shrink-0" aria-hidden />
      <span className="sr-only">{t("folders.folder")}</span>
      <span className="truncate">{path}</span>
    </span>
  );
};

/** {@link FolderPath} for one of a tool's rows, from the folder it is in. */
export const RowFolderPath = ({
  tool,
  initiativeId,
  folderId,
}: {
  tool: Tool;
  initiativeId: number | null;
  folderId: number | null | undefined;
}) => <FolderPath names={useFolderNames(tool, initiativeId, folderId)} />;
