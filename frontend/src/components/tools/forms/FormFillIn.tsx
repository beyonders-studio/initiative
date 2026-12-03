/**
 * A form, to fill in: the questions of its current version, each drawn with
 * the input its kind of answer has, and the sections an answer shows. Once
 * the reader has answered, their answers under the version they answered,
 * and Edit where they may change them.
 *
 * Drawn wherever a form is asked for: its own page, an embed in a page, and
 * the dialog (`FormFillInDialog`) a join, an entry form or an RSVP opens.
 */

import { Link } from "@tanstack/react-router";
import { Pencil, RotateCcw } from "lucide-react";
import { useId, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  type FormRead,
  type FormResponseRead,
  type FormSectionRead,
  type FormSubject,
  type FormVersionRead,
  Tool,
} from "@/api/generated/initiativeAPI.schemas";
import { useFileFieldFiles } from "@/components/tools/files/useFileFieldFiles";
import {
  useCreateFormResponse,
  useForm,
  useFormVersion,
  useMyFormResponse,
  useUpdateFormResponse,
} from "@/hooks/useForms";
import { useSearchMembers } from "@/hooks/useUsers";
import { useCommunityPath } from "@/lib/communityUrl";
import { getErrorMessage } from "@/lib/errorMessage";
import {
  type Answers,
  answerChanges,
  answersOf,
  everyAnswer,
  missingRequired,
  questionDefinition,
  shownSections,
} from "@/lib/forms";
import { toast } from "@/lib/mascotToast";
import { formResponseRoute } from "@/lib/tools";
import { Button } from "@/ui/button";
import { Label } from "@/ui/label";
import { dateTimeFormat } from "@/ui/lib/intl";
import { PropertyInput } from "@/ui/properties/PropertyInput";
import { Skeleton } from "@/ui/skeleton";

import { FormAnswers } from "./FormAnswers";

export interface FormFillInProps {
  formId: number;
  /** What the response is about, for a form answered for each item: the item
   *  it is filled in from, or the initiative it joins. */
  subject?: FormSubject;
  /** Told once the reader's response is submitted. */
  onSubmitted?: (response: FormResponseRead) => void;
}

export const FormFillIn = ({ formId, subject, onSubmitted }: FormFillInProps) => {
  const { t } = useTranslation("forms");
  const formQuery = useForm(formId);
  const form = formQuery.data;
  const { mine, response: latest, isLoading } = useMyFormResponse(form, subject);
  // The questions asked now, and the ones the reader's response answered: an
  // earlier version's, where that still counts.
  const currentQuery = useFormVersion(formId, form?.current_version_id);
  const answeredQuery = useFormVersion(formId, latest?.form_version_id);
  const [mode, setMode] = useState<"view" | "edit" | "again">("view");

  if (formQuery.isError) {
    return (
      <p className="text-muted-foreground text-sm">
        {getErrorMessage(formQuery.error, "forms:notFoundDescription")}
      </p>
    );
  }
  if (!form || currentQuery.isLoading || answeredQuery.isLoading || isLoading) {
    return <Skeleton className="h-40 w-full" />;
  }
  const current = currentQuery.data;
  if (form.current_version_id === null || !current) {
    return <p className="text-muted-foreground text-sm">{t("fill.unpublished")}</p>;
  }

  // An archived form takes no answers.
  const archived = form.archived_at !== null;
  const answeredOn = answeredQuery.data;
  const earlier = mine.filter((response) => response.id !== latest?.id);
  const done = (saved: FormResponseRead, submitted: boolean) => {
    setMode("view");
    if (submitted) onSubmitted?.(saved);
  };

  return (
    <div className="space-y-6">
      {!archived && (latest === null || mode === "again") ? (
        <FormResponseEditor
          key={mode}
          form={form}
          version={current}
          response={null}
          subject={subject}
          onCancel={mode === "again" ? () => setMode("view") : undefined}
          onSaved={done}
        />
      ) : latest && answeredOn ? (
        // A draft is finished, and a submitted response edited, while neither
        // it nor the form is archived.
        latest.archived_at === null && !archived && (!latest.submitted_at || mode === "edit") ? (
          <FormResponseEditor
            key={latest.id}
            form={form}
            version={answeredOn}
            response={latest}
            subject={subject}
            onCancel={latest.submitted_at ? () => setMode("view") : undefined}
            onSaved={done}
          />
        ) : (
          <Answered
            form={form}
            version={answeredOn}
            response={latest}
            onEdit={() => setMode("edit")}
            onAnswerAgain={() => setMode("again")}
          />
        )
      ) : archived ? (
        <p className="text-muted-foreground text-sm">{t("fill.archived")}</p>
      ) : null}

      {earlier.length > 0 ? <EarlierResponses form={form} responses={earlier} /> : null}
    </div>
  );
};

/** The reader's submitted answers, with Edit where the form lets people edit
 *  after submitting, and Answer again where it takes more than one each. */
const Answered = ({
  form,
  version,
  response,
  onEdit,
  onAnswerAgain,
}: {
  form: FormRead;
  version: FormVersionRead;
  response: FormResponseRead;
  onEdit: () => void;
  onAnswerAgain: () => void;
}) => {
  const { t, i18n } = useTranslation("forms");
  const open = response.archived_at === null && form.archived_at === null;
  const submitted = response.submitted_at
    ? dateTimeFormat(i18n.language, { dateStyle: "medium", timeStyle: "short" }).format(
        new Date(response.submitted_at)
      )
    : "";

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm">
          {response.submitted_at
            ? t("fill.submittedOn", { date: submitted })
            : t("states.archived")}
        </p>
        <div className="flex flex-wrap gap-2">
          {open && form.edit_after_submit ? (
            <Button type="button" variant="outline" size="sm" onClick={onEdit}>
              <Pencil className="h-4 w-4" />
              {t("fill.edit")}
            </Button>
          ) : null}
          {form.archived_at === null && !form.one_per_person ? (
            <Button type="button" variant="outline" size="sm" onClick={onAnswerAgain}>
              <RotateCcw className="h-4 w-4" />
              {t("fill.answerAgain")}
            </Button>
          ) : null}
        </div>
      </div>
      <FormAnswers
        sections={version.sections}
        answers={response.answers}
        updatedAt={response.updated_at}
      />
    </div>
  );
};

/** The reader's other responses: to earlier versions, or more than one to
 *  this one, each opening on its own page. */
const EarlierResponses = ({
  form,
  responses,
}: {
  form: FormRead;
  responses: FormResponseRead[];
}) => {
  const { t, i18n } = useTranslation("forms");
  const gp = useCommunityPath();
  const when = (date: string) =>
    dateTimeFormat(i18n.language, { dateStyle: "medium" }).format(new Date(date));
  return (
    <section className="space-y-2 border-t pt-4">
      <h3 className="font-medium text-muted-foreground text-sm">{t("fill.earlier")}</h3>
      <ul className="space-y-1 text-sm">
        {responses.map((response) => (
          <li key={response.id}>
            <Link
              to={gp(formResponseRoute(form.initiative_id, form.id, response.id))}
              className="hover:underline"
            >
              {t("fill.earlierLine", {
                version: response.version_number ?? "",
                date: when(response.submitted_at ?? response.created_at),
              })}
            </Link>
            <span className="text-muted-foreground">
              {" · "}
              {t(
                response.submitted_at
                  ? response.counts === false
                    ? "states.stale"
                    : "states.submitted"
                  : "states.draft"
              )}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
};

/**
 * The questions of the sections the answers so far show, each asking for its
 * kind of answer: what the fill-in edits, and what an item being added asks
 * of a form its page requires.
 */
export const FormQuestions = ({
  form,
  sections,
  answers,
  onAnswer,
  disabled = false,
  updatedAt,
}: {
  form: Pick<FormRead, "id" | "initiative_id">;
  sections: FormSectionRead[];
  answers: Answers;
  onAnswer: (key: string, value: unknown) => void;
  disabled?: boolean;
  /** When the response last changed, which a signature made before it says. */
  updatedAt?: string;
}) => {
  const { t } = useTranslation("forms");
  const idPrefix = useId();
  const searchMembers = useSearchMembers();
  const files = useFileFieldFiles(form.initiative_id);
  return shownSections(sections, answers).map((section) => (
    <section key={section.key} className="space-y-5">
      {section.title || section.description ? (
        <header className="space-y-1">
          {section.title ? <h3 className="font-semibold text-base">{section.title}</h3> : null}
          {section.description ? (
            <p className="whitespace-pre-line text-muted-foreground text-sm">
              {section.description}
            </p>
          ) : null}
        </header>
      ) : null}
      {section.questions.map((question) => {
        const id = `${idPrefix}-${question.key}`;
        return (
          <div key={question.key} className="space-y-2">
            <div className="flex items-baseline justify-between gap-2">
              <Label id={`${id}-label`} htmlFor={id}>
                {question.definition.name}
              </Label>
              {question.required ? (
                <span className="text-muted-foreground text-xs">{t("fill.required")}</span>
              ) : null}
            </div>
            {question.help ? (
              <p id={`${id}-help`} className="whitespace-pre-line text-muted-foreground text-sm">
                {question.help}
              </p>
            ) : null}
            <fieldset
              aria-labelledby={`${id}-label`}
              aria-describedby={question.help ? `${id}-help` : undefined}
              className="min-w-0"
            >
              <PropertyInput
                id={id}
                definition={questionDefinition(question.definition)}
                value={answers[question.key] ?? null}
                onChange={(value) => onAnswer(question.key, value)}
                disabled={disabled}
                initiativeId={form.initiative_id}
                canOpen={{ tool: Tool.form, id: form.id }}
                searchMembers={searchMembers}
                files={files}
                updatedAt={updatedAt}
              />
            </fieldset>
          </div>
        );
      })}
    </section>
  ));
};

/**
 * The form's questions ({@link FormQuestions}) and the buttons that keep the
 * answers: Save draft and Submit for a response still being written, Save for
 * one already submitted. Submit waits until every required question shown is
 * answered. A response's own page edits it with this too.
 */
export const FormResponseEditor = ({
  form,
  version,
  response,
  subject,
  onCancel,
  onSaved,
}: {
  form: FormRead;
  version: FormVersionRead;
  /** The response being changed; null for a new one. */
  response: FormResponseRead | null;
  subject?: FormSubject;
  onCancel?: () => void;
  onSaved: (response: FormResponseRead, submitted: boolean) => void;
}) => {
  const { t } = useTranslation(["forms", "common"]);
  const held = useMemo<Answers>(
    () => answersOf(version.sections, response?.answers),
    [version.sections, response?.answers]
  );
  const [answers, setAnswers] = useState<Answers>(held);
  const [changed, setChanged] = useState<ReadonlySet<string>>(() => new Set());
  const create = useCreateFormResponse(form.id);
  const update = useUpdateFormResponse(form.id);
  const pending = create.isPending || update.isPending;
  const missing = missingRequired(version.sections, answers);
  const submitted = response?.submitted_at != null;

  const save = (submit: boolean) => {
    const done = (saved: FormResponseRead) => {
      toast.success(t(submit ? "fill.submitted" : submitted ? "fill.saved" : "fill.draftSaved"));
      onSaved(saved, submit);
    };
    if (response) {
      const shown = shownSections(version.sections, answers);
      update.mutate(
        {
          responseId: response.id,
          data: { ...answerChanges(shown, answers, changed, held), submit },
        },
        { onSuccess: done }
      );
      return;
    }
    create.mutate(
      { ...everyAnswer(version.sections, answers), submit, ...(subject ? { subject } : {}) },
      { onSuccess: done }
    );
  };

  return (
    <div className="space-y-8">
      <FormQuestions
        form={form}
        sections={version.sections}
        answers={answers}
        onAnswer={(key, value) => {
          setAnswers((current) => ({ ...current, [key]: value }));
          setChanged((current) => new Set(current).add(key));
        }}
        disabled={pending}
        updatedAt={response?.updated_at}
      />

      <div className="flex flex-wrap items-center justify-end gap-2 border-t pt-4">
        {missing.length > 0 ? (
          <p className="mr-auto text-muted-foreground text-sm">
            {t("fill.missing", { count: missing.length })}
          </p>
        ) : null}
        {onCancel ? (
          <Button type="button" variant="ghost" onClick={onCancel} disabled={pending}>
            {t("common:cancel")}
          </Button>
        ) : null}
        {submitted ? (
          <Button
            type="button"
            onClick={() => save(false)}
            disabled={pending || changed.size === 0 || missing.length > 0}
          >
            {t("fill.save")}
          </Button>
        ) : (
          <>
            <Button
              type="button"
              variant="outline"
              onClick={() => save(false)}
              disabled={pending || changed.size === 0}
            >
              {t("fill.saveDraft")}
            </Button>
            <Button
              type="button"
              onClick={() => save(true)}
              disabled={pending || missing.length > 0}
            >
              {t("fill.submit")}
            </Button>
          </>
        )}
      </div>
    </div>
  );
};
