/**
 * What any tool's item offers, the same from its ⋯ on its own page and from a
 * right click or a long press on it in a list. Four groups, each entry shown
 * only where the item's `can` allows it: Open; the kind's own actions,
 * Settings, Duplicate and Version history; Pin, Bookmark, Subscribe, Send,
 * Copy link and Export as; Archive and Delete, last and in red. A kind adds
 * only its own actions (`own`).
 */
import { Capacitor } from "@capacitor/core";
import { Link, useRouter } from "@tanstack/react-router";
import {
  Archive,
  ArchiveRestore,
  ArrowRight,
  Bell,
  BellOff,
  Bookmark,
  BookmarkMinus,
  Copy,
  ExternalLink,
  History,
  Link as LinkIcon,
  Pin,
  PinOff,
  Send,
  Settings,
  Trash2,
} from "lucide-react";
import { Fragment, type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";

import { type ContentKind, Tool } from "@/api/generated/initiativeAPI.schemas";
import { SendToDialog, useSentLink } from "@/components/access/SendTo";
import { type ExportableItem, useExportAsMenu } from "@/components/exports/ItemExportButton";
import { useDuplicateTools } from "@/hooks/toolHooks";
import { useArchiveEntity, useUnarchiveEntity } from "@/hooks/useArchive";
import { useDeleteMany } from "@/hooks/useBulk";
import { useCopyLink } from "@/hooks/useCopyLink";
import { useIsBookmarked, useSubscription, useToggleBookmark } from "@/hooks/usePersonalItems";
import { useCommunityPath } from "@/lib/communityUrl";
import { toast } from "@/lib/mascotToast";
import { toolPluginListRoute, toolPluginSettingsRoute } from "@/lib/toolPlugins";
import { isBuiltInTool, toolListRoute, toolSettingsRoute } from "@/lib/tools";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import { ContextMenuContent } from "@/ui/context-menu";
import { DropdownMenuItem, DropdownMenuSeparator } from "@/ui/dropdown-menu";

import { ItemMenu } from "./ItemMenu";
import { usePin } from "./PinButton";

/** What the menu reads of an item: a list's row or its page's. */
export type ToolMenuItem = ExportableItem & {
  initiative_id: number | null;
  archived_at?: string | null;
  /** A template, which anyone who reads it may copy. */
  is_template?: boolean;
};

export interface ToolItemMenuOptions {
  /** Where the item opens, community-relative, for a list's menu: Open leads
   *  there, and Version history opens the page with it showing. */
  to?: string;
  /** The kind's own actions, first in their group. */
  own?: ReactNode;
  /** The page's own Version history (`useVersionHistoryMenu`'s `item`). */
  history?: ReactNode;
  /** Once deleted: a page leaves for its list. */
  onDeleted?: () => void;
}

/** A browser tab, which neither the desktop app nor a phone has. */
const opensTabs = !Capacitor.isNativePlatform();

/** The menu's entries, and the dialogs they open, drawn outside the menu so
 *  they outlive it closing. */
export const useToolItemMenu = (
  tool: string,
  item: ToolMenuItem,
  { to, own, history, onDeleted }: ToolItemMenuOptions = {}
): { items: ReactNode; dialogs: ReactNode } => {
  const { t } = useTranslation(["common", "access", "history"]);
  const gp = useCommunityPath();
  const router = useRouter();
  const { id, name, can, initiative_id: initiativeId } = item;
  const builtIn = isBuiltInTool(tool) ? tool : null;
  const [sending, setSending] = useState(false);
  const [deleting, setDeleting] = useState(false);

  const pin = usePin(tool, id, initiativeId);
  const bookmarked = useIsBookmarked(tool, id);
  const bookmark = useToggleBookmark();
  const subscription = useSubscription(tool, id);
  const copyLink = useCopyLink();
  const link = useSentLink(tool, id);
  const exportAs = useExportAsMenu(tool, builtIn ? item : undefined);
  const duplicate = useDuplicateTools(tool, {
    onSuccess: (copies) =>
      toast.success(t("common:bulkActions.duplicated", { count: copies.length })),
  });
  const archive = useArchiveEntity({
    onSuccess: () => toast.success(t("common:toolSettings.archive.archived", { name })),
  });
  const unarchive = useUnarchiveEntity({
    onSuccess: () => toast.success(t("common:toolSettings.archive.unarchived", { name })),
  });
  const remove = useDeleteMany(tool, {
    onSuccess: () => {
      toast.success(t("common:toolSettings.deleted", { name }));
      setDeleting(false);
      onDeleted?.();
    },
  });

  const archived = Boolean(item.archived_at);
  const settings = builtIn
    ? toolSettingsRoute(builtIn, initiativeId, id)
    : initiativeId !== null && toolPluginSettingsRoute(initiativeId, tool, id);
  const opened = to ? gp(to) : null;

  const groups: ReactNode[][] = [
    opened
      ? [
          <DropdownMenuItem key="open" asChild>
            <Link to={opened}>
              <ArrowRight />
              {t("common:itemMenu.open")}
            </Link>
          </DropdownMenuItem>,
          opensTabs ? (
            <DropdownMenuItem key="tab" asChild>
              <a href={router.buildLocation({ to: opened }).href} target="_blank" rel="noopener">
                <ExternalLink />
                {t("common:itemMenu.openInNewTab")}
              </a>
            </DropdownMenuItem>
          ) : null,
        ]
      : [],
    [
      own,
      can.edit && settings ? (
        <DropdownMenuItem key="settings" asChild>
          <Link to={gp(settings)}>
            <Settings />
            {t("common:toolSettings.title")}
          </Link>
        </DropdownMenuItem>
      ) : null,
      // A post is written again rather than copied (the settings' rule).
      tool !== Tool.post && (can.edit || item.is_template) ? (
        <DropdownMenuItem
          key="duplicate"
          disabled={duplicate.isPending}
          onSelect={() => duplicate.mutate([id])}
        >
          <Copy />
          {t("common:bulkActions.duplicate")}
        </DropdownMenuItem>
      ) : null,
      opened && can.edit ? (
        <DropdownMenuItem
          key="history"
          onSelect={() => void router.navigate({ to: opened, state: { openHistory: true } })}
        >
          <History />
          {t("history:open")}
        </DropdownMenuItem>
      ) : (
        history
      ),
    ],
    [
      pin.canPin ? (
        <DropdownMenuItem key="pin" disabled={pin.busy} onSelect={pin.toggle}>
          {pin.pinned ? <PinOff /> : <Pin />}
          {t(pin.pinned ? "common:pin.remove" : "common:pin.add")}
        </DropdownMenuItem>
      ) : null,
      <DropdownMenuItem
        key="bookmark"
        disabled={bookmark.isPending}
        onSelect={() =>
          bookmark.mutate({ tool, entityId: id, next: !bookmarked, name, initiativeId })
        }
      >
        {bookmarked ? <BookmarkMinus /> : <Bookmark />}
        {t(bookmarked ? "common:bookmark.remove" : "common:bookmark.add")}
      </DropdownMenuItem>,
      <DropdownMenuItem
        key="subscribe"
        disabled={!subscription.ready}
        onSelect={subscription.toggle}
      >
        {subscription.subscribed ? <BellOff /> : <Bell />}
        {t(subscription.subscribed ? "common:subscribe.remove" : "common:subscribe.add")}
      </DropdownMenuItem>,
      builtIn ? (
        <DropdownMenuItem key="send" onSelect={() => setSending(true)}>
          <Send />
          {t("access:send.button")}
        </DropdownMenuItem>
      ) : null,
      <DropdownMenuItem key="link" onSelect={() => void copyLink(link)}>
        <LinkIcon />
        {t("access:send.copyLink")}
      </DropdownMenuItem>,
      exportAs,
    ],
    [
      archived && can.unarchive ? (
        <DropdownMenuItem
          key="unarchive"
          disabled={unarchive.isPending}
          onSelect={() => unarchive.mutate({ entityType: tool, entityId: id })}
        >
          <ArchiveRestore />
          {t("common:toolSettings.archive.unarchive")}
        </DropdownMenuItem>
      ) : !archived && can.edit ? (
        <DropdownMenuItem
          key="archive"
          className="text-destructive"
          disabled={archive.isPending}
          onSelect={() => archive.mutate({ entityType: tool, entityId: id })}
        >
          <Archive />
          {t("common:toolSettings.archive.archive")}
        </DropdownMenuItem>
      ) : null,
      can.delete ? (
        <DropdownMenuItem
          key="delete"
          className="text-destructive"
          onSelect={() => setDeleting(true)}
        >
          <Trash2 />
          {t("common:delete")}
        </DropdownMenuItem>
      ) : null,
    ],
  ];

  const items = groups
    .map((group) => group.filter(Boolean))
    .filter((group) => group.length > 0)
    .map((group, index) => (
      // biome-ignore lint/suspicious/noArrayIndexKey: the groups are fixed and in order.
      <Fragment key={index}>
        {index > 0 ? <DropdownMenuSeparator /> : null}
        {group}
      </Fragment>
    ));

  const dialogs = (
    <>
      {sending && builtIn ? (
        <SendToDialog
          open={sending}
          onOpenChange={setSending}
          kind={builtIn as ContentKind}
          entityId={id}
        />
      ) : null}
      <ConfirmDialog
        open={deleting}
        onOpenChange={setDeleting}
        title={t("common:toolSettings.deleteConfirmTitle", { name })}
        description={t("common:toolSettings.deleteConfirmDescription")}
        confirmLabel={t("common:delete")}
        onConfirm={() => remove.mutate([id])}
        isLoading={remove.isPending}
        destructive
      />
    </>
  );

  return { items, dialogs };
};

/** An item's right-click menu in a list, for a {@link ContextMenuArea}. */
export const ToolItemContextMenu = ({
  tool,
  item,
  to,
}: {
  tool: string;
  item: ToolMenuItem;
  to: string;
}) => {
  const { items, dialogs } = useToolItemMenu(tool, item, { to });
  return (
    <>
      <ContextMenuContent>{items}</ContextMenuContent>
      {dialogs}
    </>
  );
};

/** The ⋯ beside an item's name on its own page: its list menu without Open,
 *  with the page's own Version history. Deleted, it leaves for its list. */
export const ToolItemPageMenu = ({
  tool,
  item,
  own,
  history,
}: {
  tool: string;
  item: ToolMenuItem;
  own?: ReactNode;
  history: ReactNode;
}) => {
  const router = useRouter();
  const gp = useCommunityPath();
  const { items, dialogs } = useToolItemMenu(tool, item, {
    own,
    history,
    onDeleted: () =>
      void router.navigate({
        to: gp(
          isBuiltInTool(tool)
            ? toolListRoute(tool, item.initiative_id)
            : toolPluginListRoute(item.initiative_id ?? 0, tool)
        ),
      }),
  });
  return (
    <>
      <ItemMenu>{items}</ItemMenu>
      {dialogs}
    </>
  );
};
