import { FolderInput } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { Tool } from "@/api/generated/initiativeAPI.schemas";
import type { PageBulkAction } from "@/components/access/BulkAccessSection";
import { useToolCreateAccess } from "@/hooks/useInitiativeAccess";
import { Button } from "@/ui/button";
import { DropdownMenuItem } from "@/ui/dropdown-menu";

import { MoveToFolderDialog } from "./MoveToFolderDialog";

interface MoveToFolderOptions {
  initiativeId: number | null;
  fileIds: number[];
  /** Called once the files are moved. */
  onDone?: () => void;
  /** The reader may edit every one of the files. */
  allowed?: boolean;
}

/**
 * "Move to folder", as a button and as a menu's item, for files the reader
 * may edit and whose role creates files in the initiative, as the server
 * says. Null for anyone else, and outside an initiative.
 */
export const useMoveToFolder = ({
  initiativeId,
  fileIds,
  onDone,
  allowed = true,
}: MoveToFolderOptions): PageBulkAction | null => {
  const { t } = useTranslation("files");
  const [open, setOpen] = useState(false);
  const { canCreate } = useToolCreateAccess(Tool.file, { initiativeId });
  if (initiativeId === null || !canCreate || !allowed) return null;

  return {
    button: (
      <Button
        key="folder"
        variant="outline"
        size="sm"
        disabled={fileIds.length === 0}
        onClick={() => setOpen(true)}
      >
        <FolderInput className="h-4 w-4" />
        {t("folders.moveFiles")}
      </Button>
    ),
    item: (
      <DropdownMenuItem key="folder" onSelect={() => setOpen(true)}>
        <FolderInput />
        {t("folders.moveFiles")}
      </DropdownMenuItem>
    ),
    dialog: (
      <MoveToFolderDialog
        key="folder"
        initiativeId={initiativeId}
        fileIds={fileIds}
        open={open}
        onOpenChange={setOpen}
        onDone={onDone}
      />
    ),
  };
};

export const MoveToFolderButton = (props: MoveToFolderOptions) => {
  const moving = useMoveToFolder(props);
  return moving ? (
    <>
      {moving.button}
      {moving.dialog}
    </>
  ) : null;
};
