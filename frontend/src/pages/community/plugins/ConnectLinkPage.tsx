import { useLocation, useNavigate, useParams, useSearch } from "@tanstack/react-router";
import { type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";

import { useCommunities } from "@/hooks/useCommunities";
import {
  useCommunityPluginDetail,
  useConnectPlugin,
  useUpdatePluginSetting,
} from "@/hooks/useCommunityPluginDetail";
import { useCommunityPlugins } from "@/hooks/useCommunityPlugins";
import { useConnectFlow } from "@/hooks/useConnectFlow";
import { useMarketplaceListing } from "@/hooks/useMarketplace";
import { connectingApp } from "@/lib/appConnect";
import { toast } from "@/lib/mascotToast";
import type { PluginLinkSearch } from "@/lib/pluginLink";
import { Button } from "@/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/ui/card";
import { localized } from "@/ui/lib/localized";
import { SkeletonRegion } from "@/ui/page-skeletons";
import { Skeleton } from "@/ui/skeleton";

const Frame = ({
  title,
  description,
  children,
}: {
  title: string;
  description?: string;
  children?: ReactNode;
}) => (
  <div className="flex min-h-app flex-col items-center justify-center px-4 py-12">
    <Card className="w-full max-w-md">
      <CardHeader className="items-center text-center">
        <CardTitle>{title}</CardTitle>
        {description ? <CardDescription>{description}</CardDescription> : null}
      </CardHeader>
      {children ? <CardContent className="space-y-3">{children}</CardContent> : null}
    </Card>
  </div>
);

const Loading = ({ title }: { title: string }) => (
  <Frame title={title}>
    <SkeletonRegion>
      <Skeleton className="h-10 w-full" />
    </SkeletonRegion>
  </Frame>
);

/**
 * A vendor's link to connect a plug-in, in the community chosen for it
 * (`PluginLinkPage`). Only the seat connects the community's own account. The
 * plug-in is added first, through the marketplace's own install, which comes
 * back here. Then the page shows each setting the link fills in and what it
 * replaces, and Connect writes them and starts the connection's flow.
 */
export function ConnectLinkPage() {
  const { t } = useTranslation("plugins");
  const { publicId, connectionId } = useParams({ strict: false }) as {
    publicId: string;
    connectionId: string;
  };
  const search = useSearch({ strict: false }) as PluginLinkSearch;
  const here = useLocation({ select: (location) => location.href });
  const navigate = useNavigate();
  const { activeCommunity } = useCommunities();
  const listingQuery = useMarketplaceListing(publicId);
  const installs = useCommunityPlugins();
  const listing = listingQuery.data;

  if (!activeCommunity) return <Loading title={t("link.title")} />;
  if (!activeCommunity.can.seat) {
    return (
      <Frame
        title={t("link.title")}
        description={t("link.notTheSeat", { community: activeCommunity.name })}
      />
    );
  }
  if (listingQuery.isError || installs.isError) {
    return <Frame title={t("link.title")} description={t("link.unavailable")} />;
  }
  if (!listing || !installs.data) return <Loading title={t("link.title")} />;

  const install = installs.data.items.find((plugin) => plugin.listing_uid === listing.uid);
  if (!install) {
    return (
      <Frame
        title={t("link.connectTitle", { name: listing.name })}
        description={t("link.addFirst", { name: listing.name, community: activeCommunity.name })}
      >
        <Button
          className="w-full"
          onClick={() =>
            void navigate({
              to: "/c/$communityId/marketplace/$publicId",
              params: { communityId: String(activeCommunity.id), publicId },
              search: { next: here },
            })
          }
        >
          {t("link.add", { name: listing.name })}
        </Button>
      </Frame>
    );
  }
  return (
    <Confirm
      pluginId={install.id}
      name={listing.name}
      community={activeCommunity.name}
      connectionId={connectionId}
      values={search.settings ?? {}}
    />
  );
}

/** What the link fills in, and Connect. A link naming a setting or a
 *  connection the plug-in does not declare connects nothing. */
const Confirm = ({
  pluginId,
  name,
  community,
  connectionId,
  values,
}: {
  pluginId: number;
  name: string;
  community: string;
  connectionId: string;
  values: Record<string, string>;
}) => {
  const { t, i18n } = useTranslation("plugins");
  const detail = useCommunityPluginDetail(pluginId);
  const setSetting = useUpdatePluginSetting(pluginId);
  const connect = useConnectPlugin(pluginId);
  const flow = useConnectFlow();
  const [busy, setBusy] = useState(false);
  const title = t("link.connectTitle", { name });

  if (detail.isError) return <Frame title={title} description={t("link.unavailable")} />;
  const plugin = detail.data;
  if (!plugin) return <Loading title={title} />;

  const connection = plugin.connections.find((each) => each.id === connectionId);
  const settings = plugin.settings.filter((setting) => setting.key in values);
  if (connection?.scope !== "static" || settings.length !== Object.keys(values).length) {
    return <Frame title={title} description={t("link.notThisPlugin", { name })} />;
  }

  const go = async () => {
    setBusy(true);
    try {
      for (const setting of settings) {
        const value = values[setting.key];
        if (setting.value !== value) await setSetting.mutateAsync({ key: setting.key, value });
      }
      const started = await connect.mutateAsync(connectionId);
      if (!started.connect_url) {
        toast.error(t("connections.connectUnavailable"));
      } else if (connectingApp()) {
        await flow.open(started.connect_url);
      } else {
        // Nothing to come back to here: the flow ends on the landing page.
        window.location.assign(started.connect_url);
        return;
      }
    } catch {
      // The write that failed said why.
    }
    setBusy(false);
  };

  return (
    <Frame title={title} description={t("link.connectBody", { name, community })}>
      <dl className="space-y-2 text-sm">
        {settings.map((setting) => (
          <div key={setting.key}>
            <dt className="text-muted-foreground">
              {localized(setting.label, i18n.language) ?? setting.key}
            </dt>
            <dd className="font-medium">
              {values[setting.key]}
              {setting.value && setting.value !== values[setting.key] ? (
                <span className="block font-normal text-muted-foreground text-xs">
                  {t("link.replaces", { value: setting.value })}
                </span>
              ) : null}
            </dd>
          </div>
        ))}
      </dl>
      {connection.satisfied && connection.account_label ? (
        <p className="text-muted-foreground text-sm">
          {t("link.connectedNow", { account: connection.account_label })}
        </p>
      ) : null}
      <Button className="w-full" disabled={busy} onClick={() => void go()}>
        {t("link.connect")}
      </Button>
    </Frame>
  );
};
