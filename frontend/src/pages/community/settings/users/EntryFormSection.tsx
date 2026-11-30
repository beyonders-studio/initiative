import { useTranslation } from "react-i18next";

import { SettingsSection } from "@/components/settings/SettingsSection";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useCommunityForms, useEntryForm, useSetEntryForm } from "@/hooks/useForms";
import { useServerForm } from "@/hooks/useServerForm";
import { toast } from "@/lib/mascotToast";
import { Button } from "@/ui/button";
import { Field } from "@/ui/field";
import { Input } from "@/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";

/** A select's value for no entry form. */
const NO_FORM = "none";

/** The hours a newcomer has, as the server takes them. */
const MIN_HOURS = 1;
const MAX_HOURS = 720;

/**
 * The community's entry form: one of its forms, which newcomers answer on
 * joining, and the hours each has to answer it. Set beside the members by
 * whoever holds them.
 */
export const EntryFormSection = () => {
  const { t } = useTranslation(["forms", "common"]);
  const entry = useEntryForm().data;
  const forms = useCommunityForms().data?.items ?? [];
  const form = useServerForm(
    entry,
    (loaded) => ({
      formId: loaded?.form_id == null ? NO_FORM : String(loaded.form_id),
      hours: String(loaded?.window_hours ?? 24),
    }),
    useActiveCommunityId()
  );
  const save = useSetEntryForm({
    onSuccess: () => toast.success(t("entry.saved")),
  });
  const { formId, hours } = form.values;
  const windowHours = Number(hours);
  const valid =
    Number.isInteger(windowHours) && windowHours >= MIN_HOURS && windowHours <= MAX_HOURS;
  // One set by someone who can open a form this reader can't.
  const unknown = formId !== NO_FORM && !forms.some((each) => String(each.id) === formId);

  const submit = () => {
    const sent = form.values;
    save.mutate(
      { form_id: sent.formId === NO_FORM ? null : Number(sent.formId), window_hours: windowHours },
      { onSuccess: () => form.settle(sent) }
    );
  };

  return (
    <SettingsSection title={t("entry.title")} description={t("entry.description")}>
      <div className="grid grid-cols-pair gap-4">
        <Field label={t("entry.form")}>
          <Select value={formId} onValueChange={(next) => form.set({ formId: next })}>
            <SelectTrigger>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={NO_FORM}>{t("entry.none")}</SelectItem>
              {unknown ? <SelectItem value={formId}>{t("entry.unreadable")}</SelectItem> : null}
              {forms.map((each) => (
                <SelectItem key={each.id} value={String(each.id)}>
                  {each.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Field>
        <Field label={t("entry.hours")} hint={t("entry.hoursHint")}>
          <Input
            type="number"
            inputMode="numeric"
            min={MIN_HOURS}
            max={MAX_HOURS}
            value={hours}
            onChange={(event) => form.set({ hours: event.target.value })}
            aria-invalid={!valid || undefined}
          />
        </Field>
      </div>
      <div className="flex justify-end">
        <Button
          type="button"
          onClick={submit}
          disabled={!form.edited || !valid}
          pending={save.isPending}
        >
          {t("common:save")}
        </Button>
      </div>
    </SettingsSection>
  );
};
