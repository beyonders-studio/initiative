import { useState } from "react";
import { useTranslation } from "react-i18next";

import { createBillingHandoff } from "@/api/generated/users/users";
import { useAppConfig } from "@/hooks/useAppConfig";
import { getErrorMessage } from "@/lib/errorMessage";
import { toast } from "@/lib/mascotToast";
import { openExternal, reserveTab } from "@/lib/openExternal";

/**
 * Opens the billing service's own pages in a new tab, with a handoff that
 * names the person and the billing capabilities they hold here. Billing
 * decides which pages open from those and its own records of the person.
 * Backs the operator dashboard's Billing tab and My Settings › Billing.
 */
export const useOpenBilling = () => {
  const { i18n } = useTranslation();
  const { billing } = useAppConfig();
  const [opening, setOpening] = useState(false);

  const open = async () => {
    if (!billing) return;
    setOpening(true);
    // Opened inside the click, before the request, so it is not a popup.
    const tab = reserveTab();
    try {
      const { handoff_token } = await createBillingHandoff();
      const lang = i18n.resolvedLanguage ?? i18n.language;
      // The token rides in the fragment, which never leaves the browser.
      const url = `${billing.url.replace(/\/+$/, "")}/control?lang=${encodeURIComponent(
        lang
      )}#billing_handoff=${encodeURIComponent(handoff_token)}`;
      openExternal(url, tab);
    } catch (err) {
      tab?.close();
      toast.error(getErrorMessage(err, "settings:billingPages.openError"));
    } finally {
      setOpening(false);
    }
  };

  return { open, opening };
};
