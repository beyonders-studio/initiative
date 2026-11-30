/**
 * The forms tool's reads and writes beyond the standard ones: its versions,
 * the draft the builder saves, Publish, and the responses people give. Each
 * reads the route's community, as every tool's hooks do.
 */

import { type keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  createFormResponse,
  discardFormDraft,
  getListFormResponsesQueryOptions,
  getListFormVersionsQueryKey,
  getListFormVersionsQueryOptions,
  getReadEntryFormQueryKey,
  getReadEntryFormQueryOptions,
  getReadFormQueryKey,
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
  FormAnswersPer,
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
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useApiMutation, useCommunityMutation } from "@/hooks/useApiMutation";
import type { FieldSaveKind } from "@/hooks/useFieldSave";
import { ASKS_NOTHING, draftResponse, type FormDraft } from "@/lib/forms";
import type { MutationOpts } from "@/types/mutation";
import type { PickerForm } from "@/ui/layouts/LayoutOutline";
import { collator } from "@/ui/lib/intl";

// ── The standard seven ──────────────────────────────────────────────────────
// Built in `toolHooks.ts` from the generated client.

const forms = TOOL_HOOKS[Tool.form];

/** One form. `null` holds the read until the id is known. */
export const useForm = forms.useDetail;
export const useUpdateForm = forms.useUpdate;

/** What a change to one form makes stale: its own reads (its versions, its
 *  responses, its summary) and every list it is in. */
const formChanged = (formId: number) =>
  compose(q.toolSubtree(Tool.form, formId), q.toolLists(Tool.form));

/** What a response's change makes stale: its form's reads, every response
 *  read by its own id, and where it arrived, left, or was submitted or
 *  reopened (`counted`), what holds back on it. */
const responseChanged = (formId: number, counted: boolean) =>
  compose(formChanged(formId), q.formResponses(), ...(counted ? [q.formBlocks()] : []));

// ── Reads ────────────────────────────────────────────────────────────────────

/** One version's questions, as they were asked; the draft's for a writer. */
export const useFormVersion = (formId: number, versionId: number | null | undefined) =>
  useQuery({
    ...getReadFormVersionQueryOptions(useActiveCommunityId(), formId, versionId ?? 0),
    enabled: versionId != null && versionId > 0,
  });

/** Every published version, newest first, and the draft above them for a
 *  writer. */
export const useFormVersions = (formId: number) =>
  useQuery(getListFormVersionsQueryOptions(useActiveCommunityId(), formId));

/** One page of the responses the reader can read: everyone's for a writer,
 *  their own otherwise. */
export const useFormResponses = (
  formId: number,
  params: ListFormResponsesParams,
  options?: { enabled?: boolean; placeholderData?: typeof keepPreviousData }
) =>
  useQuery({
    ...getListFormResponsesQueryOptions(useActiveCommunityId(), formId, params),
    ...options,
  });

/** One response, with its answers. */
export const useFormResponse = (responseId: number | null) =>
  useQuery({
    ...getReadFormResponseQueryOptions(useActiveCommunityId(), responseId ?? 0),
    enabled: responseId !== null && responseId > 0,
  });

/**
 * The reader's own responses to `form`, newest first (about `subject` on a
 * form answered for each item, or about nothing without one; every one on a
 * form answered once per person), and the one that counts for them, read
 * whole: on a form answered once per person, the one the form says is theirs,
 * its newest whose version still counts; otherwise the newest of these whose
 * version still counts. A draft is theirs to finish, and a version before the
 * current one is theirs to show. Nothing is read while `form` is undefined.
 */
export const useMyFormResponse = (form: FormRead | undefined, subject?: FormSubject) => {
  const perPerson = form?.answers_per === FormAnswersPer.person;
  const about = perPerson ? undefined : subject;
  const list = useFormResponses(
    form?.id ?? 0,
    {
      mine: true,
      page_size: 50,
      ...(about ? { subject_kind: about.kind, subject_id: about.id } : {}),
    },
    { enabled: form !== undefined }
  );
  const mine = useMemo(
    () =>
      (list.data?.items ?? []).filter(
        (response) => perPerson || about !== undefined || response.subject == null
      ),
    [list.data, perPerson, about]
  );
  const theirs = perPerson
    ? (form?.my_response ?? null)
    : (mine.find((response) => response.counts !== false) ?? null);
  const listed = mine.find((response) => response.id === theirs?.id);
  // Read on its own only when the list does not hold it.
  const unlisted = useFormResponse(list.data && theirs && !listed ? theirs.id : null);
  return {
    mine,
    response: listed ?? (theirs ? (unlisted.data ?? null) : null),
    isLoading: list.isLoading || unlisted.isLoading,
  };
};

/** How a version was answered across its submitted responses; held while
 *  there is no version to ask about. */
export const useFormSummary = (formId: number, versionId: number | null) =>
  useQuery({
    ...getSummarizeFormQueryOptions(useActiveCommunityId(), formId, {
      version_id: versionId ?? undefined,
    }),
    enabled: versionId !== null,
  });

/** The community's own forms, live and by name: what an initiative's join
 *  form and the community's entry form are picked from. As many as the list
 *  sends at once, which is every one a community keeps. */
export const useCommunityForms = () => forms.useList({ scope: "community", page_size: 500 });

/** The forms a page of `initiativeId`'s items can ask about an item, by name:
 *  the initiative's own and the community's, as many as the reader opens. */
export const useFormsToAsk = (initiativeId: number | null | undefined): PickerForm[] => {
  const { i18n } = useTranslation();
  const own = forms.useList(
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
export const useEntryForm = () => useQuery(getReadEntryFormQueryOptions(useActiveCommunityId()));

/** Read the entry form again: once it is answered, nothing more is owed. */
export const refreshEntryForm = () => invalidate(q.entryForm());

/** Set the community's entry form, or clear it, and a newcomer's hours. */
export const useSetEntryForm = (options?: MutationOpts<EntryFormRead, EntryFormUpdate>) => {
  const communityId = useActiveCommunityId();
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

/**
 * Make an item, then answer about it the forms its page requires: each as a
 * submitted response, or the reader's saved draft of it finished. Called
 * again after either failed, it finishes what is left: the item made is not
 * made again, nor a form answered about it sent again. A failure is said,
 * and rejects.
 */
export const useAddWithForms = <R extends { id: number }>() => {
  const made = useRef<R | null>(null);
  // Shown once the item is made, so a dialog keeps its fields as they were
  // sent while only the forms are left to answer.
  const [madeItem, setMadeItem] = useState<R | null>(null);
  const sent = useRef(new Set<number>());
  const answer = useCommunityMutation<
    void,
    { drafts: ReadonlyMap<number, FormDraft>; subject: FormSubject }
  >({
    mutationFn: async (communityId, { drafts, subject }) => {
      for (const [formId, draft] of drafts) {
        if (draft === ASKS_NOTHING || sent.current.has(formId)) continue;
        const write = draftResponse(draft, subject);
        await (draft.saved
          ? updateFormResponse(communityId, draft.saved.id, write)
          : createFormResponse(communityId, formId, write));
        sent.current.add(formId);
      }
    },
    invalidate: (_done, { drafts }) =>
      invalidate(...[...drafts.keys()].map((formId) => responseChanged(formId, true))),
    errorKey: "forms:fill.error",
  });
  const add = async (
    make: () => Promise<R>,
    drafts: ReadonlyMap<number, FormDraft>,
    subjectOf: (item: R) => FormSubject
  ): Promise<R> => {
    if (made.current === null) {
      made.current = await make();
      setMadeItem(made.current);
    }
    if (drafts.size > 0) {
      await answer.mutateAsync({ drafts, subject: subjectOf(made.current) });
    }
    return made.current;
  };
  return { add, made: madeItem };
};

/** Answer the form's current version, as a draft or submitted. */
export const useCreateFormResponse = (
  formId: number,
  options?: MutationOpts<FormResponseRead, FormResponseWrite>
) =>
  useCommunityMutation<FormResponseRead, FormResponseWrite>(
    {
      mutationFn: (communityId, data) => createFormResponse(communityId, formId, data),
      invalidate: () => invalidate(responseChanged(formId, true)),
      errorKey: "forms:fill.error",
    },
    options
  );

/** Change one's own answers, or submit a draft. */
export const useUpdateFormResponse = (
  formId: number,
  options?: MutationOpts<FormResponseRead, { responseId: number; data: FormResponseWrite }>
) =>
  useCommunityMutation<FormResponseRead, { responseId: number; data: FormResponseWrite }>(
    {
      mutationFn: (communityId, { responseId, data }) =>
        updateFormResponse(communityId, responseId, data),
      invalidate: (_saved, { data }) => invalidate(responseChanged(formId, data.submit === true)),
      errorKey: "forms:fill.error",
    },
    options
  );

/** Send a submitted response back to its respondent as a draft. */
export const useReopenFormResponse = (
  formId: number,
  options?: MutationOpts<FormResponseRead, number>
) =>
  useCommunityMutation<FormResponseRead, number>(
    {
      mutationFn: (communityId, responseId) => reopenFormResponse(communityId, responseId),
      invalidate: () => invalidate(responseChanged(formId, true)),
      errorKey: "forms:response.reopenError",
    },
    options
  );

// ── The draft and its versions ───────────────────────────────────────────────

/**
 * Put the draft the server answered with where the builder reads it (none,
 * once it is thrown away), so the builder does not fall back to the version
 * it was copied from. Only a draft started or thrown away (the first save
 * after a Publish starts one) changes what anybody else reads: the versions
 * list shows it, and the form's lists carry it.
 */
const useSeedDraft = (formId: number) => {
  const communityId = useActiveCommunityId();
  const client = useQueryClient();
  return (draft: FormVersionRead | null) => {
    if (draft)
      client.setQueryData(getReadFormVersionQueryKey(communityId, formId, draft.id), draft);
    const draftId = draft?.id ?? null;
    const key = getReadFormQueryKey(communityId, formId);
    if (client.getQueryData<FormRead>(key)?.draft_version_id === draftId) return;
    client.setQueryData<FormRead>(key, (form) =>
      form ? { ...form, draft_version_id: draftId } : form
    );
    return Promise.all([
      client.invalidateQueries({ queryKey: getListFormVersionsQueryKey(communityId, formId) }),
      invalidate(q.toolLists(Tool.form)),
    ]);
  };
};

/** Save the whole draft, as the builder holds it. */
export const useSaveFormDraft = (
  formId: number,
  options?: MutationOpts<FormVersionRead, FormDraftUpdate>
) => {
  const seed = useSeedDraft(formId);
  return useCommunityMutation<FormVersionRead, FormDraftUpdate>(
    {
      mutationFn: (communityId, data) => saveFormDraft(communityId, formId, data),
      invalidate: seed,
      errorKey: "forms:builder.saveError",
    },
    options
  );
};

/** Start the draft from a published version: "Edit from this version". */
export const useStartFormDraft = (
  formId: number,
  options?: MutationOpts<FormVersionRead, number>
) => {
  const seed = useSeedDraft(formId);
  return useCommunityMutation<FormVersionRead, number>(
    {
      mutationFn: (communityId, fromVersionId) =>
        startFormDraft(communityId, formId, { from_version_id: fromVersionId }),
      invalidate: seed,
      errorKey: "forms:versions.editFromError",
    },
    options
  );
};

/** Throw the draft away; the current version is untouched. */
export const useDiscardFormDraft = (formId: number, options?: MutationOpts<void, void>) => {
  const seed = useSeedDraft(formId);
  return useCommunityMutation<void, void>(
    {
      mutationFn: (communityId) => discardFormDraft(communityId, formId),
      invalidate: () => seed(null),
      errorKey: "forms:builder.discardError",
    },
    options
  );
};

/** Number the draft and make it the version people fill in. */
export const usePublishForm = (
  formId: number,
  options?: MutationOpts<FormVersionRead, { ask_again: boolean }>
) =>
  useCommunityMutation<FormVersionRead, { ask_again: boolean }>(
    {
      mutationFn: (communityId, data) => publishForm(communityId, formId, data),
      // Asking again stops the earlier responses counting.
      invalidate: (_published, { ask_again }) => invalidate(responseChanged(formId, ask_again)),
      errorKey: "forms:publish.error",
    },
    options
  );
