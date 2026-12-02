import { SettingsSection } from "@/components/settings/SettingsSection";
import { TrashTable } from "@/components/trash/TrashTable";
import { useHeldSurfaces } from "@/hooks/useCustomRoles";

import { RetentionSetting } from "./RetentionSetting";

export const TrashPage = () => {
  // Everything in the community's trash: managed by whoever holds the trash,
  // and read by a content grant, which restores, purges and sets nothing here.
  // Members manage their own deletions on the personal trash page (/profile/trash).
  const manages = useHeldSurfaces().holds("trash");
  return (
    <SettingsSection>
      {manages && <RetentionSetting />}
      <TrashTable variant="community" actions={manages ? "all" : "none"} />
    </SettingsSection>
  );
};
