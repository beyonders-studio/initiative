import { useMemo } from "react";
import { useTranslation } from "react-i18next";

import type { Tool } from "@/api/generated/initiativeAPI.schemas";
import { useFolders, useMoveToFolder } from "@/hooks/useFolders";
import { FOLDER_ICON, folderPath, foldersInOrder, folderTree } from "@/lib/folders";
import { toast } from "@/lib/mascotToast";
import { Command, CommandEmpty, CommandInput, CommandItem, CommandList } from "@/ui/command";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/ui/dialog";

type FolderPickerDialogProps = {
  tool: Tool;
  initiativeId: number;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  /** What picking no folder is called. */
  none: string;
  /** A folder that is moving: neither it nor anything in it can take it. */
  moving?: number;
  pending: boolean;
  onPick: (folderId: number | null) => void;
};

/** Pick one of a tool's folders in an initiative, or none: what dragging does, for a
 *  phone, a keyboard and a selection. */
export const FolderPickerDialog = ({
  tool,
  initiativeId,
  open,
  onOpenChange,
  title,
  none,
  moving,
  pending,
  onPick,
}: FolderPickerDialogProps) => {
  const { t } = useTranslation("common");
  const { data: folders } = useFolders(tool, open ? initiativeId : null);
  const rows = useMemo(
    () =>
      foldersInOrder(folderTree(folders ?? [])).flatMap(({ folder, depth }) => {
        const path = folderPath(folders ?? [], folder.id);
        return path.some(({ id }) => id === moving)
          ? []
          : [{ folder, depth, path: path.map(({ name }) => name).join(" / ") }];
      }),
    [folders, moving]
  );

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>{t("folders.moveDescription")}</DialogDescription>
        </DialogHeader>
        <Command>
          <CommandInput placeholder={t("folders.search")} />
          <CommandList>
            <CommandEmpty>{t("folders.noneFound")}</CommandEmpty>
            <CommandItem value={none} disabled={pending} onSelect={() => onPick(null)}>
              {none}
            </CommandItem>
            {rows.map(({ folder, depth, path }) => (
              // Named by its path and id: two folders can share a name.
              <CommandItem
                key={folder.id}
                value={`${path} ${folder.id}`}
                aria-label={path}
                disabled={pending}
                onSelect={() => onPick(folder.id)}
              >
                <span
                  className="flex min-w-0 items-center gap-2"
                  style={{ paddingInlineStart: `${Math.min(depth, 6)}rem` }}
                >
                  <FOLDER_ICON className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden />
                  <span className="truncate">{folder.name}</span>
                </span>
              </CommandItem>
            ))}
          </CommandList>
        </Command>
      </DialogContent>
    </Dialog>
  );
};

/** Move a tool's rows, and say where they went. */
export const useMoveItems = (tool: Tool, initiativeId: number | null, onDone?: () => void) => {
  const { t } = useTranslation("common");
  const { data: folders } = useFolders(tool, initiativeId);
  return useMoveToFolder({
    onSuccess: (_moved, { item_ids, folder_id }) => {
      const count = item_ids.length;
      const name = folders?.find(({ id }) => id === folder_id)?.name;
      toast.success(
        folder_id === null
          ? t("folders.movedOut", { count })
          : t("folders.movedTo", { count, name: name ?? t("folders.folder") })
      );
      onDone?.();
    },
  });
};

type MoveToFolderDialogProps = {
  tool: Tool;
  initiativeId: number;
  /** The rows to move, all of the initiative. */
  ids: number[];
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onDone?: () => void;
};

/** "Move to folder", for a tool's rows. */
export const MoveToFolderDialog = ({
  tool,
  initiativeId,
  ids,
  open,
  onOpenChange,
  onDone,
}: MoveToFolderDialogProps) => {
  const { t } = useTranslation("common");
  const move = useMoveItems(tool, initiativeId, () => {
    onDone?.();
    onOpenChange(false);
  });
  return (
    <FolderPickerDialog
      tool={tool}
      initiativeId={initiativeId}
      open={open}
      onOpenChange={onOpenChange}
      title={t("folders.moveItemsTitle", { count: ids.length })}
      none={t("folders.unfiled")}
      pending={move.isPending}
      onPick={(folder_id) => move.mutate({ tool, item_ids: ids, folder_id })}
    />
  );
};
