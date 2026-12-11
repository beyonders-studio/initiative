import { useState } from "react";
import { useTranslation } from "react-i18next";

import type { CommunityNotice } from "@/api/generated/initiativeAPI.schemas";
import { CommunityPicker, type PickedCommunity } from "@/components/communities/CommunityPicker";
import { SettingsSection } from "@/components/settings/SettingsSection";
import { useBreakGlass, useBreakGlassRequirements } from "@/hooks/useAccessGrants";
import { useCommunities } from "@/hooks/useCommunities";
import { getErrorMessage } from "@/lib/errorMessage";
import { toast } from "@/lib/mascotToast";
import { Button } from "@/ui/button";
import { Field } from "@/ui/field";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";
import { Textarea } from "@/ui/textarea";

import {
  CaseField,
  CommunityNoticeField,
  durationsUpTo,
  formCommunity,
  noticeChoice,
  useCaseChoice,
  usePreselectedCommunity,
} from "./grantForm";

// Break-glass duration presets (whole hours), offered up to the window the
// server says the caller may break glass for — a self-approved grant is
// deliberately short.
const BREAK_GLASS_DURATIONS_MINUTES = [60, 120, 240];

// Self-serve emergency access for data.bypass holders (operator/owner). Unlike a
// request, this is approved on creation — live immediately, scoped to one community,
// read-only by default, short-lived, and recorded as an audited grant.
export const BreakGlassSection = () => {
  const { t } = useTranslation(["settings", "common"]);
  const { refreshCommunities } = useCommunities();
  const preselected = usePreselectedCommunity("break_glass");
  const [pickedCommunity, setCommunity] = useState<PickedCommunity | null>(preselected);
  const caseChoice = useCaseChoice("break_glass");
  const community = formCommunity(pickedCommunity, caseChoice.chosen);
  // Null until chosen: the offered windows arrive with the requirements below.
  const [chosenDuration, setDuration] = useState<string | null>(null);
  const [reason, setReason] = useState("");
  const [notice, setNotice] = useState<CommunityNotice>("none");

  // What this request will be asked for. Breaking glass takes the account's
  // own second factor once any data.bypass holder has one. The server refuses
  // the grant until the session holds a proof made with that factor
  // (`access_grants.require_grant_factor`); the prompt makes it — a passkey,
  // an authenticator code or a recovery code — and the request goes again.
  // So the form only says so, and tells an account holding neither where to
  // get one.
  const requirements = useBreakGlassRequirements();
  const factorRequired = requirements.data?.second_factor_required ?? false;
  const knownUnenrolled =
    requirements.data !== undefined &&
    !requirements.data.totp_enrolled &&
    !requirements.data.passkey_enrolled;
  const breakGlassDurations = durationsUpTo(
    BREAK_GLASS_DURATIONS_MINUTES,
    requirements.data?.max_duration_minutes
  );
  const duration = chosenDuration ?? String(breakGlassDurations[0] ?? "");

  const breakGlass = useBreakGlass({
    onSuccess: () => {
      toast.success(t("accessGrants.breakGlass.activated"));
      setCommunity(null);
      caseChoice.setCaseTaskId(null);
      setReason("");
      setNotice("none");
      setDuration(null);
      // A break-glass grant is live immediately. The community switcher and the
      // /c/{id} route guard read from the CommunityProvider's context list (not
      // React Query), so refresh it here — otherwise the newly-reachable community
      // doesn't appear until a manual reload.
      void refreshCommunities();
    },
    onError: (err) => {
      toast.error(getErrorMessage(err, "settings:accessGrants.breakGlass.error"));
    },
  });

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!community || !reason.trim() || !duration) return;
    // No level to choose: breaking glass issues write access to the content
    // and a settings grant at superadmin. Somebody who wants less asks below.
    breakGlass.mutate({
      community_id: community.id,
      reason: reason.trim(),
      requested_duration_minutes: Number.parseInt(duration, 10),
      ...(caseChoice.caseTaskId == null ? {} : { case_task_id: caseChoice.caseTaskId }),
      ...noticeChoice(caseChoice.chosen, notice),
    });
  };

  return (
    <SettingsSection
      title={t("accessGrants.breakGlass.title")}
      description={t("accessGrants.breakGlass.description")}
      className="border-destructive/50"
    >
      <form className="grid grid-cols-pair gap-4" onSubmit={submit}>
        <Field label={t("accessGrants.communityLabel")} className="space-y-1">
          <CommunityPicker
            aria-label={t("accessGrants.communityLabel")}
            value={community}
            onChange={setCommunity}
          />
        </Field>
        <CaseField choice={caseChoice} community={community} optional />
        <CommunityNoticeField
          id="bg-notice"
          chosen={caseChoice.chosen}
          value={notice}
          onChange={setNotice}
        />
        <Field label={t("accessGrants.durationLabel")} className="space-y-1">
          <Select value={duration} onValueChange={setDuration}>
            <SelectTrigger>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {breakGlassDurations.map((minutes) => (
                <SelectItem key={minutes} value={String(minutes)}>
                  {t("accessGrants.durationHours", { count: minutes / 60 })}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Field>
        <Field label={t("accessGrants.reasonLabel")} className="col-span-full space-y-1">
          <Textarea
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            placeholder={t("accessGrants.breakGlass.reasonPlaceholder")}
            required
          />
        </Field>
        {factorRequired && (
          <p className="col-span-full text-muted-foreground text-sm">
            {knownUnenrolled
              ? t("accessGrants.breakGlass.codeNotEnrolled")
              : t("accessGrants.breakGlass.codeHelp")}
          </p>
        )}
        <div className="col-span-full flex flex-wrap gap-2">
          <Button type="submit" variant="destructive" disabled={!community || breakGlass.isPending}>
            {breakGlass.isPending ? t("common:submitting") : t("accessGrants.breakGlass.submit")}
          </Button>
        </div>
      </form>
    </SettingsSection>
  );
};
