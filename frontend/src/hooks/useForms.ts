/**
 * The forms tool's reads and writes beyond the standard ones: its versions,
 * the draft the builder saves, Publish, and the responses people give.
 *
 * Each takes the community it reads in rather than the route's, because the
 * fill-in is drawn wherever a form is asked for (an embed, a join, an RSVP)
 * and is handed the form's community.
 */

import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo } from "react";
import { useTranslation } from "react-i18next";

import {
  createFormResponse,
  discardFormDraft,
  getListFormResponsesQueryOptions,
  getListFormVersionsQueryOptions,
  getReadEntryFormQueryKey,
  getReadEntryFormQueryOptions,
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
  setEntryForm,
  startFormDraft,
  updateFormResponse,
} from "@/api/generated/forms/forms";
import {
  ContentKind,
  type EntryFormRead,
  type EntryFormUpdate,
  type FormDraftUpdate,
  type FormRead,
  type FormResponseRead,
  type FormResponseWrite,
  type FormSubject,
  type FormVersionRead,
  type ListFormResponsesParams,
  Tool,
} from "@/api/generated/initiativeAPI.schemas";
import { compose, invalidate, q } from "@/api/query-keys";
import { TOOL_HOOKS } from "@/hooks/toolHooks";
import { useApiMutation } from "@/hooks/useApiMutation";
import type { FieldSaveKind } from "@/hooks/useFieldSave";
import { ASKS_NOTHING, draftResponse, type FormDraft } from "@/lib/forms";
import { queryClient } from "@/lib/queryClient";
import type { MutationOpts } from "@/types/mutation";
import type { PickerForm } from "@/ui/layouts/LayoutOutline";
import { collator } from "@/ui/lib/intl";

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
  compose(
    formChanged(formId),
    { communityPrefix: [RESPONSES_PATH] },
    q.relationships(),
    // A task a form holds back counts its responses.
    q.allTasks()
  );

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

/** The community's own forms, live and by name: what an initiative's join
 *  form and the community's entry form are picked from. As many as the list
 *  sends at once, which is every one a community keeps. */
export const useCommunityForms = (enabled = true) =>
  useFormsList({ scope: "community", page_size: 500 }, { enabled });

/** The forms a page of `initiativeId`'s items can ask about an item, by name:
 *  the initiative's own and the community's, as many as the reader opens. */
export const useFormsToAsk = (initiativeId: number | null | undefined): PickerForm[] => {
  const { i18n } = useTranslation();
  const own = useFormsList(
    { initiative_id: initiativeId, page_size: 500 },
    { enabled: initiativeId != null }
  ).data;
  const community = useCommunityForms().data;
  return useMemo(() => {
    const byName = collator(i18n.language).compare;
    return [...(own?.items ?? []), ...(community?.items ?? [])]
      .map(({ id, name }) => ({ id, name }))
      .sort((a, b) => byName(a.name, b.name));
  }, [own, community, i18n.language]);
};

/** The community's entry form, and what the reader owes it. */
export const useEntryForm = (communityId: number, enabled = true) =>
  useQuery({ ...getReadEntryFormQueryOptions(communityId), enabled: enabled && communityId > 0 });

/** Read the entry form again: once it is answered, nothing more is owed. */
export const refreshEntryForm = (communityId: number) =>
  queryClient.invalidateQueries({ queryKey: getReadEntryFormQueryKey(communityId) });

/** Set the community's entry form, or clear it, and a newcomer's hours. */
export const useSetEntryForm = (
  communityId: number,
  options?: MutationOpts<EntryFormRead, EntryFormUpdate>
) => {
  const client = useQueryClient();
  return useApiMutation<EntryFormRead, EntryFormUpdate>(
    {
      mutationFn: (data) => setEntryForm(communityId, data),
      invalidate: (read) => client.setQueryData(getReadEntryFormQueryKey(communityId), read),
      errorKey: "forms:entry.error",
    },
    options
  );
};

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
      itself: q.formResponse,
    };
    responseSaves.set(formId, kind);
  }
  return kind;
};

/** Send the answers given while an item was added, each as a submitted
 *  response about it, or the reader's saved draft finished, once it is made. A form in `sent` is not sent again, so
 *  Add pressed again after one failed finishes the rest. */
export const useSendFormDrafts = (communityId: number) =>
  useApiMutation<
    void,
    { drafts: ReadonlyMap<number, FormDraft>; subject: FormSubject; sent: Set<number> }
  >({
    mutationFn: async ({ drafts, subject, sent }) => {
      for (const [formId, draft] of drafts) {
        if (draft === ASKS_NOTHING || sent.has(formId)) continue;
        const write = draftResponse(draft, subject);
        await (draft.saved
          ? updateFormResponse(communityId, draft.saved.id, write)
          : createFormResponse(communityId, formId, write));
        sent.add(formId);
      }
    },
    invalidate: (_done, { drafts }) => invalidate(...[...drafts.keys()].map(responseChanged)),
    errorKey: "forms:fill.error",
  });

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
