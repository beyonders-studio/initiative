import { useId } from "react";
import { useTranslation } from "react-i18next";

import { FormAnswersPer } from "@/api/generated/initiativeAPI.schemas";
import { SettingsRow, SettingsSection } from "@/components/settings/SettingsSection";
import { useForm, useUpdateForm } from "@/hooks/useForms";
import { useToolSettings } from "@/pages/community/tools/settings/ToolSettingsContext";
import { Label } from "@/ui/label";
import { RadioGroup, RadioGroupItem } from "@/ui/radio-group";
import { Switch } from "@/ui/switch";

/**
 * How a form takes its answers, in its settings' Details section: for each
 * item or once per person, one response each or more, and whether people
 * change theirs after submitting. Each is saved as it is set.
 */
export const FormAnswersCard = () => {
  const { t } = useTranslation("forms");
  const id = useId();
  const { entity } = useToolSettings();
  const form = useForm(entity.id).data;
  const update = useUpdateForm(entity.id);
  if (!form) return null;
  const disabled = !entity.can.edit;

  return (
    <SettingsSection title={t("settings.title")}>
      <fieldset className="space-y-3 border-b pb-4" disabled={disabled}>
        <legend className="font-medium text-sm">{t("settings.answers.label")}</legend>
        <RadioGroup
          value={form.answers_per}
          onValueChange={(value) => update.mutate({ answers_per: value as FormAnswersPer })}
          className="gap-3"
        >
          {Object.values(FormAnswersPer).map((choice) => (
            <div key={choice} className="flex items-start gap-3">
              <RadioGroupItem id={`${id}-${choice}`} value={choice} className="mt-1" />
              <div className="space-y-0.5">
                <Label htmlFor={`${id}-${choice}`}>{t(`settings.answers.${choice}.label`)}</Label>
                <p className="text-muted-foreground text-xs">
                  {t(`settings.answers.${choice}.help`)}
                </p>
              </div>
            </div>
          ))}
        </RadioGroup>
      </fieldset>
      <SettingsRow
        label={t("settings.onePerPerson.label")}
        description={t("settings.onePerPerson.help")}
      >
        <Switch
          checked={form.one_per_person}
          onCheckedChange={(on) => update.mutate({ one_per_person: on })}
          disabled={disabled}
        />
      </SettingsRow>
      <SettingsRow
        label={t("settings.editAfterSubmit.label")}
        description={t("settings.editAfterSubmit.help")}
      >
        <Switch
          checked={form.edit_after_submit}
          onCheckedChange={(on) => update.mutate({ edit_after_submit: on })}
          disabled={disabled}
        />
      </SettingsRow>
    </SettingsSection>
  );
};
