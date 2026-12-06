/**
 * The front page's request for a paid plan, while sales are paused: who is
 * asking and what they need, mailed to the deployment's operations address,
 * which answers by replying. Temporary, like the server's
 * `BILLING_SALES_PAUSED`.
 */

import { type FormEvent, useState } from "react";
import { useTranslation } from "react-i18next";

import { useRequestPaidPlan } from "@/api/generated/plan-requests/plan-requests";
import { CaptchaWidget } from "@/components/auth/CaptchaWidget";
import { useAppConfig } from "@/hooks/useAppConfig";
import { getErrorMessage } from "@/lib/errorMessage";
import { Button } from "@/ui/button";
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/ui/dialog";
import { Field } from "@/ui/field";
import { Input } from "@/ui/input";
import { Textarea } from "@/ui/textarea";

export const PlanRequestDialog = () => {
  const { t } = useTranslation("landing");
  return (
    <Dialog>
      <DialogTrigger asChild>
        <Button className="mt-3 bg-amber-400 text-amber-950 hover:bg-amber-300">
          {t("planRequest.open")}
        </Button>
      </DialogTrigger>
      <DialogContent>
        <PlanRequestForm />
      </DialogContent>
    </Dialog>
  );
};

// Drawn only while the dialog is open, so each opening starts afresh.
const PlanRequestForm = () => {
  const { t } = useTranslation(["landing", "common"]);
  const { captcha } = useAppConfig();
  const [email, setEmail] = useState("");
  const [message, setMessage] = useState("");
  const [captchaToken, setCaptchaToken] = useState("");
  // A captcha token is spent by being checked, so every attempt gets a fresh
  // widget: bumping this remounts it.
  const [captchaKey, setCaptchaKey] = useState(0);
  const request = useRequestPaidPlan();

  if (request.isSuccess) {
    return (
      <>
        <DialogHeader>
          <DialogTitle>{t("planRequest.sentTitle")}</DialogTitle>
          <DialogDescription>{t("planRequest.sent", { email: email.trim() })}</DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <DialogClose asChild>
            <Button>{t("common:close")}</Button>
          </DialogClose>
        </DialogFooter>
      </>
    );
  }

  const submit = (event: FormEvent) => {
    event.preventDefault();
    request.mutate(
      {
        data: {
          email: email.trim(),
          message: message.trim(),
          captcha_token: captcha ? captchaToken : undefined,
        },
      },
      {
        onError: () => {
          setCaptchaToken("");
          setCaptchaKey((key) => key + 1);
        },
      }
    );
  };

  return (
    <form onSubmit={submit} className="contents">
      <DialogHeader>
        <DialogTitle>{t("planRequest.title")}</DialogTitle>
        <DialogDescription>{t("planRequest.description")}</DialogDescription>
      </DialogHeader>
      <DialogBody className="space-y-4">
        <Field label={t("planRequest.email")}>
          <Input
            type="email"
            required
            autoComplete="email"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
          />
        </Field>
        <Field label={t("planRequest.message")}>
          <Textarea
            required
            rows={5}
            maxLength={2000}
            placeholder={t("planRequest.messagePlaceholder")}
            value={message}
            onChange={(event) => setMessage(event.target.value)}
          />
        </Field>
        {captcha ? (
          <CaptchaWidget key={captchaKey} config={captcha} onToken={setCaptchaToken} />
        ) : null}
        {request.isError ? (
          <p role="alert" className="text-destructive text-sm">
            {getErrorMessage(request.error, "landing:planRequest.error")}
          </p>
        ) : null}
      </DialogBody>
      <DialogFooter
        submitLabel={t("planRequest.send")}
        pending={request.isPending}
        pendingLabel={t("planRequest.sending")}
        disabled={!email.trim() || !message.trim() || (captcha != null && !captchaToken)}
      />
    </form>
  );
};
