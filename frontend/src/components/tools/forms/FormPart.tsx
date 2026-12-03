/**
 * A form on an item's page, where its layout places one: the item's
 * responses to it and Fill in, or, while the item is being added, the
 * questions of a form its page requires.
 */

import { Link } from "@tanstack/react-router";
import { useEffect } from "react";
import { useTranslation } from "react-i18next";

import { FormAnswersPer, type FormSubject, Tool } from "@/api/generated/initiativeAPI.schemas";
import { useForm, useFormResponses, useFormVersion, useMyFormResponse } from "@/hooks/useForms";
import { useCommunityPath } from "@/lib/communityUrl";
import { ASKS_NOTHING, answersOf, type FormDraft, isAnswered } from "@/lib/forms";
import { formResponseRoute, toolDetailRoute } from "@/lib/tools";
import { RequiredNote } from "@/ui/layouts/DetailLayoutView";
import { FORM_PART_PREFIX } from "@/ui/layouts/detailLayout";
import { dateTimeFormat } from "@/ui/lib/intl";
import { Skeleton } from "@/ui/skeleton";

import { FormQuestions } from "./FormFillIn";
import { Person, ResponseState } from "./responseParts";
import { FillInButton, useFillInDialog } from "./useFillInDialog";

/**
 * The item's responses to a form, each opening its own page, and Fill in for
 * a reader of the form. A form answered once per person shows the reader's
 * own, since that is what counts for them. A required one with no response
 * that counts is missing, as an empty required field is; so is one the
 * reader cannot open.
 */
export const FormOnItem = ({
  formId,
  required,
  subject,
}: {
  formId: number;
  required: boolean;
  /** The item the responses are about. */
  subject: FormSubject;
}) => {
  const { t, i18n } = useTranslation("forms");
  const gp = useCommunityPath();
  const { fillIn, dialog } = useFillInDialog();
  const formQuery = useForm(formId);
  const form = formQuery.data;
  const perPerson = form?.answers_per === FormAnswersPer.person;
  const mine = useMyFormResponse(perPerson ? form : undefined);
  const about =
    useFormResponses(
      formId,
      { subject_kind: subject.kind, subject_id: subject.id, page_size: 50 },
      { enabled: form !== undefined && !perPerson }
    ).data?.items ?? [];
  const responses = perPerson ? mine.mine : about;

  if (formQuery.isError) {
    return required ? (
      <div
        className="flex min-w-0 flex-col gap-1"
        data-required-missing={`${FORM_PART_PREFIX}${formId}`}
      >
        <p className="text-muted-foreground text-sm">{t("part.unreadable")}</p>
        <RequiredNote adding={false} />
      </div>
    ) : null;
  }
  if (!form) return <Skeleton className="h-16 w-full" />;

  const counted = perPerson ? isAnswered(mine.response) : responses.some(isAnswered);
  const open = form.current_version_id !== null && form.archived_at === null;
  const when = dateTimeFormat(i18n.language, { dateStyle: "medium" });

  return (
    <section
      className="flex min-w-0 flex-col gap-2"
      aria-label={form.name}
      data-required-missing={required && !counted ? `${FORM_PART_PREFIX}${form.id}` : undefined}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Link
          to={gp(toolDetailRoute(Tool.form, form.initiative_id, form.id))}
          className="min-w-0 truncate font-medium text-sm underline-offset-4 hover:underline"
        >
          {form.name}
        </Link>
        {open ? <FillInButton onClick={() => fillIn(form.id, subject)} /> : null}
      </div>
      {responses.length > 0 ? (
        <ul className="flex flex-col gap-1">
          {responses.map((response) => (
            <li key={response.id} className="flex flex-wrap items-center gap-2 text-sm">
              <Person userId={response.respondent_id} variant="chip" />
              <Link
                to={gp(formResponseRoute(form.initiative_id, form.id, response.id))}
                className="text-muted-foreground underline-offset-4 hover:underline"
              >
                {when.format(new Date(response.submitted_at ?? response.created_at))}
              </Link>
              <ResponseState response={response} />
            </li>
          ))}
        </ul>
      ) : null}
      {required && !counted ? <RequiredNote adding={false} /> : null}
      {dialog}
    </section>
  );
};

/**
 * The questions of a form the item's page requires, asked while the item is
 * being added: what is given is `value`, sent as a submitted response about
 * the item once it is made. A form that asks nothing here (one the person
 * cannot fill in, or one answered once per person that they have answered)
 * draws nothing; the item shows the first as missing once it is made.
 */
export const FormToAdd = ({
  formId,
  value,
  onChange,
}: {
  formId: number;
  value: FormDraft | undefined;
  onChange: (draft: FormDraft) => void;
}) => {
  const { t } = useTranslation("forms");
  const formQuery = useForm(formId);
  const form = formQuery.data;
  const answerable =
    form !== undefined && form.current_version_id !== null && form.archived_at === null;
  const perPerson = form?.answers_per === FormAnswersPer.person;
  // Answered once, it counts here too; a draft of it is finished here, on the
  // version it was begun on. One archived takes no answers, and on a form
  // that takes one each, nor does another.
  const mine = useMyFormResponse(answerable && perPerson ? form : undefined);
  const saved = mine.response;
  const draft = saved && !saved.submitted_at && saved.archived_at == null ? saved : null;
  const versionQuery = useFormVersion(
    formId,
    answerable ? (draft?.form_version_id ?? form.current_version_id) : null
  );
  const version = versionQuery.data;
  const asksNothing =
    formQuery.isError ||
    versionQuery.isError ||
    (form !== undefined && !answerable) ||
    isAnswered(saved) ||
    (saved?.archived_at != null && form?.one_per_person === true);
  const settled = !perPerson || !mine.isLoading;

  // The adding dialog waits on what this asks: nothing, or its questions.
  useEffect(() => {
    if (asksNothing) {
      if (value !== ASKS_NOTHING) onChange(ASKS_NOTHING);
    } else if (
      version &&
      settled &&
      (value === undefined || value === ASKS_NOTHING || value.version.id !== version.id)
    ) {
      if (draft) {
        const held = answersOf(version.sections, draft.answers);
        onChange({ version, answers: held, saved: { id: draft.id, answers: held } });
      } else {
        onChange({ version, answers: {} });
      }
    }
  }, [asksNothing, settled, version, value, onChange, draft]);

  if (asksNothing) return null;
  if (!form || value === undefined || value === ASKS_NOTHING) {
    return <Skeleton className="h-24 w-full" />;
  }
  return (
    <section className="flex min-w-0 flex-col gap-4 rounded-md border p-4" aria-label={form.name}>
      <header className="space-y-1">
        <div className="flex items-baseline justify-between gap-2">
          <h3 className="font-medium text-sm">{form.name}</h3>
          <span className="text-muted-foreground text-xs">{t("fill.required")}</span>
        </div>
        {form.description ? (
          <p className="whitespace-pre-line text-muted-foreground text-sm">{form.description}</p>
        ) : null}
      </header>
      <FormQuestions
        form={form}
        sections={value.version.sections}
        answers={value.answers}
        onAnswer={(key, answer) =>
          onChange({ version: value.version, answers: { ...value.answers, [key]: answer } })
        }
      />
    </section>
  );
};
