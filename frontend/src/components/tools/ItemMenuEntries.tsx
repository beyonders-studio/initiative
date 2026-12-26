/**
 * The entries an item inside a tool shares with every tool's menu
 * (`useToolItemMenu`): an event, a wiki page, a form response, a tool
 * plug-in's item. Each kind's menu draws its own actions between them.
 */
import { Capacitor } from "@capacitor/core";
import { Link, useRouter } from "@tanstack/react-router";
import {
  ArrowRight,
  Bell,
  BellOff,
  ExternalLink,
  History,
  Link as LinkIcon,
  Send,
} from "lucide-react";
import { Fragment, type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";

import type { ContentKind } from "@/api/generated/initiativeAPI.schemas";
import { SendToDialog, useSentLink } from "@/components/access/SendTo";
import { useCopyLink } from "@/hooks/useCopyLink";
import { useSubscription } from "@/hooks/usePersonalItems";
import { useCommunityPath } from "@/lib/communityUrl";
import { DropdownMenuItem, DropdownMenuSeparator } from "@/ui/dropdown-menu";

/** A browser tab, which neither the desktop app nor a phone has. */
const opensTabs = !Capacitor.isNativePlatform();

/** A menu's groups in order, each split from the one before, an empty one
 *  left out. */
export const menuGroups = (groups: ReactNode[][]): ReactNode[] =>
  groups
    .map((group) => group.filter(Boolean))
    .filter((group) => group.length > 0)
    .map((group, index) => (
      // biome-ignore lint/suspicious/noArrayIndexKey: the groups are fixed and in order.
      <Fragment key={index}>
        {index > 0 ? <DropdownMenuSeparator /> : null}
        {group}
      </Fragment>
    ));

/** Open, and in a browser Open in new tab: where an item in a list leads,
 *  community-relative. */
export const OpenEntries = ({ to, search }: { to: string; search?: Record<string, string> }) => {
  const { t } = useTranslation("common");
  const gp = useCommunityPath();
  const router = useRouter();
  return (
    <>
      <DropdownMenuItem asChild>
        <Link to={gp(to)} search={search}>
          <ArrowRight />
          {t("itemMenu.open")}
        </Link>
      </DropdownMenuItem>
      {opensTabs ? (
        <DropdownMenuItem asChild>
          <a
            href={router.buildLocation({ to: gp(to), search }).href}
            target="_blank"
            rel="noopener"
          >
            <ExternalLink />
            {t("itemMenu.openInNewTab")}
          </a>
        </DropdownMenuItem>
      ) : null}
    </>
  );
};

/** Version history from a list: the item's page, with its history showing. */
export const HistoryEntry = ({ to, search }: { to: string; search?: Record<string, string> }) => {
  const { t } = useTranslation("history");
  const gp = useCommunityPath();
  const router = useRouter();
  return (
    <DropdownMenuItem
      onSelect={() => void router.navigate({ to: gp(to), search, state: { openHistory: true } })}
    >
      <History />
      {t("open")}
    </DropdownMenuItem>
  );
};

export const SubscribeEntry = ({
  kind,
  id,
  communityId,
}: {
  kind: string;
  id: number;
  communityId?: number;
}) => {
  const { t } = useTranslation("common");
  const subscription = useSubscription(kind, id, communityId);
  return (
    <DropdownMenuItem disabled={!subscription.ready} onSelect={subscription.toggle}>
      {subscription.subscribed ? <BellOff /> : <Bell />}
      {t(subscription.subscribed ? "subscribe.remove" : "subscribe.add")}
    </DropdownMenuItem>
  );
};

/** The `/go/` link Send's Copy link copies, which opens in anyone's browser. */
export const CopyLinkEntry = ({ kind, id }: { kind: string; id: number }) => {
  const { t } = useTranslation("access");
  const copyLink = useCopyLink();
  const link = useSentLink(kind, id);
  return (
    <DropdownMenuItem onSelect={() => void copyLink(link)}>
      <LinkIcon />
      {t("send.copyLink")}
    </DropdownMenuItem>
  );
};

/** Send…, and the dialog it opens, drawn outside the menu so it outlives
 *  the menu closing. */
export const useSendEntry = (kind: ContentKind, id: number) => {
  const { t } = useTranslation("access");
  const [sending, setSending] = useState(false);
  return {
    item: (
      <DropdownMenuItem key="send" onSelect={() => setSending(true)}>
        <Send />
        {t("send.button")}
      </DropdownMenuItem>
    ),
    dialog: sending ? (
      <SendToDialog open onOpenChange={setSending} kind={kind} entityId={id} />
    ) : null,
  };
};
