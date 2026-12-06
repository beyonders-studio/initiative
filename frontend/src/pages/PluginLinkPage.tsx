import { useNavigate, useParams, useSearch } from "@tanstack/react-router";
import { useTranslation } from "react-i18next";

import { ChooseCommunity } from "@/components/plugins/ChooseCommunity";
import type { PluginLinkSearch } from "@/lib/pluginLink";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/ui/card";

/**
 * A vendor's link to connect a plug-in, as Shopify's opens from a store's
 * admin, outside any community: the person chooses one they run, or starts
 * one, and goes on there (`ConnectLinkPage`) with the link's settings.
 */
export const PluginLinkPage = () => {
  const { t } = useTranslation("plugins");
  const { publicId, connectionId } = useParams({ strict: false }) as {
    publicId: string;
    connectionId: string;
  };
  const search = useSearch({ strict: false }) as PluginLinkSearch;
  const navigate = useNavigate();
  return (
    <div className="flex min-h-app flex-col items-center justify-center px-4 py-12">
      <Card className="w-full max-w-md">
        <CardHeader className="items-center text-center">
          <CardTitle>{t("link.title")}</CardTitle>
          <CardDescription>{t("link.choose")}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <ChooseCommunity
            label={(community) => t("link.connectIn", { community })}
            startLabel={t("link.startCommunity")}
            askAnAdmin={t("link.askAnAdmin")}
            onChoose={(communityId) =>
              navigate({
                to: "/c/$communityId/plugins/connect/$publicId/$connectionId",
                params: { communityId: String(communityId), publicId, connectionId },
                search,
              })
            }
          />
        </CardContent>
      </Card>
    </div>
  );
};
