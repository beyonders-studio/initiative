/**
 * The address a project, a calendar or a plug-in takes email at.
 *
 * Mail a member sends there becomes the project's tasks or the calendar's
 * events, or goes to the plug-in. The address sits under the community's mail
 * name, so it waits for that name first. Absent where this server receives no
 * email or the community's plan does not include it.
 */

import { useState } from "react";
import { useTranslation } from "react-i18next";

import {
  getListEmailAddressesQueryKey,
  setEmailAddress,
  useListEmailAddresses,
  useReadCommunityEmail,
} from "@/api/generated/communities/communities";
import { setCommunityPluginEmailAddress } from "@/api/generated/plugins/plugins";
import { itemsOf } from "@/api/items";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useApiMutation } from "@/hooks/useApiMutation";
import { toast } from "@/lib/mascotToast";
import { queryClient } from "@/lib/queryClient";
import { Button } from "@/ui/button";
import { CopyButton } from "@/ui/copy-button";
import { Field } from "@/ui/field";
import { Input } from "@/ui/input";

export interface EmailAddressFieldProps {
  /** What the address belongs to: the address's column naming it, and its id. */
  target: { kind: "project_id" | "calendar_id" | "install_id"; id: number };
  canEdit: boolean;
}

export const EmailAddressField = ({ target, canEdit }: EmailAddressFieldProps) => {
  const { t } = useTranslation("common");
  const communityId = useActiveCommunityId();
  const email = useReadCommunityEmail(communityId).data;
  const receives = Boolean(email?.domain && email.enabled);
  const addresses = useListEmailAddresses(communityId, {
    query: { enabled: receives, select: itemsOf },
  });
  const current = addresses.data?.find((row) => row[target.kind] === target.id)?.name ?? "";

  const [name, setName] = useState(current);
  const [shown, setShown] = useState(current);
  if (shown !== current) {
    setShown(current);
    setName(current);
  }

  const save = useApiMutation(
    {
      mutationFn: (next: string | null) =>
        target.kind === "install_id"
          ? setCommunityPluginEmailAddress(communityId, target.id, { name: next })
          : setEmailAddress(communityId, { name: next, [target.kind]: target.id }),
      invalidate: () =>
        queryClient.invalidateQueries({ queryKey: getListEmailAddressesQueryKey(communityId) }),
      errorKey: "common:emailAddress.failed",
    },
    {
      onSuccess: (_, next) =>
        toast.success(t(next ? "emailAddress.saved" : "emailAddress.removed")),
    }
  );

  if (!email?.domain || !receives || !addresses.data) return null;

  if (!email.mail_name) {
    return canEdit ? (
      <div className="space-y-2">
        <p className="font-medium text-sm">{t("emailAddress.label")}</p>
        <p className="text-muted-foreground text-sm">{t("emailAddress.needsMailName")}</p>
      </div>
    ) : null;
  }

  const suffix = `@${email.mail_name}.${email.domain}`;
  const copy = current ? (
    <CopyButton
      value={`${current}${suffix}`}
      label={t("emailAddress.copy")}
      copiedMessage={t("emailAddress.copied")}
    />
  ) : null;

  if (!canEdit) {
    return current ? (
      <div className="space-y-2">
        <p className="font-medium text-sm">{t("emailAddress.label")}</p>
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-sm">{`${current}${suffix}`}</span>
          {copy}
        </div>
      </div>
    ) : null;
  }

  const wanted = name.trim().toLowerCase();
  return (
    <Field label={t("emailAddress.label")} hint={t(`emailAddress.hint.${target.kind}`)}>
      <div className="flex flex-wrap items-center gap-2">
        <Input
          className="w-48"
          value={name}
          placeholder={t("emailAddress.placeholder")}
          maxLength={63}
          disabled={save.isPending}
          onChange={(event) => setName(event.target.value)}
        />
        <span className="text-muted-foreground text-sm">{suffix}</span>
        {wanted && wanted !== current ? (
          <Button type="button" disabled={save.isPending} onClick={() => save.mutate(wanted)}>
            {t("emailAddress.save")}
          </Button>
        ) : null}
        {copy}
        {current ? (
          <Button
            type="button"
            variant="outline"
            disabled={save.isPending}
            onClick={() => save.mutate(null)}
          >
            {t("emailAddress.remove")}
          </Button>
        ) : null}
      </div>
    </Field>
  );
};
