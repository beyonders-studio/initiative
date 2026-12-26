import { FolderInput } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import type { Tool } from "@/api/generated/initiativeAPI.schemas";
import type { PageBulkAction } from "@/components/access/BulkAccessSection";
import { useToolCreateAccess } from "@/hooks/useInitiativeAccess";
import { Button } from "@/ui/button";
import { DropdownMenuItem } from "@/ui/dropdown-menu";

import { MoveToFolderDialog } from "./MoveToFolderDialog";

interface MoveToFolderOptions {
  tool: Tool;
  initiativeId: number | null;
  ids: number[];
  /** Called once they are moved. */
  onDone?: () => void;
  /** The reader may edit every one of them. */
  allowed?: boolean;
}

/**
 * "Move to folder", as a button and as a menu's item, for a tool's rows the
 * reader may edit and whose role creates in the tool, as the server says. Null for anyone else, and outside an initiative.
 */
export const useMoveToFolder = ({
  tool,
  initiativeId,
  ids,
  onDone,
  allowed = true,
}: MoveToFolderOptions): PageBulkAction | null => {
  const { t } = useTranslation("common");
  const [open, setOpen] = useState(false);
  const { canCreate } = useToolCreateAccess(tool, { initiativeId });
  if (initiativeId === null || !canCreate || !allowed) return null;

  return {
    button: (
      <Button
        key="folder"
        variant="outline"
        size="sm"
        disabled={ids.length === 0}
        onClick={() => setOpen(true)}
      >
        <FolderInput className="h-4 w-4" />
        {t("folders.moveItems")}
      </Button>
    ),
    item: (
      <DropdownMenuItem key="folder" onSelect={() => setOpen(true)}>
        <FolderInput />
        {t("folders.moveItems")}
      </DropdownMenuItem>
    ),
    dialog: (
      <MoveToFolderDialog
        key="folder"
        tool={tool}
        initiativeId={initiativeId}
        ids={ids}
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
