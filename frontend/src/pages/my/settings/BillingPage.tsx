import { ExternalLink } from "lucide-react";
import { useTranslation } from "react-i18next";

import { SettingsSection } from "@/components/settings/SettingsSection";
import { useOpenBilling } from "@/hooks/useOpenBilling";
import { Button } from "@/ui/button";

/** My Settings › Billing: the way into the billing service for a person it
 *  has said may open it. The tab shows only then (`opens_billing`). */
export const BillingPage = () => {
  const { t } = useTranslation("settings");
  const { open, opening } = useOpenBilling();

  return (
    <SettingsSection title={t("myBilling.title")} description={t("myBilling.description")}>
      <Button onClick={() => void open()} disabled={opening}>
        <ExternalLink className="h-4 w-4" aria-hidden />
        {opening ? t("billingPages.opening") : t("billingPages.open")}
      </Button>
    </SettingsSection>
  );
};
