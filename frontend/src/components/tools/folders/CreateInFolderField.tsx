import { useTranslation } from "react-i18next";

import type { FolderRead } from "@/api/generated/initiativeAPI.schemas";
import { FOLDER_ICON } from "@/lib/folders";
import { Label } from "@/ui/label";

/** In a create dialog, the folder its list is open on, which the new row goes
 *  in. */
export const CreateInFolderField = ({ folder }: { folder: Pick<FolderRead, "name"> }) => {
  const { t } = useTranslation("common");
  return (
    <div className="space-y-2">
      <Label>{t("folders.folder")}</Label>
      <div className="flex items-center gap-2 rounded-md border px-3 py-2 text-sm">
        <FOLDER_ICON className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden />
        <span className="min-w-0 truncate">{folder.name}</span>
      </div>
    </div>
  );
};
