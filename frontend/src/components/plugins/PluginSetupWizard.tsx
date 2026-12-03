/**
 * A community connection's setup, in the plug-in's own words and Initiative's
 * own dialog.
 *
 * Once the connection is made, the plug-in's `setup` hook may have something
 * to ask: steps, each a title, some text and questions. Each question is a
 * choice among the options it offers, starting on the one it suggests. Back
 * and Next walk the steps, and the last step's button says what the plug-in
 * calls finishing. The answers go back to the plug-in, which acts on them or
 * says why it will not: its words then show here, and the wizard stays open.
 *
 * The setup is what the plug-in asked when the wizard opened, held while it
 * is open, so a read in the meantime does not move the steps under the reader.
 */

import { TriangleAlert } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import type { CommunityPluginSetupRead } from "@/api/generated/initiativeAPI.schemas";
import { useSubmitPluginSetup } from "@/hooks/useCommunityPluginDetail";
import { getErrorMessage, pluginMessageIn } from "@/lib/errorMessage";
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
import { localized } from "@/ui/lib/localized";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";

export interface PluginSetupWizardProps {
  pluginId: number;
  connectionId: string;
  /** What the plug-in asks; null while the wizard is closed. */
  setup: CommunityPluginSetupRead | null;
  onClose: () => void;
}

export function PluginSetupWizard({
  pluginId,
  connectionId,
  setup,
  onClose,
}: PluginSetupWizardProps) {
  return (
    <Dialog open={setup !== null} onOpenChange={(open) => !open && onClose()}>
      {setup && (
        <SetupSteps
          pluginId={pluginId}
          connectionId={connectionId}
          setup={setup}
          onDone={onClose}
        />
      )}
    </Dialog>
  );
}

/** Each question's suggestion, where it makes one. */
const suggested = (setup: CommunityPluginSetupRead): Record<string, string> =>
  Object.fromEntries(
    setup.steps.flatMap((step) =>
      step.questions.flatMap((question) => (question.value ? [[question.key, question.value]] : []))
    )
  );

function SetupSteps({
  pluginId,
  connectionId,
  setup,
  onDone,
}: {
  pluginId: number;
  connectionId: string;
  setup: CommunityPluginSetupRead;
  onDone: () => void;
}) {
  const { t, i18n } = useTranslation(["plugins", "common"]);
  const [at, setAt] = useState(0);
  const [answers, setAnswers] = useState(() => suggested(setup));
  const submit = useSubmitPluginSetup(pluginId, connectionId);

  const step = setup.steps[at];
  if (!step) return null;
  const last = at === setup.steps.length - 1;
  // A step goes on once each of its questions has an answer.
  const answered = step.questions.every((question) => answers[question.key] !== undefined);
  const text = localized(step.text ?? undefined, i18n.language);

  const back = () => {
    submit.reset();
    setAt(at - 1);
  };

  return (
    <DialogContent className="sm:max-w-lg">
      <DialogHeader>
        <DialogTitle>{localized(step.title, i18n.language)}</DialogTitle>
        <DialogDescription>
          {t("plugins:setup.step", { current: at + 1, total: setup.steps.length })}
        </DialogDescription>
      </DialogHeader>

      {text && <p className="whitespace-pre-line text-sm">{text}</p>}

      {step.questions.length > 0 && (
        <div className="space-y-4">
          {step.questions.map((question) => (
            <Field
              key={question.key}
              label={localized(question.label, i18n.language) ?? question.key}
              className="space-y-1.5"
            >
              <Select
                value={answers[question.key] ?? ""}
                onValueChange={(value) => setAnswers({ ...answers, [question.key]: value })}
              >
                <SelectTrigger>
                  <SelectValue placeholder={t("plugins:connections.choose")} />
                </SelectTrigger>
                <SelectContent>
                  {question.options.map((option) => (
                    <SelectItem key={option.value} value={option.value}>
                      {localized(option.label, i18n.language) ?? option.value}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
          ))}
        </div>
      )}

      {submit.isError && (
        // The plug-in's own word on why it would not, or what the send said.
        <p role="alert" className="flex items-start gap-2 text-destructive text-sm">
          <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
          {localized(pluginMessageIn(submit.error), i18n.language) ??
            getErrorMessage(submit.error, "plugins:setup.failed")}
        </p>
      )}

      <DialogFooter>
        {at > 0 && (
          <Button variant="outline" onClick={back}>
            {t("plugins:setup.back")}
          </Button>
        )}
        {last ? (
          <Button
            disabled={!answered}
            pending={submit.isPending}
            onClick={() => submit.mutate(answers, { onSuccess: onDone })}
          >
            {localized(setup.submit ?? undefined, i18n.language) ?? t("plugins:setup.finish")}
          </Button>
        ) : (
          <Button disabled={!answered} onClick={() => setAt(at + 1)}>
            {t("plugins:setup.next")}
          </Button>
        )}
      </DialogFooter>
    </DialogContent>
  );
}
