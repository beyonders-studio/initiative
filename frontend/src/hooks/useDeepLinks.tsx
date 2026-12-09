import { App, type URLOpenListenerEvent } from "@capacitor/app";
import { Browser } from "@capacitor/browser";
import { useRouter } from "@tanstack/react-router";
import { useEffect } from "react";

import { AUTH_PROVIDER_PROOF_EVENT, type ProviderProofDetail } from "@/api/client";
import { useAuth } from "@/hooks/useAuth";
import { useConnectFlow } from "@/hooks/useConnectFlow";
import { useFinishProviderLink } from "@/hooks/useProviderSignIn";
import { useResumeAfterSignIn } from "@/hooks/useResumeAfterSignIn";
import { isConnectHandback } from "@/lib/appConnect";
import { redeemNativeSignIn, takePendingSignIn } from "@/lib/nativeSignIn";
import { takeBrowserAnswer } from "@/lib/passkeys";

import { useServer } from "./useServer";

/** A page of the app a home-screen widget opens: `initiative://open/<path>`. */
const widgetPath = (url: URL): string | null =>
  url.protocol === "initiative:" && url.host === "open" ? `${url.pathname}${url.search}` : null;

/** Whether `url` is the address the app's sign-in comes back to. */
const isSignInCallback = (url: URL) =>
  url.protocol === "initiative:" && url.host === "oidc" && url.pathname === "/callback";

/**
 * Take the links the system browser hands back to the app: a passkey prompt's
 * answer, a sign-in the app began there (as a sign-in, as a proof at the
 * prompt, or connecting a provider), and a plug-in connection it began
 * (`useConnectFlow`); and the pages a home-screen widget opens.
 *
 * Handles the link whether it wakes the running app or starts it: the phone
 * often closes the app while the browser is in front. Only a callback for a
 * sign-in this app began, against the server it is on, is answered.
 */
export function useDeepLinks() {
  const router = useRouter();
  const { isNativePlatform, getServerOrigin } = useServer();
  const { completeOidcLogin, applySignIn } = useAuth();
  const resumeAfterSignIn = useResumeAfterSignIn();
  const { finish: finishConnect } = useConnectFlow();
  const finishProviderLink = useFinishProviderLink();

  useEffect(() => {
    if (!isNativePlatform) return;

    const handle = async (raw: string) => {
      let url: URL;
      try {
        url = new URL(raw);
      } catch {
        return;
      }
      const opened = widgetPath(url);
      if (opened !== null) {
        await router.navigate({ href: opened || "/" });
        return;
      }
      // A passkey sign-in the answer started the app for is finished here; a
      // refused one leaves the sign-in page up, to press again.
      const signedIn = await takeBrowserAnswer(url).catch(() => null);
      if (signedIn) {
        await applySignIn(signedIn.token);
        await resumeAfterSignIn(signedIn.next);
        return;
      }
      if (isConnectHandback(url)) {
        await Browser.close().catch(() => undefined);
        await finishConnect(url);
        return;
      }
      if (!isSignInCallback(url)) return;
      const pending = takePendingSignIn(getServerOrigin());
      if (!pending) return;
      await Browser.close().catch(() => undefined);

      const error = url.searchParams.get("error");
      const code = url.searchParams.get("code");
      const linkCode = url.searchParams.get("link_code");
      if (linkCode) {
        await finishProviderLink(linkCode, pending);
        return;
      }
      if (pending.proof) {
        // Answers the prompt on the page the person is still on.
        const session = code ? await redeemNativeSignIn(code, pending).catch(() => null) : null;
        if (session) await completeOidcLogin(session, { proof: true });
        window.dispatchEvent(
          new CustomEvent<ProviderProofDetail>(AUTH_PROVIDER_PROOF_EVENT, {
            detail: { proved: session !== null },
          })
        );
        return;
      }
      try {
        if (code) {
          const session = await redeemNativeSignIn(code, pending);
          if (!session) throw new Error("NOT_AUTHENTICATED");
          await completeOidcLogin(session);
        } else {
          throw new Error(error ?? "NOT_AUTHENTICATED");
        }
        await resumeAfterSignIn(pending.next);
      } catch (err) {
        await router.navigate({
          to: "/oidc/callback",
          search: { error: error ?? (err instanceof Error ? err.message : "NOT_AUTHENTICATED") },
          replace: true,
        });
      }
    };

    void App.getLaunchUrl().then((launch) => {
      if (launch?.url) void handle(launch.url);
    });
    const listener = App.addListener("appUrlOpen", (event: URLOpenListenerEvent) => {
      void handle(event.url);
    });
    return () => {
      void listener.then((l) => l.remove());
    };
  }, [
    isNativePlatform,
    getServerOrigin,
    completeOidcLogin,
    applySignIn,
    router,
    resumeAfterSignIn,
    finishConnect,
    finishProviderLink,
  ]);
}
