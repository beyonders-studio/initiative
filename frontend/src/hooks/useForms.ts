/**
 * The forms tool's reads and writes beyond the standard ones: its versions,
 * the draft the builder saves, Publish, and the responses people give.
 *
 * Each takes the community it reads in rather than the route's, because the
 * fill-in is drawn wherever a form is asked for (its page, or an embed of it
 * in another tool's page) and is handed the form's community.
 */

import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";

import {
  createFormResponse,
  discardFormDraft,
  getListFormResponsesQueryOptions,
  getListFormVersionsQueryOptions,
  getReadFormQueryKey,
  getReadFormQueryOptions,
  getReadFormResponseQueryKey,
  getReadFormResponseQueryOptions,
  getReadFormVersionQueryKey,
  getReadFormVersionQueryOptions,
  getSummarizeFormQueryOptions,
  publishForm,
  reopenFormResponse,
  saveFormDraft,
  startFormDraft,
  updateFormResponse,
} from "@/api/generated/forms/forms";
import {
  ContentKind,
  type FormDraftUpdate,
  type FormRead,
  type FormResponseRead,
  type FormResponseWrite,
  type FormVersionRead,
  type ListFormResponsesParams,
  Tool,
} from "@/api/generated/initiativeAPI.schemas";
import { compose, invalidate, q } from "@/api/query-keys";
import { TOOL_HOOKS } from "@/hooks/toolHooks";
import { useApiMutation } from "@/hooks/useApiMutation";
import type { FieldSaveKind } from "@/hooks/useFieldSave";
import type { MutationOpts } from "@/types/mutation";

// ── The standard seven ──────────────────────────────────────────────────────
// Built in `toolHooks.ts` from the generated client.

const forms = TOOL_HOOKS[Tool.form];

export const useFormsList = forms.useList;
export const useCreateForm = forms.useCreate;
export const useUpdateForm = forms.useUpdate;
export const useDeleteForm = forms.useDelete;

/** What a change to one form makes stale: its own reads (its versions, its
 *  responses, its summary) and every list it is in. */
const formChanged = (formId: number) =>
  compose(q.toolSubtree(Tool.form, formId), q.toolLists(Tool.form));

/** Where one response is read, by its own id. */
const RESPONSES_PATH = "/api/v1/form-responses";

/** What a response's change makes stale: its form's reads, its own, and the
 *  links that say whether it is still open. */
const responseChanged = (formId: number) =>
  compose(formChanged(formId), { communityPrefix: [RESPONSES_PATH] }, q.relationships());

// ── Reads ────────────────────────────────────────────────────────────────────

/** One form. `null` holds the read until the id is known. */
export const useFormRead = (communityId: number, formId: number | null) =>
  useQuery({
    ...getReadFormQueryOptions(communityId, formId ?? 0),
    enabled: formId !== null && formId > 0,
  });

/** One version's questions, as they were asked; the draft's for a writer. */
export const useFormVersion = (
  communityId: number,
  formId: number,
  versionId: number | null | undefined
) =>
  useQuery({
    ...getReadFormVersionQueryOptions(communityId, formId, versionId ?? 0),
    enabled: versionId != null && versionId > 0,
  });

/** Every published version, newest first, and the draft above them for a
 *  writer. */
export const useFormVersions = (communityId: number, formId: number, enabled = true) =>
  useQuery({ ...getListFormVersionsQueryOptions(communityId, formId), enabled });

/** One page of the responses the reader can read: everyone's for a writer,
 *  their own otherwise. */
export const useFormResponses = (
  communityId: number,
  formId: number,
  params: ListFormResponsesParams,
  enabled = true
) =>
  useQuery({
    ...getListFormResponsesQueryOptions(communityId, formId, params),
    placeholderData: keepPreviousData,
    enabled,
  });

/** One response, with its answers. */
export const useFormResponse = (communityId: number, responseId: number | null) =>
  useQuery({
    ...getReadFormResponseQueryOptions(communityId, responseId ?? 0),
    enabled: responseId !== null && responseId > 0,
  });

/** How a version was answered across its submitted responses. */
export const useFormSummary = (
  communityId: number,
  formId: number,
  versionId: number | null,
  enabled = true
) =>
  useQuery({
    ...getSummarizeFormQueryOptions(
      communityId,
      formId,
      versionId === null ? undefined : { version_id: versionId }
    ),
    enabled,
  });

// ── Responses ────────────────────────────────────────────────────────────────

const responseSaves = new Map<number, FieldSaveKind<FormResponseRead, FormResponseWrite>>();

/** How a response of `formId` is saved field by field: its tags, which the
 *  form's writers change on anyone's response. The form's responses list it,
 *  and the form's lists count it. */
export const formResponseSaves = (formId: number) => {
  let kind = responseSaves.get(formId);
  if (!kind) {
    kind = {
      name: `form-response-${formId}`,
      readKey: (communityId, id) => getReadFormResponseQueryKey(communityId, id),
      patch: (communityId, id, patch) => updateFormResponse(communityId, id, patch),
      properties: ContentKind.form_response,
      lists: () => formChanged(formId),
      itself: (id) => ({
        communityExact: [`${RESPONSES_PATH}/${id}`],
      }),
    };
    responseSaves.set(formId, kind);
  }
  return kind;
};

/** Answer the form's current version, as a draft or submitted. */
export const useCreateFormResponse = (
  communityId: number,
  formId: number,
  options?: MutationOpts<FormResponseRead, FormResponseWrite>
) =>
  useApiMutation<FormResponseRead, FormResponseWrite>(
    {
      mutationFn: (data) => createFormResponse(communityId, formId, data),
      invalidate: () => invalidate(responseChanged(formId)),
      errorKey: "forms:fill.error",
    },
    options
  );

/** Change one's own answers, or submit a draft. */
export const useUpdateFormResponse = (
  communityId: number,
  formId: number,
  options?: MutationOpts<FormResponseRead, { responseId: number; data: FormResponseWrite }>
) =>
  useApiMutation<FormResponseRead, { responseId: number; data: FormResponseWrite }>(
    {
      mutationFn: ({ responseId, data }) => updateFormResponse(communityId, responseId, data),
      invalidate: () => invalidate(responseChanged(formId)),
      errorKey: "forms:fill.error",
    },
    options
  );

/** Send a submitted response back to its respondent as a draft. */
export const useReopenFormResponse = (
  communityId: number,
  formId: number,
  options?: MutationOpts<FormResponseRead, number>
) =>
  useApiMutation<FormResponseRead, number>(
    {
      mutationFn: (responseId) => reopenFormResponse(communityId, responseId),
      invalidate: () => invalidate(responseChanged(formId)),
      errorKey: "forms:response.reopenError",
    },
    options
  );

// ── The draft and its versions ───────────────────────────────────────────────

/**
 * Put the draft the server answered with where the builder reads it, so it
 * does not fall back to the version it was copied from while the form is read
 * again: the first save after a Publish starts a draft of its own.
 */
const useSeedDraft = (communityId: number, formId: number) => {
  const client = useQueryClient();
  return (draft: FormVersionRead) => {
    client.setQueryData(getReadFormVersionQueryKey(communityId, formId, draft.id), draft);
    client.setQueryData<FormRead>(getReadFormQueryKey(communityId, formId), (form) =>
      form ? { ...form, draft_version_id: draft.id } : form
    );
    return invalidate(formChanged(formId));
  };
};

/** Save the whole draft, as the builder holds it. */
export const useSaveFormDraft = (
  communityId: number,
  formId: number,
  options?: MutationOpts<FormVersionRead, FormDraftUpdate>
) => {
  const seed = useSeedDraft(communityId, formId);
  return useApiMutation<FormVersionRead, FormDraftUpdate>(
    {
      mutationFn: (data) => saveFormDraft(communityId, formId, data),
      invalidate: seed,
      errorKey: "forms:builder.saveError",
    },
    options
  );
};

/** Start the draft from a published version: "Edit from this version". */
export const useStartFormDraft = (
  communityId: number,
  formId: number,
  options?: MutationOpts<FormVersionRead, number>
) => {
  const seed = useSeedDraft(communityId, formId);
  return useApiMutation<FormVersionRead, number>(
    {
      mutationFn: (fromVersionId) =>
        startFormDraft(communityId, formId, { from_version_id: fromVersionId }),
      invalidate: seed,
      errorKey: "forms:versions.editFromError",
    },
    options
  );
};

/** Throw the draft away; the current version is untouched. */
export const useDiscardFormDraft = (
  communityId: number,
  formId: number,
  options?: MutationOpts<void, void>
) => {
  const client = useQueryClient();
  return useApiMutation<void, void>(
    {
      mutationFn: () => discardFormDraft(communityId, formId),
      invalidate: () => {
        client.setQueryData<FormRead>(getReadFormQueryKey(communityId, formId), (form) =>
          form ? { ...form, draft_version_id: null } : form
        );
        return invalidate(formChanged(formId));
      },
      errorKey: "forms:builder.discardError",
    },
    options
  );
};

/** Number the draft and make it the version people fill in. */
export const usePublishForm = (
  communityId: number,
  formId: number,
  options?: MutationOpts<FormVersionRead, { ask_again: boolean }>
) =>
  useApiMutation<FormVersionRead, { ask_again: boolean }>(
    {
      mutationFn: (data) => publishForm(communityId, formId, data),
      invalidate: () => invalidate(responseChanged(formId)),
      errorKey: "forms:publish.error",
    },
    options
  );
