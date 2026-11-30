/**
 * A form, to fill in: the questions of its current version, each drawn with
 * the input its kind of answer has, and the sections an answer shows. Once
 * the reader has answered, their answers, and Edit where the form allows it.
 *
 * Drawn wherever a form is asked for: its own page, an embed in a page, and
 * the dialog (`FormFillInDialog`) a join, an entry form or an RSVP opens. It
 * is handed the form's community rather than reading the route's, so it reads
 * the same wherever it is.
 */

import { Link } from "@tanstack/react-router";
import { Pencil, RotateCcw } from "lucide-react";
import { useId, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  FormAnswersPer,
  type FormRead,
  type FormResponseBrief,
  type FormResponseRead,
  type FormSectionRead,
  type FormSubject,
  type FormVersionRead,
  Tool,
} from "@/api/generated/initiativeAPI.schemas";
import { useFileFieldFiles } from "@/components/tools/files/useFileFieldFiles";
import {
  useCreateFormResponse,
  useFormRead,
  useFormResponse,
  useFormResponses,
  useFormVersion,
  useUpdateFormResponse,
} from "@/hooks/useForms";
import { useSearchMembers } from "@/hooks/useUsers";
import { communityPath } from "@/lib/communityUrl";
import { getErrorMessage } from "@/lib/errorMessage";
import {
  type Answers,
  answerChanges,
  answersOf,
  everyAnswer,
  isShown,
  missingRequired,
  questionDefinition,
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
  /** The community the form is in. */
  communityId: number;
  formId: number;
  /** What the response is about, for a form answered for each item: the item
   *  it is filled in from, or the initiative it joins. */
  subject?: FormSubject;
  /** Told once the reader's response is submitted. */
  onSubmitted?: (response: FormResponseRead) => void;
}

/** Whether a response is about `subject`: any of the reader's is, on a form
 *  answered once per person or filled in on its own. */
const isAbout = (
  form: FormRead,
  response: Pick<FormResponseBrief, "subject">,
  subject: FormSubject | undefined
) =>
  form.answers_per === "person" ||
  (subject === undefined
    ? response.subject == null
    : response.subject?.kind === subject.kind && response.subject?.id === subject.id);

export const FormFillIn = ({ communityId, formId, subject, onSubmitted }: FormFillInProps) => {
  const { t } = useTranslation("forms");
  const formQuery = useFormRead(communityId, formId);
  const form = formQuery.data;
  const versionQuery = useFormVersion(communityId, formId, form?.current_version_id);
  const version = versionQuery.data;
  // The reader's own, about the subject where the form is answered for each
  // item; one filled in on its own has no subject to ask for.
  const aboutSubject = subject !== undefined && form?.answers_per !== FormAnswersPer.person;
  const listQuery = useFormResponses(
    communityId,
    formId,
    {
      mine: true,
      page_size: 50,
      ...(aboutSubject ? { subject_kind: subject.kind, subject_id: subject.id } : {}),
    },
    Boolean(form)
  );
  const mine = useMemo(
    () =>
      form
        ? (listQuery.data?.items ?? []).filter((response) => isAbout(form, response, subject))
        : [],
    [form, listQuery.data, subject]
  );
  // Their latest answer to the version people fill in now.
  const latestId =
    mine.find((response) => response.form_version_id === form?.current_version_id)?.id ??
    (form?.my_response && isAbout(form, form.my_response, subject) ? form.my_response.id : null);
  const latestQuery = useFormResponse(communityId, formId, latestId);
  const latest = latestId === null ? null : (latestQuery.data ?? null);
  const [mode, setMode] = useState<"view" | "edit" | "again">("view");

  if (formQuery.isError) {
    return (
      <p className="text-muted-foreground text-sm">
        {getErrorMessage(formQuery.error, "forms:notFoundDescription")}
      </p>
    );
  }
  if (
    !form ||
    versionQuery.isLoading ||
    listQuery.isLoading ||
    (latestId !== null && latestQuery.isLoading)
  ) {
    return <Skeleton className="h-40 w-full" />;
  }
  if (form.current_version_id === null || !version) {
    return <p className="text-muted-foreground text-sm">{t("fill.unpublished")}</p>;
  }

  // An archived form takes no answers, and an archived response is sealed.
  const archived = form.archived_at !== null;
  const sealed = latest?.archived_at != null;
  const earlier = mine.filter((response) => response.id !== latest?.id);
  const asking =
    !archived && (latest === null || mode === "again" || (!sealed && !latest.submitted_at));
  const editing = !archived && !sealed && latest?.submitted_at != null && mode === "edit";

  return (
    <div className="space-y-6">
      {archived && !latest ? (
        <p className="text-muted-foreground text-sm">{t("fill.archived")}</p>
      ) : asking ? (
        <FormResponseEditor
          key={mode === "again" ? "again" : (latest?.id ?? "new")}
          communityId={communityId}
          form={form}
          version={version}
          response={mode === "again" ? null : latest}
          subject={subject}
          onCancel={mode === "again" ? () => setMode("view") : undefined}
          onSaved={(saved, submitted) => {
            setMode("view");
            if (submitted) onSubmitted?.(saved);
          }}
        />
      ) : editing && latest ? (
        <FormResponseEditor
          key={`edit-${latest.id}`}
          communityId={communityId}
          form={form}
          version={version}
          response={latest}
          subject={subject}
          onCancel={() => setMode("view")}
          onSaved={() => setMode("view")}
        />
      ) : latest ? (
        <Answered
          form={form}
          version={version}
          response={latest}
          onEdit={() => setMode("edit")}
          onAnswerAgain={() => setMode("again")}
        />
      ) : null}

      {earlier.length > 0 ? (
        <EarlierResponses communityId={communityId} form={form} responses={earlier} />
      ) : null}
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
  communityId,
  form,
  responses,
}: {
  communityId: number;
  form: FormRead;
  responses: FormResponseRead[];
}) => {
  const { t, i18n } = useTranslation("forms");
  const when = (date: string) =>
    dateTimeFormat(i18n.language, { dateStyle: "medium" }).format(new Date(date));
  return (
    <section className="space-y-2 border-t pt-4">
      <h3 className="font-medium text-muted-foreground text-sm">{t("fill.earlier")}</h3>
      <ul className="space-y-1 text-sm">
        {responses.map((response) => (
          <li key={response.id}>
            <Link
              to={communityPath(
                communityId,
                formResponseRoute(form.initiative_id, form.id, response.id)
              )}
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
  return sections
    .filter((section) => isShown(section, answers))
    .map((section) => (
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
  communityId,
  form,
  version,
  response,
  subject,
  onCancel,
  onSaved,
}: {
  communityId: number;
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
  const create = useCreateFormResponse(communityId, form.id);
  const update = useUpdateFormResponse(communityId, form.id);
  const pending = create.isPending || update.isPending;
  const missing = missingRequired(version.sections, answers);
  const submitted = response?.submitted_at != null;

  const save = (submit: boolean) => {
    const done = (saved: FormResponseRead) => {
      toast.success(t(submit ? "fill.submitted" : submitted ? "fill.saved" : "fill.draftSaved"));
      onSaved(saved, submit);
    };
    if (response) {
      const shown = version.sections.filter((section) => isShown(section, answers));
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
