import { FolderInput } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { Tool } from "@/api/generated/initiativeAPI.schemas";
import { useToolCreateAccess } from "@/hooks/useInitiativeAccess";
import { Button } from "@/ui/button";

import { MoveToFolderDialog } from "./MoveToFolderDialog";

/**
 * "Move to folder", for files the reader may edit and whose role creates files
 * in the initiative, as the server says. Nothing for anyone else.
 */
export const MoveToFolderButton = ({
  initiativeId,
  fileIds,
  onDone,
}: {
  initiativeId: number;
  fileIds: number[];
  /** Called once the files are moved. */
  onDone?: () => void;
}) => {
  const { t } = useTranslation("files");
  const [open, setOpen] = useState(false);
  const { canCreate } = useToolCreateAccess(Tool.file, { initiativeId });
  if (!canCreate) return null;

  return (
    <>
      <Button
        variant="outline"
        size="sm"
        disabled={fileIds.length === 0}
        onClick={() => setOpen(true)}
      >
        <FolderInput className="h-4 w-4" />
        {t("folders.moveFiles")}
      </Button>
      <MoveToFolderDialog
        initiativeId={initiativeId}
        fileIds={fileIds}
        open={open}
        onOpenChange={setOpen}
        onDone={onDone}
      />
    </>
  );
};
