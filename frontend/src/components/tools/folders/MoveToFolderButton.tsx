import { FolderInput } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import type { Tool } from "@/api/generated/initiativeAPI.schemas";
import { useToolCreateAccess } from "@/hooks/useInitiativeAccess";
import { Button } from "@/ui/button";

import { MoveToFolderDialog } from "./MoveToFolderDialog";

/**
 * "Move to folder", for a tool's rows the reader may edit and whose role
 * creates in the tool, as the server says. Nothing for anyone else.
 */
export const MoveToFolderButton = ({
  tool,
  initiativeId,
  ids,
  onDone,
}: {
  tool: Tool;
  initiativeId: number;
  ids: number[];
  /** Called once they are moved. */
  onDone?: () => void;
}) => {
  const { t } = useTranslation("common");
  const [open, setOpen] = useState(false);
  const { canCreate } = useToolCreateAccess(tool, { initiativeId });
  if (!canCreate) return null;

  return (
    <>
      <Button variant="outline" size="sm" disabled={ids.length === 0} onClick={() => setOpen(true)}>
        <FolderInput className="h-4 w-4" />
        {t("folders.moveItems")}
      </Button>
      <MoveToFolderDialog
        tool={tool}
        initiativeId={initiativeId}
        ids={ids}
        open={open}
        onOpenChange={setOpen}
        onDone={onDone}
      />
    </>
  );
};
