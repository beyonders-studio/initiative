/**
 * The community's mail name, which every address in it sits under:
 * `tasks@<mail name>.<domain>`.
 *
 * A name another community has had is refused, and one this community moves
 * off stays its own and takes no more mail. Absent where this server receives
 * no email; where the community's plan does not include it, it says so.
 */

import { useState } from "react";
import { useTranslation } from "react-i18next";

import {
  getReadCommunityEmailQueryKey,
  setCommunityMailName,
  useReadCommunityEmail,
} from "@/api/generated/communities/communities";
import type { CommunityRead } from "@/api/generated/initiativeAPI.schemas";
import { SettingsSection } from "@/components/settings/SettingsSection";
import { useApiMutation } from "@/hooks/useApiMutation";
import { toast } from "@/lib/mascotToast";
import { queryClient } from "@/lib/queryClient";
import { Button } from "@/ui/button";
import { Field } from "@/ui/field";
import { Input } from "@/ui/input";

export const CommunityEmailPanel = ({ community }: { community: CommunityRead }) => {
  const { t } = useTranslation("communities");
  const email = useReadCommunityEmail(community.id).data;
  const current = email?.mail_name ?? "";
  const [name, setName] = useState(current);
  const [shown, setShown] = useState(current);
  if (shown !== current) {
    setShown(current);
    setName(current);
  }

  const save = useApiMutation(
    {
      mutationFn: async (mailName: string) =>
        queryClient.setQueryData(
          getReadCommunityEmailQueryKey(community.id),
          await setCommunityMailName(community.id, { mail_name: mailName })
        ),
      errorKey: "communities:settings.email.failed",
    },
    { onSuccess: () => toast.success(t("settings.email.saved")) }
  );

  if (!email?.domain) return null;

  const wanted = name.trim().toLowerCase();
  return (
    <SettingsSection
      title={t("settings.email.title")}
      description={t("settings.email.description")}
      contentClassName="space-y-3"
    >
      {email.enabled ? (
        <Field
          label={t("settings.email.mailName")}
          hint={t("settings.email.example", {
            address: `tasks@${wanted || t("settings.email.mailNamePlaceholder")}.${email.domain}`,
          })}
        >
          <div className="flex flex-wrap items-center gap-2">
            <Input
              className="w-56"
              value={name}
              placeholder={t("settings.email.mailNamePlaceholder")}
              maxLength={63}
              disabled={save.isPending}
              onChange={(event) => setName(event.target.value)}
            />
            <span className="text-muted-foreground text-sm">.{email.domain}</span>
            {wanted && wanted !== current ? (
              <Button type="button" disabled={save.isPending} onClick={() => save.mutate(wanted)}>
                {t("settings.email.save")}
              </Button>
            ) : null}
          </div>
        </Field>
      ) : (
        <p className="text-muted-foreground text-sm">{t("settings.email.notIncluded")}</p>
      )}
    </SettingsSection>
  );
};
