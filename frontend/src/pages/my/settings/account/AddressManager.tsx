import { Mail, Send, Star, Trash2 } from "lucide-react";
import { type FormEvent, useState } from "react";
import { Trans, useTranslation } from "react-i18next";

import type { UserEmailRead } from "@/api/generated/initiativeAPI.schemas";
import {
  isOnlyProvenAddress,
  useAddAddress,
  useMakeAddressPrimary,
  useMyAddresses,
  useRemoveAddress,
  visibleAddresses,
} from "@/hooks/useAddresses";
import { useAppConfig } from "@/hooks/useAppConfig";
import { isHeld, useAnnounceHeld } from "@/hooks/useHeldChange";
import { getErrorMessage } from "@/lib/errorMessage";
import { toast } from "@/lib/mascotToast";
import { Badge } from "@/ui/badge";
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
import { Skeleton } from "@/ui/skeleton";
import { StatusMessage } from "@/ui/status-message";

/**
 * The addresses an account holds.
 *
 * An account has several, any proven one signs in, and account mail reaches
 * all of them — so this is a list rather than a field. The primary is the one
 * shown back to a community.
 *
 * Changing the list changes how the account is signed into, so the server
 * asks for a recent proof of who is changing it; the app asks for one when the
 * session's is too old. Removing is confirmed here first.
 */
export const AddressManager = () => {
  const { t } = useTranslation(["settings", "errors", "common"]);
  const [pending, setPending] = useState("");
  const [removing, setRemoving] = useState<UserEmailRead | null>(null);

  const { data, isLoading, isError, refetch } = useMyAddresses();
  const announceHeld = useAnnounceHeld();
  const { mailEnabled } = useAppConfig();
  const addresses = visibleAddresses(data);

  const addAddress = useAddAddress({
    onSuccess: () => {
      setPending("");
      // One message whatever happened at the other end. Somebody may already
      // hold this address, in which case the letter went to them and nothing
      // was recorded here; the reader is told what to do next either way.
      toast.success(t("settings:addresses.checkYourMail"));
    },
    onError: (error) => toast.error(getErrorMessage(error, "settings:addresses.addFailed")),
  });

  // Adding an address the account already holds sends its letter again: one
  // taken while this server sent no mail, the primary included, is proved so.
  const resendLetter = useAddAddress({
    onSuccess: () => toast.success(t("settings:addresses.checkYourMail")),
    onError: (error) => toast.error(getErrorMessage(error, "settings:addresses.addFailed")),
  });

  const removeAddress = useRemoveAddress({
    onSuccess: (result) => {
      setRemoving(null);
      if (result.held) announceHeld(result.held);
      else toast.success(t("settings:addresses.removed"));
    },
    onError: (error) => toast.error(getErrorMessage(error, "settings:addresses.removeFailed")),
  });

  const makePrimary = useMakeAddressPrimary({
    onSuccess: (result) => {
      if (isHeld(result)) announceHeld(result);
      else toast.success(t("settings:addresses.primaryChanged"));
    },
    onError: (error) => toast.error(getErrorMessage(error, "settings:addresses.primaryFailed")),
  });

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const email = pending.trim();
    if (email) addAddress.mutate(email);
  };

  const confirmRemove = (event: FormEvent) => {
    event.preventDefault();
    if (removing) removeAddress.mutate(removing.id);
  };

  return (
    <div className="space-y-4">
      {isLoading ? (
        <div className="space-y-2">
          <Skeleton className="h-14 w-full" />
          <Skeleton className="h-14 w-full" />
        </div>
      ) : isError ? (
        // Said, not drawn as an empty list. A request that did not arrive and
        // an account holding nothing render the same way otherwise, and the
        // second is alarming on the page that says how you get in.
        <StatusMessage onRetry={refetch} />
      ) : (
        <ul className="space-y-2">
          {addresses.map((address) => {
            const lastProven = isOnlyProvenAddress(address, addresses);
            return (
              <li
                key={address.id}
                className="flex flex-wrap items-center gap-2 rounded-md border p-3"
              >
                <Mail className="size-4 shrink-0 text-muted-foreground" aria-hidden />
                <span className="min-w-0 flex-1 truncate text-sm">{address.email}</span>
                {address.is_primary && <Badge>{t("settings:addresses.primary")}</Badge>}
                {!address.verified && (
                  <Badge variant="secondary">{t("settings:addresses.unverified")}</Badge>
                )}
                {!address.verified && mailEnabled && (
                  <Button
                    variant="ghost"
                    size="sm"
                    aria-label={t("settings:addresses.sendLinkLabel", { email: address.email })}
                    onClick={() => resendLetter.mutate(address.email)}
                    disabled={resendLetter.isPending}
                  >
                    <Send className="size-4" aria-hidden />
                    {t("settings:addresses.sendLink")}
                  </Button>
                )}
                {/* Only a proven address can take account mail, so promoting an
                    unproven one is not offered. */}
                {!address.is_primary && address.verified && (
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => makePrimary.mutate(address.id)}
                    disabled={makePrimary.isPending}
                  >
                    <Star className="size-4" aria-hidden />
                    {t("settings:addresses.makePrimary")}
                  </Button>
                )}
                {/* The primary goes by being replaced, and the last proven
                    address does not go at all. */}
                <Button
                  variant="ghost"
                  size="sm"
                  aria-label={t("settings:addresses.removeLabel", {
                    email: address.email,
                  })}
                  onClick={() => setRemoving(address)}
                  disabled={address.is_primary || lastProven}
                  title={
                    address.is_primary
                      ? t("settings:addresses.primaryCannotBeRemoved")
                      : lastProven
                        ? t("settings:addresses.lastCannotBeRemoved")
                        : undefined
                  }
                >
                  <Trash2 className="size-4" aria-hidden />
                </Button>
              </li>
            );
          })}
        </ul>
      )}

      <form onSubmit={submit}>
        <Field label={t("settings:addresses.addLabel")} hint={t("settings:addresses.addHelp")}>
          <div className="flex flex-wrap gap-2">
            <Input
              type="email"
              className="min-w-48 flex-1"
              value={pending}
              onChange={(event) => setPending(event.target.value)}
              placeholder={t("settings:addresses.addPlaceholder")}
              autoComplete="email"
            />
            <Button type="submit" disabled={!pending.trim() || addAddress.isPending}>
              {t("settings:addresses.addAction")}
            </Button>
          </div>
        </Field>
      </form>

      <Dialog open={removing !== null} onOpenChange={(open) => !open && setRemoving(null)}>
        <DialogContent>
          <form className="space-y-4" onSubmit={confirmRemove}>
            <DialogHeader>
              <DialogTitle>{t("settings:addresses.removeDialogTitle")}</DialogTitle>
              <DialogDescription>
                <Trans
                  i18nKey="addresses.removeDialogDescription"
                  ns="settings"
                  values={{ email: removing?.email ?? "" }}
                  components={{ strong: <strong /> }}
                />
              </DialogDescription>
            </DialogHeader>
            <DialogFooter
              submitLabel={t("settings:addresses.removeConfirm")}
              pending={removeAddress.isPending}
            />
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
};
