import { useTranslation } from "react-i18next";

import { updateCommunity } from "@/api/generated/communities/communities";
import { type CommunityRead, CommunityUnits } from "@/api/generated/initiativeAPI.schemas";
import { SettingsRow, SettingsSection } from "@/components/settings/SettingsSection";
import { useApiMutation } from "@/hooks/useApiMutation";
import { useCommunities } from "@/hooks/useCommunities";
import { toast } from "@/lib/mascotToast";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";

/** What everybody measures in here, or `auto` for each member's own preference. */
export const CommunityUnitsPanel = ({ community }: { community: CommunityRead }) => {
  const { updateCommunityInState } = useCommunities();
  const { t } = useTranslation("communities");
  const save = useApiMutation(
    {
      mutationFn: (units: CommunityUnits) => updateCommunity(community.id, { units }),
      errorKey: "communities:settings.unableToUpdate",
    },
    {
      onSuccess: (updated) => {
        updateCommunityInState(updated);
        toast.success(t("settings.updatedSuccessfully"));
      },
    }
  );

  return (
    <SettingsSection>
      <SettingsRow label={t("units.label")} description={t("units.description")}>
        <Select
          value={community.units}
          onValueChange={(next) => save.mutate(next as CommunityUnits)}
          disabled={save.isPending}
        >
          <SelectTrigger className="sm:w-64">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {Object.values(CommunityUnits).map((units) => (
              <SelectItem key={units} value={units}>
                {t(`units.options.${units}`)}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </SettingsRow>
    </SettingsSection>
  );
};
