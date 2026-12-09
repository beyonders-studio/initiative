/**
 * The operator dashboard's Billing tab: the way into the billing service's
 * own pages, for a holder of a `billing.*` capability. One handoff carries
 * the capabilities, and billing opens the pages they allow:
 *
 * - **Insights** (`billing.insights`): how the business is doing, across
 *   every community. Read-only.
 * - **Contracts** (`billing.contracts`): the enterprise payers invoiced by
 *   hand, and a dedicated deployment's registration key file.
 * - **Directory** (`billing.directory`, owners only): every account that pays.
 * - **Control** (`billing.control`, owners only): where the deployment's plans
 *   are defined.
 *
 * Unlike the per-community billing buttons on the Communities tab, it opens
 * no community and takes no access grant.
 */

import { ExternalLink, Receipt } from "lucide-react";
import { useTranslation } from "react-i18next";

import { SettingsSection } from "@/components/settings/SettingsSection";
import { useAuth } from "@/hooks/useAuth";
import { useOpenBilling } from "@/hooks/useOpenBilling";
import { Capability, hasCapability } from "@/lib/permissions";
import { Button } from "@/ui/button";

const PAGES = [
  ["insights", Capability.billingInsights],
  ["contracts", Capability.billingContracts],
  ["directory", Capability.billingDirectory],
  ["control", Capability.billingControl],
] as const;

export const BillingPage = () => {
  const { t } = useTranslation("settings");
  const { user } = useAuth();
  const { open, opening } = useOpenBilling();

  const held = PAGES.filter(([, capability]) => hasCapability(user, capability));
  if (held.length === 0) {
    return <p className="text-muted-foreground text-sm">{t("billingPages.platformOnly")}</p>;
  }

  return (
    <SettingsSection
      title={
        <span className="flex items-center gap-2">
          <Receipt className="h-5 w-5" aria-hidden />
          {t("billingPages.title")}
        </span>
      }
      description={t("billingPages.description")}
    >
      <ul className="list-disc space-y-1 pl-5 text-muted-foreground text-sm">
        {held.map(([page]) => (
          <li key={page}>{t(`billingPages.${page}`)}</li>
        ))}
      </ul>
      {/* Whether this server can sign the way into the billing service. */}
      {user?.can_open_billing ? (
        <Button onClick={() => void open()} disabled={opening}>
          <ExternalLink className="h-4 w-4" aria-hidden />
          {opening ? t("billingPages.opening") : t("billingPages.open")}
        </Button>
      ) : (
        <p className="text-muted-foreground text-sm">{t("billingPages.notConfigured")}</p>
      )}
    </SettingsSection>
  );
};
