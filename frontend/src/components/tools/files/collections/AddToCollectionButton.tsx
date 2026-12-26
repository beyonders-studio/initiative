import { useState } from "react";
import { useTranslation } from "react-i18next";

import { Tool } from "@/api/generated/initiativeAPI.schemas";
import type { PageBulkAction } from "@/components/access/BulkAccessSection";
import { useToolCreateAccess } from "@/hooks/useInitiativeAccess";
import { COLLECTION_ICON } from "@/lib/collections";
import { Button } from "@/ui/button";
import { DropdownMenuItem } from "@/ui/dropdown-menu";

import { AddToCollectionDialog } from "./AddToCollectionDialog";

interface AddToCollectionOptions {
  initiativeId: number | null;
  fileIds: number[];
  /** Called once the files are in. */
  onDone?: () => void;
}

/**
 * "Add to collection", as a button and as a menu's item, for whoever's role
 * creates files in the initiative — the right that changes its collections,
 * as the server says. Null for anyone else, and outside an initiative.
 */
export const useAddToCollection = ({
  initiativeId,
  fileIds,
  onDone,
}: AddToCollectionOptions): PageBulkAction | null => {
  const { t } = useTranslation("files");
  const [open, setOpen] = useState(false);
  const { canCreate } = useToolCreateAccess(Tool.file, { initiativeId });
  if (initiativeId === null || !canCreate) return null;

  return {
    button: (
      <Button
        key="collection"
        variant="outline"
        size="sm"
        disabled={fileIds.length === 0}
        onClick={() => setOpen(true)}
      >
        <COLLECTION_ICON className="h-4 w-4" />
        {t("collections.addTo")}
      </Button>
    ),
    item: (
      <DropdownMenuItem key="collection" onSelect={() => setOpen(true)}>
        <COLLECTION_ICON />
        {t("collections.addTo")}
      </DropdownMenuItem>
    ),
    dialog: (
      <AddToCollectionDialog
        key="collection"
        initiativeId={initiativeId}
        fileIds={fileIds}
        open={open}
        onOpenChange={setOpen}
        onDone={onDone}
      />
    ),
  };
};

export const AddToCollectionButton = (props: AddToCollectionOptions) => {
  const adding = useAddToCollection(props);
  return adding ? (
    <>
      {adding.button}
      {adding.dialog}
    </>
  ) : null;
};
