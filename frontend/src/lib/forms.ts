/**
 * What a form asks and how its answers are read, in the terms every surface
 * of the tool shares: the fill-in, the builder, the summary and a response's
 * page.
 *
 * A question is a property its version owns, so its answer is a property
 * value like any other and is drawn with the kit's own inputs. What is the
 * form's own is here: which sections the answers so far show, which required
 * questions are still empty (the server's check, mirrored so Submit can wait
 * for it), and the draft the builder saves.
 */

import {
  type CounterSettingsInput,
  type FormDraftUpdate,
  type FormQuestionDefinition,
  type FormQuestionDraft,
  type FormQuestionRead,
  type FormResponseWrite,
  type FormSectionDraft,
  type FormSectionRead,
  type FormShowWhen,
  type FormSubject,
  type FormVersionRead,
  MetadataType,
  type PropertyDefinitionBase,
  type PropertyOption,
  type PropertySummary,
  type PropertyValueInput,
} from "@/api/generated/initiativeAPI.schemas";
import { definitionProblem, PROPERTY_TYPES } from "@/ui/properties/NewPropertyForm";
import {
  isEmptyPropertyValue,
  normalizeOptionList,
  normalizePropertyValue,
  type PropertyDefinition,
  typeRequiresOptions,
} from "@/ui/properties/propertyHelpers";

/** Answers in hand, by question key. */
export type Answers = Readonly<Record<string, unknown>>;

/** The longest a question may be, as a property's name is. */
export const QUESTION_LENGTH = 100;

/**
 * The kinds of answer a form asks for: every type people define a property
 * as, so a new property type is a new question type. A file is kept in the
 * form's initiative, so a community form, which has none, asks for no file.
 */
export const questionTypes = (initiativeId: number | null): MetadataType[] =>
  PROPERTY_TYPES.filter((type) => initiativeId !== null || type !== MetadataType.file);

/** The questions a section may be shown on the answer to: one or several
 *  options picked. */
export const isChoice = (type: MetadataType): boolean => typeRequiresOptions(type);

/** Whether a response answers its form: submitted, to a version that still
 *  counts. The form's `my_response` names one only while its version does. */
export const isAnswered = (
  response: { submitted_at?: string | null; counts?: boolean } | null | undefined
): boolean => response?.submitted_at != null && response.counts !== false;

/** A question's definition as the kit's inputs and cells read one. */
export const questionDefinition = (definition: FormQuestionDefinition): PropertyDefinition => ({
  id: definition.id,
  name: definition.name,
  type: definition.type,
  options: definition.options ?? null,
  currency: definition.currency ?? null,
  counter: definition.counter ?? null,
});

/**
 * The sections the answers show, in order: one always, or when the choice
 * question it names was answered with one of its options, in a section shown
 * before it. A section shown on an answer in a hidden one is hidden with it,
 * as the server reads them at submit, when it takes away the answers in
 * every hidden section.
 */
export const shownSections = <
  S extends { show_when?: FormShowWhen | null; questions: readonly { key: string }[] },
>(
  sections: readonly S[],
  answers: Answers
): S[] => {
  const shown: S[] = [];
  const reached = new Set<string>();
  for (const section of sections) {
    const show = section.show_when;
    const given = show && reached.has(show.question) ? answers[show.question] : undefined;
    if (
      !show ||
      [given].flat().some((value) => typeof value === "string" && show.options.includes(value))
    ) {
      shown.push(section);
      for (const question of section.questions) reached.add(question.key);
    }
  }
  return shown;
};

/** Whether an answer is still to be given: nothing, blank, nothing picked,
 *  or a box left unticked. */
export const isUnanswered = (value: unknown): boolean =>
  value === false || isEmptyPropertyValue(value);

/** The required questions, in the sections the answers show, still to be
 *  answered. Submit waits until there are none, as the server does. */
export const missingRequired = (
  sections: FormSectionRead[],
  answers: Answers
): FormQuestionRead[] =>
  shownSections(sections, answers).flatMap((section) =>
    section.questions.filter((question) => question.required && isUnanswered(answers[question.key]))
  );

/** A response's answers by question key, as its inputs edit them. */
export const answersOf = (
  sections: FormSectionRead[],
  summaries: readonly PropertySummary[] | undefined
): Record<string, unknown> => {
  const byProperty = new Map((summaries ?? []).map((summary) => [summary.property_id, summary]));
  return Object.fromEntries(
    sections.flatMap((section) =>
      section.questions.flatMap((question) => {
        const summary = byProperty.get(question.definition.id);
        return summary ? [[question.key, normalizePropertyValue(summary)]] : [];
      })
    )
  );
};

/**
 * What a save sends: the answers the person changed, and the ones they took
 * away. Only what changed goes, so a signature already given stays as it was
 * signed.
 */
export const answerChanges = (
  sections: FormSectionRead[],
  answers: Answers,
  changed: ReadonlySet<string>,
  held: Answers
): { answers: PropertyValueInput[]; removed: number[] } => {
  const touched = sections
    .flatMap((section) => section.questions)
    .filter((question) => changed.has(question.key));
  return {
    answers: touched
      .filter((question) => !isEmptyPropertyValue(answers[question.key]))
      .map((question) => ({ property_id: question.definition.id, value: answers[question.key] })),
    removed: touched
      .filter(
        (question) =>
          isEmptyPropertyValue(answers[question.key]) && !isEmptyPropertyValue(held[question.key])
      )
      .map((question) => question.definition.id),
  };
};

/** What a new response sends: every answer the sections the answers show
 *  hold. */
export const everyAnswer = (
  sections: FormSectionRead[],
  answers: Answers
): { answers: PropertyValueInput[]; removed: number[] } => {
  const shown = shownSections(sections, answers);
  const every = new Set(shown.flatMap((section) => section.questions.map((q) => q.key)));
  return answerChanges(shown, answers, every, {});
};

// ---------------------------------------------------------------------------
// Answering while an item is added
// ---------------------------------------------------------------------------

/** A required form that asks nothing of the person adding the item: one they
 *  cannot fill in (they cannot open it, or it takes no answers), or one
 *  answered once per person that they have answered. */
export const ASKS_NOTHING = "asksNothing";

/**
 * A required form's answers while the item it is about is being added: the
 * questions of the version people fill in, what is given so far, and the
 * reader's own saved draft of it where there is one, which adding the item
 * finishes; or {@link ASKS_NOTHING}.
 */
export type FormDraft =
  | { version: FormVersionRead; answers: Answers; saved?: { id: number; answers: Answers } }
  | typeof ASKS_NOTHING;

/** Whether a draft lets the item be added: every required question it shows
 *  is answered, or it asks nothing. Not until its questions are read. */
export const formDraftDone = (draft: FormDraft | undefined): boolean =>
  draft === ASKS_NOTHING ||
  (draft !== undefined && missingRequired(draft.version.sections, draft.answers).length === 0);

/** What a draft sends once the item is made: its answers, submitted, about
 *  the item; for a saved draft it finishes, the answers changed since. */
export const draftResponse = (
  draft: Exclude<FormDraft, typeof ASKS_NOTHING>,
  subject: FormSubject
): FormResponseWrite => {
  const { saved } = draft;
  if (!saved) {
    return { ...everyAnswer(draft.version.sections, draft.answers), submit: true, subject };
  }
  const shown = shownSections(draft.version.sections, draft.answers);
  const changed = new Set(
    shown
      .flatMap((section) => section.questions)
      .filter((question) => draft.answers[question.key] !== saved.answers[question.key])
      .map((question) => question.key)
  );
  return { ...answerChanges(shown, draft.answers, changed, saved.answers), submit: true };
};

// ---------------------------------------------------------------------------
// The builder's draft
// ---------------------------------------------------------------------------

/** One question as the builder holds it: as the draft saves it, every
 *  field present. */
export type DraftQuestion = Required<FormQuestionDraft>;

/** One section as the builder holds it. */
export type DraftSection = Required<Omit<FormSectionDraft, "questions">> & {
  questions: DraftQuestion[];
};

/** A key for a new question or section, kept by it from version to version. */
export const newKey = (): string => crypto.randomUUID();

/** A value for a new option: kept by it however its label changes, so a
 *  section shown on it stays shown on it. */
export const newOptionValue = (): string => crypto.randomUUID().slice(0, 8);

/** A new question asking for `type`, with one option to fill in for a choice. */
export const newQuestion = (type: MetadataType = MetadataType.text): DraftQuestion => ({
  key: newKey(),
  required: false,
  help: "",
  definition: {
    name: "",
    type,
    options: typeRequiresOptions(type) ? [{ value: newOptionValue(), label: "" }] : null,
    currency: null,
    counter: null,
    color: null,
  },
});

/** A new section, holding one question. */
export const newSection = (): DraftSection => ({
  key: newKey(),
  title: "",
  description: "",
  show_when: null,
  questions: [newQuestion()],
});

/** A copy of a question beside it: the same wording and options under a key
 *  of its own. */
export const duplicateQuestion = (question: DraftQuestion): DraftQuestion => ({
  ...question,
  key: newKey(),
  definition: {
    ...question.definition,
    options: question.definition.options?.map((option) => ({ ...option })) ?? null,
  },
});

/** A version's sections as the builder edits them. A question's definition
 *  is matched by its key on save, so its id is left behind. */
export const draftOf = (sections: FormSectionRead[]): DraftSection[] =>
  sections.map((section) => ({
    key: section.key,
    title: section.title,
    description: section.description,
    show_when: section.show_when ?? null,
    questions: section.questions.map((question) => ({
      key: question.key,
      required: question.required,
      help: question.help,
      definition: {
        name: question.definition.name,
        type: question.definition.type,
        options: question.definition.options ?? null,
        currency: question.definition.currency ?? null,
        counter: (question.definition.counter as CounterSettingsInput | null | undefined) ?? null,
        color: question.definition.color ?? null,
      },
    })),
  }));

/** The options a choice question offers, as they are saved: one with no
 *  label yet is dropped, whatever value it was given. */
export const offeredOptions = (definition: PropertyDefinitionBase): PropertyOption[] =>
  normalizeOptionList((definition.options ?? []).filter((option) => option.label.trim()));

/** Why the draft can't be saved yet: a question with nothing written, or one
 *  whose kind of answer the kit can't define as it stands (a choice with no
 *  option, a counter whose settings don't hold). Null once it can. */
export const draftProblem = (
  sections: DraftSection[]
): "unwritten" | NonNullable<ReturnType<typeof definitionProblem>> | null => {
  const questions = sections.flatMap((section) => section.questions);
  if (questions.some((question) => !question.definition.name.trim())) return "unwritten";
  for (const question of questions) {
    const problem = definitionProblem(question.definition);
    if (problem) return problem;
  }
  return null;
};

/** The choice questions in the sections before `index`: what that section
 *  may be shown on. */
export const choicesBefore = (sections: DraftSection[], index: number): DraftQuestion[] =>
  sections
    .slice(0, index)
    .flatMap((section) => section.questions)
    .filter((question) => isChoice(question.definition.type));

/** A section's condition as it still holds: on a choice question before it,
 *  and on options that question still offers. A condition that no longer
 *  holds is dropped rather than refused. */
const standingCondition = (sections: DraftSection[], index: number): FormShowWhen | null => {
  const show = sections[index].show_when;
  if (!show) return null;
  const question = choicesBefore(sections, index).find((each) => each.key === show.question);
  if (!question) return null;
  const offered = new Set(offeredOptions(question.definition).map((option) => option.value));
  const options = show.options.filter((value) => offered.has(value));
  return options.length > 0 ? { question: show.question, options } : null;
};

/** The whole draft, as Save sends it. */
export const draftPayload = (sections: DraftSection[]): FormDraftUpdate => ({
  sections: sections.map((section, index) => ({
    key: section.key,
    title: section.title.trim(),
    description: section.description.trim(),
    show_when: standingCondition(sections, index),
    questions: section.questions.map((question) => ({
      key: question.key,
      required: question.required,
      help: question.help.trim(),
      definition: {
        ...question.definition,
        name: question.definition.name.trim(),
        options: isChoice(question.definition.type) ? offeredOptions(question.definition) : null,
        currency:
          question.definition.type === MetadataType.currency ? question.definition.currency : null,
        counter:
          question.definition.type === MetadataType.counter ? question.definition.counter : null,
      },
    })),
  })),
});
