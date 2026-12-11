/**
 * Opens one community in the billing portal.
 *
 * The visit is authorised by a billing grant, which reaches the billing
 * account and nothing in the community. A live one is reused; otherwise the
 * server issues one, and first asks for a proof made with the account's own
 * second factor, the way breaking glass does
 * (`access_grants.require_grant_factor`). The prompt makes it — a passkey, an
 * authenticator code or a recovery code — and the request goes again.
 */

import { Capacitor } from "@capacitor/core";
import { type ComponentProps, type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";

import { createPlatformCommunityBillingServiceHandoff } from "@/api/generated/settings/settings";
import { useAppConfig } from "@/hooks/useAppConfig";
import { getErrorMessage } from "@/lib/errorMessage";
import { toast } from "@/lib/mascotToast";
import { openExternal, reserveTab } from "@/lib/openExternal";
import { Button } from "@/ui/button";

type BillingConsole = "support" | "operator";

/** The billing portal is opened from the website and the other apps, never from the iPhone app. */
export const opensBillingHere = () => Capacitor.getPlatform() !== "ios";

export const BillingConsoleButton = ({
  community,
  console,
  children,
  ...buttonProps
}: {
  community: { id: number; name: string };
  console: BillingConsole;
  children: ReactNode;
} & Omit<ComponentProps<typeof Button>, "onClick" | "children">) => {
  const { i18n } = useTranslation("settings");
  const { billing } = useAppConfig();
  const [opening, setOpening] = useState(false);

  const open = async () => {
    if (!billing) return;
    setOpening(true);
    // Opened inside the click, before the request, so it is not a popup.
    const tab = reserveTab();
    try {
      const { handoff_token } = await createPlatformCommunityBillingServiceHandoff(community.id, {
        console,
      });
      const lang = i18n.resolvedLanguage ?? i18n.language;
      // The token rides in the fragment, which never leaves the browser. The
      // console reads the community off the exchanged session, so the URL does not
      // name one — only the language carries over.
      const url = `${billing.url}/${console}?lang=${encodeURIComponent(
        lang
      )}#${console}_handoff=${encodeURIComponent(handoff_token)}`;
      openExternal(url, tab);
    } catch (err) {
      tab?.close();
      toast.error(getErrorMessage(err, "settings:communities.billing.openError"));
    } finally {
      setOpening(false);
    }
  };

  if (!opensBillingHere()) {
    return <span className="text-sm">{children}</span>;
  }

  return (
    <Button {...buttonProps} onClick={() => void open()} disabled={opening}>
      {children}
    </Button>
  );
};
