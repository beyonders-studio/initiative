import {
  ActorKind,
  FormAnswersPer,
  type FormQuestionRead,
  type FormRead,
  type FormResponseRead,
  type FormSectionRead,
  type FormVersionRead,
  MetadataType,
} from "@/api/generated/initiativeAPI.schemas";

import { ownerCan } from "./can";

let counter = 0;

export function resetCounter(): void {
  counter = 0;
}

/** A form with one published version, which its owner may write. */
export function buildForm(overrides: Partial<FormRead> = {}): FormRead {
  counter++;
  return {
    id: counter,
    name: `Form ${counter}`,
    description: "",
    initiative_id: 1,
    community_id: 1,
    created_by: 1,
    created_by_kind: ActorKind.member,
    created_by_install: null,
    created_at: "2026-11-01T00:00:00.000Z",
    updated_at: "2026-11-01T00:00:00.000Z",
    archived_at: null,
    can: ownerCan(),
    comments_enabled: true,
    tags: [],
    folder_id: null,
    properties: [],
    grants: [],
    one_per_person: true,
    edit_after_submit: false,
    answers_per: FormAnswersPer.item,
    counts_from_version: 1,
    current_version_id: 1,
    current_version_number: 1,
    draft_version_id: null,
    my_response: null,
    response_count: 0,
    ...overrides,
  };
}

/** One question: a text question unless the definition says otherwise. */
export function buildFormQuestion(
  overrides: Partial<Omit<FormQuestionRead, "definition">> & {
    definition?: Partial<FormQuestionRead["definition"]>;
  } = {}
): FormQuestionRead {
  counter++;
  const { definition, ...rest } = overrides;
  return {
    key: `question-${counter}`,
    required: false,
    help: "",
    ...rest,
    definition: {
      id: counter,
      name: `Question ${counter}`,
      type: MetadataType.text,
      options: null,
      currency: null,
      counter: null,
      color: null,
      ...definition,
    },
  };
}

/** One section, holding the questions given. */
export function buildFormSection(overrides: Partial<FormSectionRead> = {}): FormSectionRead {
  counter++;
  return {
    key: `section-${counter}`,
    title: "",
    description: "",
    show_when: null,
    questions: [],
    ...overrides,
  };
}

/** A published version: number 1 unless said otherwise. */
export function buildFormVersion(overrides: Partial<FormVersionRead> = {}): FormVersionRead {
  counter++;
  return {
    id: counter,
    form_id: 1,
    version_number: 1,
    published_at: "2026-11-02T00:00:00.000Z",
    published_by: 1,
    created_at: "2026-11-01T00:00:00.000Z",
    updated_at: "2026-11-02T00:00:00.000Z",
    response_count: 0,
    sections: [],
    ...overrides,
  };
}

/** A submitted response by the first user, to version 1. */
export function buildFormResponse(overrides: Partial<FormResponseRead> = {}): FormResponseRead {
  counter++;
  return {
    id: counter,
    form_id: 1,
    form_version_id: 1,
    version_number: 1,
    respondent_id: 1,
    subject: null,
    submitted_at: "2026-11-03T00:00:00.000Z",
    archived_at: null,
    created_at: "2026-11-03T00:00:00.000Z",
    updated_at: "2026-11-03T00:00:00.000Z",
    counts: true,
    answers: [],
    properties: [],
    ...overrides,
  };
}
