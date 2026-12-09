import { Browser } from "@capacitor/browser";
import { Link, useLocation, useNavigate, useRouter } from "@tanstack/react-router";
import { isAxiosError } from "axios";
import { KeyRound, LockKeyhole, Mail, Smartphone } from "lucide-react";
import { type FormEvent, Suspense, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  AUTH_FACTOR_REQUIRED_EVENT,
  AUTH_PROVIDER_PROOF_EVENT,
  type FactorChallengeDetail,
  PROVIDER_PROOF_CHANNEL,
  type ProviderProofDetail,
  setAuthToken,
  settleProof,
} from "@/api/client";
import { sendStepUpCode, useListPasskeys, useReadSecondFactor } from "@/api/generated/auth/auth";
import type { LoginProviderEntry } from "@/api/generated/initiativeAPI.schemas";
import { ProviderMark } from "@/components/auth/StepUpDialog";
import { useAppConfig } from "@/hooks/useAppConfig";
import { useAuth } from "@/hooks/useAuth";
import { useAuthChallenge } from "@/hooks/useAuthChallenge";
import { useLoginProviders } from "@/hooks/useCommunityAuthPolicy";
import { isAnsweredVisitRead } from "@/hooks/useNotifications";
import { useServer } from "@/hooks/useServer";
import { getErrorMessage } from "@/lib/errorMessage";
import { beginNativeSignIn } from "@/lib/nativeSignIn";
import { describePasskeyPromptError } from "@/lib/passkeys";
import { queryClient } from "@/lib/queryClient";
import {
  currentSpaPath,
  PROVIDER_PROOF_RETURN,
  providerSignInHref,
  returnPath,
} from "@/lib/returnPath";
import { compactCode } from "@/lib/secondFactorAnswer";
import { Button } from "@/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/ui/dialog";
import { Field } from "@/ui/field";
import { Input } from "@/ui/input";

/** A way of proving it is the person that is typed in rather than pressed. */
type TypedProof = "password" | "code";

/**
 * Global handler for a refusal that the account itself can answer.
 *
 * When any request is refused for want of one (dispatched by the API client as
 * a window event), this asks for it and adds it to the session already open.
 * The requests that were refused are refetched once it succeeds, so the page
 * the person was on fills in behind the dialog rather than needing a reload.
 *
 * A community can ask for a factor of the account's own: a code from its
 * authenticator app, or a passkey. Both work in the app too: the code is typed
 * against the live session, and the passkey's prompt runs wherever
 * `lib/passkeys` can run it.
 *
 * An action can ask for a proof that it is the person, made here: the prompt.
 * It offers every way the account and the device can make one — a passkey,
 * the password, the authenticator, a code to the account's address and each
 * provider it signs in with — or, where only a factor answers, the first
 * three. The action then carries on: the API client sends it again.
 *
 * The deployment can ask this account to hold a second factor, and it holds
 * none. The same answer — a code, or a passkey — with two differences. It
 * says who is asking, and it offers to sign out rather than to carry on,
 * because a refusal from the deployment is every request rather than one
 * page's.
 */
export const SecondFactorStepUpDialog = () => {
  // The array form, so the line a put-down prompt deserves — named by
  // `describePasskeyPromptError` as a fully qualified key — is one `t` accepts.
  const { t } = useTranslation(["auth", "common"]);
  const {
    user,
    logout,
    stepUpWithFactor,
    stepUpWithPasskey,
    stepUpWithEmailCode,
    stepUpWithPassword,
  } = useAuth();
  const { emailOtpLoginEnabled } = useAppConfig();
  const { isNativePlatform, getServerOrigin } = useServer();
  const router = useRouter();
  const navigate = useNavigate();
  // Everything is accepted except the deployment's own ask while the person
  // is on the page that answers it: the shell around that page makes requests
  // of its own, and each would put this dialog back over the thing it is
  // asking them to do. Their next request elsewhere raises it again.
  const onSecurityPage = useLocation({
    select: (location) => location.pathname.startsWith("/profile/security"),
  });
  const { challenge, clear, open } = useAuthChallenge<FactorChallengeDetail>(
    AUTH_FACTOR_REQUIRED_EVENT,
    (detail) => !(detail?.platform === true && onSecurityPage)
  );
  const wantsPasskey = challenge?.kind === "passkey";
  const wantsProof = challenge?.kind === "proof";
  /** Only the account's own factor answers this proof. */
  const factorOnly = wantsProof && challenge?.factorOnly === true;
  /** The deployment asking, rather than one community. */
  const fromPlatform = challenge?.platform === true;
  // The handle the send route handed back; set once a code is on its way.
  const [emailChallenge, setEmailChallenge] = useState<string | null>(null);
  // The way of proving it the person chose, where it is typed in.
  const [typed, setTyped] = useState<TypedProof | null>(null);
  // The provider whose sign-in the app opened in the browser, until it is back.
  const [awaitingProvider, setAwaitingProvider] = useState<string | null>(null);

  const [code, setCode] = useState("");
  const [password, setPassword] = useState("");
  const [useRecoveryCode, setUseRecoveryCode] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Only asked once there is something to answer. Both routes are
  // platform-scoped, so neither is itself refused by the community that
  // raised the challenge.
  const statusQuery = useReadSecondFactor({
    query: { enabled: open && !wantsPasskey },
  });
  // Asked on every side. Where a passkey is asked for, it decides what to
  // offer; where a code is, a user-verified passkey records the factor too, so
  // an account with a key and no authenticator app has one already.
  const passkeyQuery = useListPasskeys({
    query: { enabled: open },
  });
  const providersQuery = useLoginProviders({ enabled: open && wantsProof && !factorOnly });
  // Three states, not two. While the answer is in flight, offer the way in:
  // the refusal that opened this dialog is the common case and an account that
  // can answer is what it assumes. Only a definite "nothing to present with"
  // swaps it for the way to get one — and when the account cannot be read at
  // all, the way in stays but the way to get one is offered beside it, so
  // neither audience is stranded.
  const hasNoFactor = statusQuery.data?.enrolled === false;
  const statusUnknown = statusQuery.isError;
  const hasNoPasskey = passkeyQuery.isSuccess && (passkeyQuery.data.passkeys ?? []).length === 0;
  /** A key to present, where the ask is for a code and the account has none. */
  const canPresentPasskey = passkeyQuery.isSuccess && (passkeyQuery.data.passkeys ?? []).length > 0;
  const passkeysUnknown = passkeyQuery.isError;
  /** The providers this account signs in with, that can serve a sign-in now. */
  const linkedProviders = (providersQuery.data?.providers ?? []).filter(
    (provider) => provider.id !== null && (user?.sign_in_provider_ids ?? []).includes(provider.id)
  );
  const offersPassword = !factorOnly && user?.password_confirms === true;
  const offersEmailCode = !factorOnly && emailOtpLoginEnabled;

  const dismiss = () => {
    clear();
    // Whatever was waiting on this prompt gets the refusal it had.
    settleProof(false);
    setTyped(null);
    setAwaitingProvider(null);
    setCode("");
    setPassword("");
    setUseRecoveryCode(false);
    setEmailChallenge(null);
    setError(null);
  };

  /** What every answer does once the session carries it: what was waiting on
   *  a proof goes again, every query refused while the session did not carry
   *  it asks again, and the dialog is done. The page's own read of what was
   *  unread is kept, since asking it again would find nothing and clear it. */
  const settle = async () => {
    settleProof(true);
    await queryClient.invalidateQueries({ predicate: (query) => !isAnsweredVisitRead(query) });
    dismiss();
  };

  // The app's provider sign-in comes back through a link the browser hands
  // the app (`useDeepLinks`), which has already upgraded the session.
  useEffect(() => {
    const onProviderProof = (event: Event) => {
      if ((event as CustomEvent<ProviderProofDetail>).detail?.proved) {
        void settle();
      } else {
        setAwaitingProvider(null);
        setError(t("factorStepUp.providerError"));
      }
    };
    window.addEventListener(AUTH_PROVIDER_PROOF_EVENT, onProviderProof);
    return () => window.removeEventListener(AUTH_PROVIDER_PROOF_EVENT, onProviderProof);
  });

  // The browser's runs in a window of its own, whose callback page reports on
  // a channel. The proof is on the session that window's sign-in left in the
  // cookie jar, so a token this page holds in memory gives way to it.
  useEffect(() => {
    if (!awaitingProvider || isNativePlatform || typeof BroadcastChannel === "undefined") return;
    const channel = new BroadcastChannel(PROVIDER_PROOF_CHANNEL);
    channel.onmessage = (event: MessageEvent<ProviderProofDetail>) => {
      const proved = event.data?.proved === true;
      if (proved) setAuthToken(null);
      window.dispatchEvent(
        new CustomEvent<ProviderProofDetail>(AUTH_PROVIDER_PROOF_EVENT, { detail: { proved } })
      );
    };
    return () => channel.close();
  }, [awaitingProvider, isNativePlatform]);

  /** Run one answer: on success the dialog is settled, on failure it says why. */
  const answer = async (attempt: () => Promise<void>, fallback: string) => {
    setSubmitting(true);
    setError(null);
    try {
      await attempt();
      await settle();
    } catch (err) {
      setError(getErrorMessage(err, fallback));
    } finally {
      setSubmitting(false);
    }
  };

  const submitCode = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const entered = code.trim();
    void answer(
      () =>
        stepUpWithFactor(
          useRecoveryCode ? { recoveryCode: entered } : { code: compactCode(entered) }
        ),
      "auth:factorStepUp.error"
    );
  };

  const submitPassword = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    void answer(() => stepUpWithPassword(password), "auth:factorStepUp.passwordError");
  };

  const presentPasskey = async () => {
    setSubmitting(true);
    setError(null);
    try {
      await stepUpWithPasskey();
      await settle();
    } catch (err) {
      if (isAxiosError(err)) {
        setError(getErrorMessage(err, "auth:factorStepUp.passkeyError"));
      } else {
        // A prompt that produced nothing is the browser's news, not the
        // server's — and one this page put down itself has no line at all.
        const key = describePasskeyPromptError(err);
        setError(key ? t(key) : null);
      }
    } finally {
      setSubmitting(false);
    }
  };

  const sendEmailCode = async () => {
    setSubmitting(true);
    setError(null);
    try {
      const sent = await sendStepUpCode();
      setCode("");
      setEmailChallenge(sent.challenge);
    } catch (err) {
      setError(getErrorMessage(err, "auth:factorStepUp.emailCodeError"));
    } finally {
      setSubmitting(false);
    }
  };

  const submitEmailCode = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!emailChallenge) return;
    const handle = emailChallenge;
    void answer(
      () => stepUpWithEmailCode({ challenge: handle, code: code.trim() }),
      "auth:factorStepUp.emailCodeError"
    );
  };

  /** A sign-in at the provider, made afresh. In the app it runs in the
   *  system browser and comes back as a link; on the web it runs in a window
   *  of its own and comes back on a channel. Where the browser will not open
   *  one, the page goes there and comes back, the proof waiting on the session
   *  for the next press. */
  const proveWithProvider = async (provider: LoginProviderEntry) => {
    const origin = getServerOrigin();
    if (isNativePlatform && origin) {
      setError(null);
      setAwaitingProvider(provider.display_name);
      const params = new URLSearchParams({
        mobile: "true",
        reauth: "true",
        code_challenge: await beginNativeSignIn(origin, null, { proof: true }),
      });
      await Browser.open({ url: `${origin}${provider.login_url}?${params}` });
      return;
    }
    // Opened blank and let go of before it leaves: it answers on the channel,
    // so neither window needs a hold on the other.
    const popup = window.open("", "_blank", "popup,width=520,height=720");
    if (popup) {
      popup.opener = null;
      popup.location.href = providerSignInHref(provider.login_url, PROVIDER_PROOF_RETURN, {
        reauth: true,
      });
      setError(null);
      setAwaitingProvider(provider.display_name);
      return;
    }
    window.location.href = providerSignInHref(provider.login_url, currentSpaPath(), {
      reauth: true,
    });
  };

  /** The deployment's own ask, for an account that cannot answer it here. */
  const signOut = async () => {
    const next = returnPath(router.state.location.href);
    setSubmitting(true);
    try {
      await logout();
      dismiss();
      await navigate({ to: "/login", search: next && next !== "/" ? { next } : {} });
    } finally {
      setSubmitting(false);
    }
  };

  const errorLine = error && <p className="text-destructive text-sm">{error}</p>;

  /** Back to every way of proving it, from one that is typed in. */
  const otherWays = wantsProof && (
    <button
      type="button"
      className="text-primary text-sm underline-offset-4 hover:underline"
      onClick={() => {
        setTyped(null);
        setEmailChallenge(null);
        setCode("");
        setPassword("");
        setError(null);
      }}
    >
      {t("factorStepUp.otherWays")}
    </button>
  );

  const codeForm = (
    <form className="space-y-4" onSubmit={submitCode}>
      <Field
        label={useRecoveryCode ? t("secondFactor.recoveryLabel") : t("secondFactor.codeLabel")}
        id="step-up-code"
      >
        <Input
          name="step-up-code"
          // A recovery code carries letters and dashes; a live code is six
          // digits, and the numeric keypad is what a phone should offer for it.
          inputMode={useRecoveryCode ? "text" : "numeric"}
          autoComplete="one-time-code"
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          autoFocus
          placeholder={
            useRecoveryCode
              ? t("secondFactor.recoveryPlaceholder")
              : t("secondFactor.codePlaceholder")
          }
          value={code}
          onChange={(event) => setCode(event.target.value)}
          required
        />
      </Field>
      {errorLine}
      <div className="flex flex-wrap gap-x-4 gap-y-2">
        <button
          type="button"
          className="text-primary text-sm underline-offset-4 hover:underline"
          onClick={() => {
            setUseRecoveryCode((previous) => !previous);
            setCode("");
            setError(null);
          }}
        >
          {useRecoveryCode ? t("secondFactor.useAuthenticator") : t("secondFactor.useRecoveryCode")}
        </button>
        {otherWays}
      </div>
      <DialogFooter>
        {fromPlatform ? (
          <Button type="button" variant="outline" onClick={signOut} disabled={submitting}>
            {t("factorStepUp.signOut")}
          </Button>
        ) : (
          <Button type="button" variant="outline" onClick={dismiss}>
            {t("factorStepUp.dismiss")}
          </Button>
        )}
        <Button type="submit" disabled={submitting || !code.trim()}>
          {submitting ? t("login.submitting") : t("factorStepUp.submit")}
        </Button>
      </DialogFooter>
      {statusUnknown && !wantsProof && (
        <p className="text-muted-foreground text-sm">
          {t("factorStepUp.noFactorHint")}{" "}
          <Link
            to="/profile/security"
            onClick={dismiss}
            className="text-primary underline-offset-4 hover:underline"
          >
            {t("factorStepUp.setUp")}
          </Link>
        </p>
      )}
    </form>
  );

  const content = () => {
    if (emailChallenge) {
      return (
        <>
          <DialogHeader>
            <DialogTitle>{t("factorStepUp.proofTitle")}</DialogTitle>
            <DialogDescription>{t("factorStepUp.emailCodeSent")}</DialogDescription>
          </DialogHeader>
          <form className="space-y-4" onSubmit={submitEmailCode}>
            <Field label={t("factorStepUp.emailCodeLabel")}>
              <Input
                name="step-up-email-code"
                inputMode="numeric"
                autoComplete="one-time-code"
                autoFocus
                value={code}
                onChange={(event) => setCode(event.target.value)}
                required
              />
            </Field>
            {errorLine}
            <div className="flex flex-wrap gap-x-4 gap-y-2">
              {/* A code lasts minutes and a few tries; a spent one is
                  replaced here rather than by starting over. */}
              <button
                type="button"
                className="text-primary text-sm underline-offset-4 hover:underline"
                onClick={sendEmailCode}
                disabled={submitting}
              >
                {t("factorStepUp.emailCodeResend")}
              </button>
              {otherWays}
            </div>
            <DialogFooter
              cancel={t("factorStepUp.dismiss")}
              submitLabel={t("factorStepUp.submit")}
              pendingLabel={t("login.submitting")}
              pending={submitting}
              disabled={!code.trim()}
            />
          </form>
        </>
      );
    }

    if (wantsProof) {
      const title = <DialogTitle>{t("factorStepUp.proofTitle")}</DialogTitle>;
      if (typed === "password") {
        return (
          <>
            <DialogHeader>
              {title}
              <DialogDescription>{t("factorStepUp.passwordDescription")}</DialogDescription>
            </DialogHeader>
            <form className="space-y-4" onSubmit={submitPassword}>
              <Field label={t("factorStepUp.passwordLabel")}>
                <Input
                  name="step-up-password"
                  type="password"
                  autoComplete="current-password"
                  autoFocus
                  value={password}
                  onChange={(event) => setPassword(event.target.value)}
                  required
                />
              </Field>
              {errorLine}
              {otherWays}
              <DialogFooter
                cancel={t("factorStepUp.dismiss")}
                submitLabel={t("factorStepUp.submit")}
                pendingLabel={t("login.submitting")}
                pending={submitting}
                disabled={!password}
              />
            </form>
          </>
        );
      }
      if (typed === "code") {
        return (
          <>
            <DialogHeader>
              {title}
              <DialogDescription>
                {useRecoveryCode
                  ? t("factorStepUp.recoveryDescription")
                  : t("factorStepUp.codeDescription")}
              </DialogDescription>
            </DialogHeader>
            {codeForm}
          </>
        );
      }
      return (
        <>
          <DialogHeader>
            {title}
            <DialogDescription>
              {awaitingProvider
                ? t("factorStepUp.providerWaiting", { providerName: awaitingProvider })
                : t(
                    factorOnly
                      ? "factorStepUp.proofFactorDescription"
                      : "factorStepUp.proofDescription"
                  )}
            </DialogDescription>
          </DialogHeader>
          <div className="flex flex-col gap-2">
            {canPresentPasskey && (
              <Button variant="outline" onClick={presentPasskey} disabled={submitting}>
                <KeyRound className="h-4 w-4" aria-hidden="true" />
                {t("factorStepUp.proofPasskey")}
              </Button>
            )}
            {offersPassword && (
              <Button variant="outline" onClick={() => setTyped("password")} disabled={submitting}>
                <LockKeyhole className="h-4 w-4" aria-hidden="true" />
                {t("factorStepUp.proofPassword")}
              </Button>
            )}
            {statusQuery.data?.enrolled && (
              <Button variant="outline" onClick={() => setTyped("code")} disabled={submitting}>
                <Smartphone className="h-4 w-4" aria-hidden="true" />
                {t("factorStepUp.proofCode")}
              </Button>
            )}
            {offersEmailCode && (
              <Button variant="outline" onClick={sendEmailCode} disabled={submitting}>
                <Mail className="h-4 w-4" aria-hidden="true" />
                {t("factorStepUp.emailCode")}
              </Button>
            )}
            {linkedProviders.map((provider) => (
              <Button
                key={provider.slug}
                variant="outline"
                onClick={() => void proveWithProvider(provider)}
                disabled={submitting}
              >
                <Suspense fallback={null}>
                  <ProviderMark icon={provider.icon} className="h-4 w-4" />
                </Suspense>
                {t("factorStepUp.proofProvider", { providerName: provider.display_name })}
              </Button>
            ))}
          </div>
          {errorLine}
          <DialogFooter>
            <Button variant="outline" onClick={dismiss}>
              {t("factorStepUp.dismiss")}
            </Button>
          </DialogFooter>
        </>
      );
    }

    if (wantsPasskey) {
      return (
        <>
          <DialogHeader>
            <DialogTitle>{t("factorStepUp.passkeyTitle")}</DialogTitle>
            <DialogDescription>
              {t(hasNoPasskey ? "factorStepUp.passkeyNone" : "factorStepUp.passkeyDescription")}
            </DialogDescription>
          </DialogHeader>
          {errorLine}
          <DialogFooter>
            <Button variant="outline" onClick={dismiss}>
              {t("factorStepUp.dismiss")}
            </Button>
            {hasNoPasskey ? (
              <Button asChild>
                <Link to="/profile/security" onClick={dismiss}>
                  {t("factorStepUp.passkeyAdd")}
                </Link>
              </Button>
            ) : (
              <Button type="button" onClick={presentPasskey} disabled={submitting}>
                <KeyRound className="h-4 w-4" aria-hidden="true" />
                {submitting ? t("factorStepUp.passkeyWorking") : t("factorStepUp.passkeyPresent")}
              </Button>
            )}
          </DialogFooter>
          {passkeysUnknown && (
            <p className="text-muted-foreground text-sm">
              <Link
                to="/profile/security"
                onClick={dismiss}
                className="text-primary underline-offset-4 hover:underline"
              >
                {t("factorStepUp.passkeyAdd")}
              </Link>
            </p>
          )}
        </>
      );
    }

    return (
      <>
        <DialogHeader>
          <DialogTitle>
            {t(fromPlatform ? "factorStepUp.platformTitle" : "factorStepUp.title")}
          </DialogTitle>
          <DialogDescription>
            {hasNoFactor
              ? t(fromPlatform ? "factorStepUp.platformNotEnrolled" : "factorStepUp.notEnrolled")
              : useRecoveryCode
                ? t("factorStepUp.recoveryDescription")
                : t(fromPlatform ? "factorStepUp.platformDescription" : "factorStepUp.description")}
          </DialogDescription>
        </DialogHeader>
        {hasNoFactor ? (
          <DialogFooter>
            {fromPlatform ? (
              <Button variant="outline" onClick={signOut} disabled={submitting}>
                {t("factorStepUp.signOut")}
              </Button>
            ) : (
              <Button variant="outline" onClick={dismiss}>
                {t("factorStepUp.dismiss")}
              </Button>
            )}
            {canPresentPasskey && (
              <Button
                type="button"
                variant="outline"
                onClick={presentPasskey}
                disabled={submitting}
              >
                <KeyRound className="h-4 w-4" aria-hidden="true" />
                {t("factorStepUp.passkeyPresent")}
              </Button>
            )}
            <Button asChild>
              <Link to="/profile/security" onClick={dismiss}>
                {t("factorStepUp.setUp")}
              </Link>
            </Button>
          </DialogFooter>
        ) : (
          codeForm
        )}
      </>
    );
  };

  return (
    <Dialog open={open} onOpenChange={(next) => !next && dismiss()}>
      <DialogContent>{content()}</DialogContent>
    </Dialog>
  );
};
