import { useTranslation } from "react-i18next";

import { useReadCredits } from "@/api/generated/credits/credits";
import { SettingsSection } from "@/components/settings/SettingsSection";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { numberFormat } from "@/ui/lib/intl";
import { Progress } from "@/ui/progress";

/** The spender that is the platform's own AI. */
const PLATFORM_SPENDER = "platform";

/** The community's credits: this month's allowance and what has drawn on it,
 *  the extra credits left, and what each spender used this month. Credits are
 *  counted to a tenth, so a figure shows one decimal place when it isn't whole.
 *
 *  On the seat's Usage tab, read on the settings rung like the figures above
 *  it. Where no billing sets the plans there is no pool, and nothing shows. */
export const CommunityCreditsPanel = () => {
  const { t, i18n } = useTranslation(["communities", "common"]);
  const communityId = useActiveCommunityId();
  const { data, isError } = useReadCredits(communityId);
  const format = numberFormat(i18n.resolvedLanguage ?? i18n.language, {
    maximumFractionDigits: 1,
  });

  if (isError) {
    return (
      <SettingsSection title={t("creditsPanel.title")}>
        <p className="text-muted-foreground text-sm">{t("creditsPanel.unavailable")}</p>
      </SettingsSection>
    );
  }
  if (!data?.metered) {
    return null;
  }

  const { allowance, used, extras_left: extrasLeft, spenders } = data;
  const pct =
    allowance == null
      ? null
      : allowance === 0
        ? 100
        : Math.min(100, Math.round((used / allowance) * 100));

  return (
    <SettingsSection title={t("creditsPanel.title")} contentClassName="space-y-6">
      <div className="space-y-2">
        <div className="flex justify-between gap-4 text-sm">
          <span className="font-medium">{t("creditsPanel.thisMonth")}</span>
          <span className="text-right text-muted-foreground">
            {allowance == null
              ? t("usagePanel.usedOfUnlimited", { used: format.format(used) })
              : t("usagePanel.usedOfMax", {
                  used: format.format(used),
                  max: format.format(allowance),
                })}
          </span>
        </div>
        {pct != null && <Progress value={pct} />}
      </div>

      <div className="flex justify-between gap-4 text-sm">
        <span className="font-medium">{t("creditsPanel.extras")}</span>
        <span className="text-right text-muted-foreground">
          {t("creditsPanel.extrasLeft", { left: format.format(extrasLeft) })}
        </span>
      </div>

      {spenders.length > 0 && (
        <div className="space-y-2">
          <p className="font-medium text-sm">{t("creditsPanel.bySpender")}</p>
          <ul className="space-y-1">
            {spenders.map((row) => (
              <li key={row.spender} className="flex justify-between gap-4 text-sm">
                <span>
                  {row.spender === PLATFORM_SPENDER
                    ? t("creditsPanel.platform")
                    : (row.name ?? t("creditsPanel.unlistedPlugin"))}
                </span>
                <span className="text-right text-muted-foreground">
                  {t("creditsPanel.credits", {
                    count: row.credits,
                    formatted: format.format(row.credits),
                  })}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </SettingsSection>
  );
};
