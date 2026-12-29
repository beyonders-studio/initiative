import { Link, useNavigate } from "@tanstack/react-router";
import {
  Check,
  Copy,
  ExternalLink,
  EyeOff,
  FileStack,
  Home,
  Pencil,
  Send,
  Settings2,
  Trash2,
} from "lucide-react";
import { type ReactNode, useContext, useState } from "react";
import { useTranslation } from "react-i18next";

import type { WikiPageSummary, WikiRead } from "@/api/generated/initiativeAPI.schemas";
import { ContentKind, ItemMode, Tool, WikiPageKind } from "@/api/generated/initiativeAPI.schemas";
import { ItemMenu } from "@/components/tools/ItemMenu";
import {
  CopyLinkEntry,
  HistoryEntry,
  menuGroups,
  OpenEntries,
  SubscribeEntry,
  useSendEntry,
} from "@/components/tools/ItemMenuEntries";
import { useKeepItemMode } from "@/hooks/usePersonalItems";
import {
  useDeleteWikiPage,
  useDuplicateWikiPage,
  useUpdateWiki,
  useUpdateWikiPage,
} from "@/hooks/useWikis";
import { useCommunityPath } from "@/lib/communityUrl";
import { toast } from "@/lib/mascotToast";
import { toolDetailRoute, wikiFileRoute, wikiPageRoute } from "@/lib/tools";
import { Button } from "@/ui/button";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import { ContextMenuContent } from "@/ui/context-menu";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/ui/dropdown-menu";

import { AsRightClickMenu } from "./WikiPageTree";

interface WikiPageActionsProps {
  wiki: WikiRead;
  page: WikiPageSummary;
  canWrite: boolean;
  initiativeId: number;
  /** Takes a file back out of the wiki. Only a file row has one. */
  onRemoveFile?: () => void;
}

interface WikiPageMenuOptions extends WikiPageActionsProps {
  /** Where the row leads, community-relative, for the tree's menu: Open and
   *  Edit lead there, and Version history opens the page with it showing. */
  to?: string;
  /** The page's own Version history (`useVersionHistoryMenu`'s `item`). */
  history?: ReactNode;
  /** The page's Export as (`useExportAsMenu`). */
  exportAs?: ReactNode;
}

/**
 * What can be done to a wiki page, the same from its row in the tree and
 * from the ⋯ over the page: Edit, Set as home, Use as template, Publish or
 * Mark as draft, Duplicate and Version history; Subscribe, Send, Copy link
 * and Export as; Delete. A file in the wiki opens as a file and is taken
 * back out of it. Another wiki's page is managed in that wiki: here it is
 * only opened and shared.
 */
const useWikiPageMenu = ({
  wiki,
  page,
  canWrite,
  initiativeId,
  onRemoveFile,
  to,
  history,
  exportAs,
}: WikiPageMenuOptions): { items: ReactNode; dialogs: ReactNode } => {
  const { t } = useTranslation(["wikis", "common"]);
  const gp = useCommunityPath();
  const navigate = useNavigate();
  const keepMode = useKeepItemMode();
  const updateWiki = useUpdateWiki(wiki.id);
  const deletePage = useDeleteWikiPage(wiki.id);
  const updatePage = useUpdateWikiPage(wiki.id, page.id);
  const duplicatePage = useDuplicateWikiPage(wiki.id, {
    onSuccess: (copy) => {
      toast.success(t("common:subToolDuplicate.done"));
      void navigate({ to: gp(wikiPageRoute(initiativeId, wiki.id, copy.id)) });
    },
  });
  const send = useSendEntry(ContentKind.wiki_page, page.id);
  const [confirmingDelete, setConfirmingDelete] = useState(false);

  const manages = canWrite && page.wiki_id === wiki.id;
  const isHome = wiki.home_page_id === page.id;
  const isTemplate = wiki.template_page_id === page.id;
  const open = to ? [<OpenEntries key="open" to={to} />] : [];

  if (page.kind === WikiPageKind.file) {
    return {
      items: menuGroups([
        open,
        [
          <DropdownMenuItem key="file" asChild>
            <Link to={gp(toolDetailRoute(Tool.file, initiativeId, page.id))}>
              <ExternalLink />
              {t("files.openFile")}
            </Link>
          </DropdownMenuItem>,
        ],
        [<CopyLinkEntry key="link" kind={Tool.file} id={page.id} />],
        [
          manages && onRemoveFile ? (
            <DropdownMenuItem key="remove" className="text-destructive" onSelect={onRemoveFile}>
              <Trash2 />
              {t("files.remove")}
            </DropdownMenuItem>
          ) : null,
        ],
      ]),
      dialogs: null,
    };
  }

  const items = menuGroups([
    open,
    [
      ...(manages
        ? [
            // The other way into writing, from the tree, without opening the
            // page to read first. Over the page, its bar offers it.
            to ? (
              <DropdownMenuItem
                key="edit"
                onSelect={() =>
                  void keepMode("wiki_page", page.id, ItemMode.editing).then(() =>
                    navigate({ to: gp(to) })
                  )
                }
              >
                <Pencil />
                {t("viewMode.edit")}
              </DropdownMenuItem>
            ) : null,
            <DropdownMenuItem
              key="home"
              onSelect={() =>
                updateWiki.mutate(
                  { home_page_id: page.id },
                  { onSuccess: () => toast.success(t("pages.homeSet")) }
                )
              }
              disabled={isHome}
            >
              {isHome ? <Check /> : <Home />}
              {isHome ? t("pages.isHome") : t("page.setHome")}
            </DropdownMenuItem>,
            <DropdownMenuItem
              key="template"
              onSelect={() =>
                updateWiki.mutate(
                  { template_page_id: page.id },
                  { onSuccess: () => toast.success(t("settings.saved")) }
                )
              }
              disabled={isTemplate}
            >
              {isTemplate ? <Check /> : <FileStack />}
              {isTemplate ? t("page.isTemplate") : t("page.useAsTemplate")}
            </DropdownMenuItem>,
            // A draft is a page only the people who write here are shown. It is
            // how you leave something half-finished in a wiki people read.
            <DropdownMenuItem
              key="draft"
              onSelect={() =>
                updatePage.mutate(
                  { is_draft: !page.is_draft },
                  {
                    onSuccess: () =>
                      toast.success(page.is_draft ? t("page.published") : t("page.drafted")),
                  }
                )
              }
            >
              {page.is_draft ? <Send /> : <EyeOff />}
              {page.is_draft ? t("page.publish") : t("page.markDraft")}
            </DropdownMenuItem>,
            <DropdownMenuItem
              key="duplicate"
              disabled={duplicatePage.isPending}
              onSelect={() => duplicatePage.mutate(page.id)}
            >
              <Copy />
              {duplicatePage.isPending
                ? t("common:subToolDuplicate.duplicating")
                : t("common:subToolDuplicate.action")}
            </DropdownMenuItem>,
          ]
        : []),
      to && manages ? <HistoryEntry key="history" to={to} /> : history,
    ],
    [
      <SubscribeEntry key="subscribe" kind={ContentKind.wiki_page} id={page.id} />,
      send.item,
      <CopyLinkEntry key="link" kind={ContentKind.wiki_page} id={page.id} />,
      exportAs,
    ],
    [
      manages ? (
        <DropdownMenuItem
          key="delete"
          className="text-destructive"
          onSelect={() => setConfirmingDelete(true)}
        >
          <Trash2 />
          {t("page.delete")}
        </DropdownMenuItem>
      ) : null,
    ],
  ]);

  const dialogs = (
    <>
      {send.dialog}
      <ConfirmDialog
        open={confirmingDelete}
        onOpenChange={setConfirmingDelete}
        title={t("pages.deleteTitle")}
        description={t("pages.deleteDescription")}
        confirmLabel={t("page.delete")}
        onConfirm={() =>
          deletePage.mutate(page.id, {
            onSuccess: () => {
              toast.success(t("pages.deleted"));
              void navigate({
                to: gp(toolDetailRoute(Tool.wiki, initiativeId, wiki.id)),
              });
            },
          })
        }
      />
    </>
  );

  return { items, dialogs };
};

/**
 * What can be done to this page, as opposed to the wiki.
 *
 * It lives on the page's own row in the tree, beside the grip that moves it:
 * the tree is where a page is a thing you manage, and the page itself is where
 * it is a thing you read. Revealed on hover like every other row control, so a
 * wiki being read is a wiki with nothing in the way of the words. A right
 * click or a long press on the row opens the same menu.
 */
export const WikiPageActions = (props: WikiPageActionsProps) => {
  const { t } = useTranslation("wikis");
  const { wiki, page, canWrite, initiativeId } = props;
  const rightClick = useContext(AsRightClickMenu);
  const { items, dialogs } = useWikiPageMenu({
    ...props,
    to:
      page.kind === WikiPageKind.file
        ? wikiFileRoute(initiativeId, wiki.id, page.id)
        : wikiPageRoute(initiativeId, page.wiki_id, page.id),
  });

  if (rightClick) {
    return (
      <>
        <ContextMenuContent>{items}</ContextMenuContent>
        {dialogs}
      </>
    );
  }
  // Another wiki's page is managed in that wiki: here it is only listed.
  if (!canWrite || page.wiki_id !== wiki.id) {
    return null;
  }

  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            variant="ghost"
            size="icon"
            className="hidden h-6 w-0 shrink-0 overflow-hidden p-0 opacity-0 transition-all focus-visible:w-6 focus-visible:opacity-100 group-hover/page:w-6 group-hover/page:opacity-100 motion-reduce:transition-none md:flex"
            aria-label={t("page.actions")}
          >
            <Settings2 className="size-3.5" aria-hidden />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-64">
          {items}
        </DropdownMenuContent>
      </DropdownMenu>
      {dialogs}
    </>
  );
};

/** The ⋯ over a page as it is read: its row's menu, without Open and Edit,
 *  which the bar over the page offers. */
export const WikiPageMenu = ({
  history,
  exportAs,
  ...props
}: WikiPageActionsProps & { history: ReactNode; exportAs: ReactNode }) => {
  const { items, dialogs } = useWikiPageMenu({ ...props, history, exportAs });
  return (
    <>
      <ItemMenu variant="ghost" className="size-8">
        {items}
      </ItemMenu>
      {dialogs}
    </>
  );
};
