import { FolderInput, FolderPlus, Pencil, Trash2 } from "lucide-react";
import { type FormEvent, useState } from "react";
import { useTranslation } from "react-i18next";

import type { FolderRead, Tool } from "@/api/generated/initiativeAPI.schemas";
import { FolderPickerDialog } from "@/components/tools/folders/MoveToFolderDialog";
import { useCreateFolder, useDeleteFolder, useUpdateFolder } from "@/hooks/useFolders";
import { toast } from "@/lib/mascotToast";
import { Button } from "@/ui/button";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/ui/dialog";
import { DropdownMenuItem, DropdownMenuSeparator } from "@/ui/dropdown-menu";
import { Field } from "@/ui/field";
import { Input } from "@/ui/input";
import { RowActionsMenu } from "@/ui/row-actions-menu";

type Asking =
  | { what: "new"; parentId: number | null }
  | { what: "rename" | "move" | "trash"; folder: FolderRead };

/**
 * What can be done to a folder, for whoever may change them: its menu, and
 * the dialogs its entries open, which the page draws once (`dialogs`).
 */
export const useFolderActions = ({
  tool,
  initiativeId,
  onCreated,
  onTrashed,
}: {
  tool: Tool;
  initiativeId: number;
  onCreated: () => void;
  onTrashed: (folder: FolderRead) => void;
}) => {
  const { t } = useTranslation("common");
  // Kept while its dialog closes, so what it says doesn't change on the way out.
  const [asking, setAsking] = useState<Asking | null>(null);
  const [open, setOpen] = useState(false);
  const ask = (next: Asking) => {
    setAsking(next);
    setOpen(true);
  };
  const close = () => setOpen(false);
  const folder = asking && asking.what !== "new" ? asking.folder : null;

  const create = useCreateFolder({
    onSuccess: () => {
      close();
      onCreated();
    },
  });
  const update = useUpdateFolder({ onSuccess: close });
  const trash = useDeleteFolder({
    onSuccess: () => {
      close();
      toast.success(t("folders.trashed"));
      if (folder) onTrashed(folder);
    },
  });

  const menu = (target: FolderRead, className?: string) => (
    <RowActionsMenu subject={target.name} className={className}>
      <DropdownMenuItem onSelect={() => ask({ what: "new", parentId: target.id })}>
        <FolderPlus className="h-4 w-4" />
        {t("folders.newInside")}
      </DropdownMenuItem>
      <DropdownMenuItem onSelect={() => ask({ what: "rename", folder: target })}>
        <Pencil className="h-4 w-4" />
        {t("folders.rename")}
      </DropdownMenuItem>
      <DropdownMenuItem onSelect={() => ask({ what: "move", folder: target })}>
        <FolderInput className="h-4 w-4" />
        {t("folders.move")}
      </DropdownMenuItem>
      <DropdownMenuSeparator />
      <DropdownMenuItem
        className="text-destructive"
        onSelect={() => ask({ what: "trash", folder: target })}
      >
        <Trash2 className="h-4 w-4" />
        {t("folders.trash")}
      </DropdownMenuItem>
    </RowActionsMenu>
  );

  const naming = asking?.what === "new" || asking?.what === "rename";
  const dialogs = (
    <>
      <FolderNameDialog
        open={open && naming}
        onOpenChange={setOpen}
        title={t(folder ? "folders.renameTitle" : "folders.new")}
        action={t(folder ? "folders.rename" : "folders.create")}
        name={folder?.name ?? ""}
        pending={create.isPending || update.isPending}
        onName={(name) => {
          if (folder) update.mutate({ id: folder.id, name });
          else if (asking?.what === "new")
            create.mutate({ initiative_id: initiativeId, tool, name, parent_id: asking.parentId });
        }}
      />
      <FolderPickerDialog
        tool={tool}
        initiativeId={initiativeId}
        open={open && asking?.what === "move"}
        onOpenChange={setOpen}
        title={t("folders.moveTitle", { name: folder?.name })}
        none={t("folders.top")}
        moving={folder?.id}
        pending={update.isPending}
        onPick={(parent_id) => {
          if (folder) update.mutate({ id: folder.id, parent_id });
        }}
      />
      <ConfirmDialog
        open={open && asking?.what === "trash"}
        onOpenChange={setOpen}
        title={t("folders.trashTitle", { name: folder?.name })}
        description={t("folders.trashDescription")}
        confirmLabel={t("folders.trash")}
        destructive
        isLoading={trash.isPending}
        onConfirm={(event) => {
          event.preventDefault();
          if (folder) trash.mutate(folder.id);
        }}
      />
    </>
  );

  return {
    menu,
    dialogs,
    startNew: (parentId: number | null) => ask({ what: "new", parentId }),
    move: (id: number, parent_id: number | null) => update.mutate({ id, parent_id }),
  };
};

const FolderNameDialog = ({
  open,
  onOpenChange,
  title,
  action,
  name: starting,
  pending,
  onName,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  action: string;
  name: string;
  pending: boolean;
  onName: (name: string) => void;
}) => {
  const { t } = useTranslation("common");
  const [name, setName] = useState(starting);
  // Each opening starts from the folder's own name, or none.
  const [wasOpen, setWasOpen] = useState(open);
  if (wasOpen !== open) {
    setWasOpen(open);
    if (open) setName(starting);
  }
  const trimmed = name.trim();
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (trimmed) onName(trimmed);
  };
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md" aria-describedby={undefined}>
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <Field label={t("folders.name")}>
            <Input value={name} onChange={(event) => setName(event.target.value)} maxLength={255} />
          </Field>
          <DialogFooter>
            <Button type="submit" pending={pending} disabled={!trimmed || trimmed === starting}>
              {action}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
};
