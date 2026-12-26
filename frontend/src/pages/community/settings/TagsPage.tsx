import { useTranslation } from "react-i18next";

import { SettingsSection } from "@/components/settings/SettingsSection";
import { TagSettingsTree } from "@/components/tags/TagSettingsTree";
import { useCommunities } from "@/hooks/useCommunities";
import { useCommunityInitiatives } from "@/hooks/useInitiatives";
import { useTags } from "@/hooks/useTags";
import { ListSkeleton, SkeletonRegion } from "@/ui/page-skeletons";

/** Community settings › Tags: every tag of the community and of each
 *  initiative, to edit, move, merge and trash, which its admin may. */
export const TagsPage = () => {
  const { t } = useTranslation("tags");
  const admin = Boolean(useCommunities().activeCommunity?.can.administer_content);
  const { data: tags = [], isLoading } = useTags();
  const { data: initiatives = [] } = useCommunityInitiatives({ enabled: admin });
  return (
    <SettingsSection description={t("settings.description")}>
      {isLoading ? (
        <SkeletonRegion>
          <ListSkeleton rows={4} avatar={false} />
        </SkeletonRegion>
      ) : (
        <TagSettingsTree tags={tags} initiatives={initiatives} empty={t("settings.none")} />
      )}
    </SettingsSection>
  );
};
