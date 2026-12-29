import { ArrowRightLeft } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { AdminSurface, type ContactRead, Tool } from "@/api/generated/initiativeAPI.schemas";
import { type ToolMenuItem, useToolItemMenu } from "@/components/tools/ToolItemMenu";
import { useCommunityPlugins } from "@/hooks/useCommunityPlugins";
import { useMoveContact } from "@/hooks/useContacts";
import { useHeldSurfaces } from "@/hooks/useCustomRoles";
import { toast } from "@/lib/mascotToast";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import { ContextMenuContent } from "@/ui/context-menu";
import { DropdownMenuItem } from "@/ui/dropdown-menu";

/**
 * Move, which takes an initiative's contact into the community's own: for
 * whoever may edit it and holds the community's contacts, with the plug-in
 * there to hold them. Its confirmation is drawn outside the menu, so it
 * outlives the menu closing.
 */
export const useContactMove = (
  contact: ToolMenuItem | undefined,
  onMoved?: (moved: ContactRead) => void
) => {
  const { t } = useTranslation("contacts");
  const [moving, setMoving] = useState(false);
  const holds = useHeldSurfaces().holds(AdminSurface.community_contacts);
  const hasPlugin = Boolean(
    useCommunityPlugins().data?.items.some((plugin) => plugin.tool === Tool.contact)
  );
  const move = useMoveContact(contact?.id ?? 0, {
    onSuccess: (moved) => {
      setMoving(false);
      toast.success(t("move.moved"));
      onMoved?.(moved);
    },
  });
  if (!contact || contact.initiative_id === null || !contact.can.edit || !holds || !hasPlugin) {
    return { item: null, dialog: null };
  }
  return {
    item: (
      <DropdownMenuItem key="move" onSelect={() => setMoving(true)}>
        <ArrowRightLeft />
        {t("move.action")}
      </DropdownMenuItem>
    ),
    dialog: (
      <ConfirmDialog
        open={moving}
        onOpenChange={setMoving}
        title={t("move.title", { name: contact.name })}
        description={t("move.description")}
        confirmLabel={t("move.confirm")}
        onConfirm={() => move.mutate()}
        isLoading={move.isPending}
        loadingLabel={t("move.moving")}
      />
    ),
  };
};

/** A contact's right-click menu in a list: every tool's, with Move. */
export const ContactContextMenu = ({ item, to }: { item: ToolMenuItem; to: string }) => {
  const move = useContactMove(item);
  const { items, dialogs } = useToolItemMenu(Tool.contact, item, { to, own: move.item });
  return (
    <>
      <ContextMenuContent>{items}</ContextMenuContent>
      {dialogs}
      {move.dialog}
    </>
  );
};
