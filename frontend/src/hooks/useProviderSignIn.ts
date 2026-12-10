import { Browser } from "@capacitor/browser";
import { Device } from "@capacitor/device";
import { useNavigate } from "@tanstack/react-router";
import { useCallback } from "react";
import { useTranslation } from "react-i18next";

import { finishProviderLink, getReadSignInProvidersQueryKey } from "@/api/generated/users/users";
import { useServer } from "@/hooks/useServer";
import { getErrorMessage, messageForCode } from "@/lib/errorMessage";
import { toast } from "@/lib/mascotToast";
import { beginNativeSignIn, type PendingSignIn } from "@/lib/nativeSignIn";
import { queryClient } from "@/lib/queryClient";
import { providerSignInHref } from "@/lib/returnPath";

/** What to call a phone in the sign-in record when it will not say. */
const FALLBACK_DEVICE_NAME = "Mobile Device";

/** The name the phone gives itself, for the sign-in record. */
export const resolveDeviceName = async (): Promise<string> => {
  try {
    const info = await Device.getInfo();
    return info.name || info.model || FALLBACK_DEVICE_NAME;
  } catch {
    return FALLBACK_DEVICE_NAME;
  }
};

export interface ProviderSignInOptions {
  /** Where to land afterwards. */
  next?: string | null;
  /** The invite the person came from, so the sign-in can make its account. */
  invite?: string | null;
  /** A ticket from Connect: the sign-in links the provider to this account. */
  link?: string;
}

/**
 * Send the person to a provider's sign-in.
 *
 * In the app the phone's browser runs it and hands back a code for the app to
 * redeem (`useDeepLinks`). In a browser the page goes there, and the server
 * reads `next` back on its callback. A Connect ends in a code on either.
 */
export const useProviderSignIn = () => {
  const { isNativePlatform, getServerOrigin } = useServer();

  return useCallback(
    async (loginUrl: string, { next, invite, link }: ProviderSignInOptions = {}) => {
      const origin = getServerOrigin();
      if (isNativePlatform && origin) {
        const params = new URLSearchParams({
          mobile: "true",
          device_name: await resolveDeviceName(),
          code_challenge: await beginNativeSignIn(origin, next, { link: Boolean(link) }),
          ...(invite ? { invite } : {}),
          ...(link ? { link } : {}),
        });
        await Browser.open({ url: `${origin}${loginUrl}?${params}` });
        return;
      }
      if (link && origin) {
        const params = new URLSearchParams({
          link,
          code_challenge: await beginNativeSignIn(origin, null, { link: true }),
        });
        window.location.href = `${loginUrl}?${params}`;
        return;
      }
      window.location.href = providerSignInHref(loginUrl, next, { invite });
    },
    [isNativePlatform, getServerOrigin]
  );
};

/**
 * Finish a Connect the provider handed back as `code`, then show My Settings
 * → Security, saying how it went. Only a Connect this client began, with its
 * verifier, is redeemed.
 */
export const useFinishProviderLink = () => {
  const { t } = useTranslation("settings");
  const navigate = useNavigate();

  return useCallback(
    async (code: string, pending: PendingSignIn | null) => {
      if (pending?.link) {
        try {
          const providers = await finishProviderLink({ code, code_verifier: pending.verifier });
          queryClient.setQueryData(getReadSignInProvidersQueryKey(), providers);
          toast.success(t("signInProviders.connected"));
        } catch (err) {
          toast.error(getErrorMessage(err, "settings:signInProviders.connectFailed"));
        }
      } else {
        toast.error(
          messageForCode("INVALID_OR_EXPIRED_TOKEN", "settings:signInProviders.connectFailed")
        );
      }
      await navigate({ to: "/profile/security", replace: true });
    },
    [t, navigate]
  );
};
