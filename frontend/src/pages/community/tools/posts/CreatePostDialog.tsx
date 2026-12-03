import type { SerializedEditorState } from "lexical";
import { Vote } from "lucide-react";
import { lazy, Suspense, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  ContentKind,
  type PostRead,
  type ResourceGrantSchema,
  Tool,
} from "@/api/generated/initiativeAPI.schemas";
import { CreateAccessSection } from "@/components/access/CreateAccessSection";
import { DEFAULT_GRANTS } from "@/components/access/grants";
import {
  EMPTY_REQUIRED,
  missingIn,
  RequiredValues,
  useRequiredKeys,
  valuesOf,
} from "@/components/layouts/RequiredValues";
import {
  emptyPollDraft,
  isPollDraftValid,
  type PollDraft,
  PollEditor,
  pollDraftToWrite,
} from "@/components/tools/posts/PollEditor";
import { useAddWithForms } from "@/hooks/useForms";
import { useCreatePost } from "@/hooks/usePosts";
import { useProperties } from "@/hooks/useProperties";
import { sharedTarget } from "@/hooks/useToolLayouts";
import { MAX_POST_TEXT_CHARS } from "@/lib/posts";
import type { DialogProps } from "@/types/dialog";
import { Button } from "@/ui/button";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import { DateTimePicker } from "@/ui/date-time-picker";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/ui/dialog";
import { Field } from "@/ui/field";
import { host } from "@/ui/host";
import { Input } from "@/ui/input";
import { Label } from "@/ui/label";
import { fromLocalDateTimeInput } from "@/ui/lib/formatDate";
import { Skeleton } from "@/ui/skeleton";

const Editor = lazy(() =>
  import("@/components/editor/editor").then((m) => ({ default: m.Editor }))
);

type CreatePostDialogProps = DialogProps & {
  initiativeId: number;
  onSuccess?: (post: PostRead) => void;
};

/**
 * Writing a notice.
 *
 * Deliberately not the shared `CreateToolDialog`: every other tool is created
 * by naming an empty container, but a post IS its content — there is nothing
 * to create before it is written. So the body is here, in the full editor,
 * rather than on a page you reach afterwards.
 */
export const CreatePostDialog = ({
  open,
  onOpenChange,
  initiativeId,
  onSuccess,
}: CreatePostDialogProps) => (
  <Dialog open={open} onOpenChange={onOpenChange}>
    <DialogContent className="sm:max-w-2xl">
      <Writing
        initiativeId={initiativeId}
        onPosted={(post) => {
          onOpenChange(false);
          onSuccess?.(post);
        }}
      />
    </DialogContent>
  </Dialog>
);

// Drawn only while the dialog is open, so each opening starts blank.
const Writing = ({
  initiativeId,
  onPosted,
}: {
  initiativeId: number;
  onPosted: (post: PostRead) => void;
}) => {
  const { t } = useTranslation(["posts", "common", "access", "layouts"]);
  const [name, setName] = useState("");
  const [body, setBody] = useState<SerializedEditorState | null>(null);
  const [grants, setGrants] = useState<ResourceGrantSchema[]>([...DEFAULT_GRANTS]);
  // Empty means "post it now", which is what most notices are. A value here
  // holds the notice back: nobody sees it and nobody is told until then.
  const [scheduledFor, setScheduledFor] = useState("");
  // Null means the notice asks nothing, which is what most notices do. The
  // section below is opened by a button rather than always shown, so the
  // common case is not a form somebody has to scroll past.
  const [poll, setPoll] = useState<PollDraft | null>(null);
  // What the initiative's posts page requires of a notice, asked for here
  // because nothing else in this form sets it.
  const required = useRequiredKeys(sharedTarget(Tool.post, initiativeId), "post");
  const definitions = useProperties({ initiativeId }).data;
  const [values, setValues] = useState(EMPTY_REQUIRED);
  const missing = missingIn(required.keys, values, definitions);

  const create = useCreatePost();
  // The forms its page requires are answered about it once it is made. One
  // that fails is said, and the dialog stays open with everything in it:
  // posting again finishes the notice already made.
  const { add: addWithForms, made } = useAddWithForms<PostRead>();
  // Once it is made only its forms are left to answer: what it says is as
  // it was posted.
  const locked = made !== null;
  const [posting, setPosting] = useState(false);
  const post = async () => {
    setPosting(true);
    try {
      onPosted(
        await addWithForms(
          () =>
            create.mutateAsync({
              name: name.trim(),
              initiative_id: initiativeId,
              body: { ...body },
              grants,
              scheduled_for: fromLocalDateTimeInput(scheduledFor),
              poll: poll ? pollDraftToWrite(poll) : null,
              tag_ids: values.tags.map((tag) => tag.id),
              properties: valuesOf(values),
            }),
          values.forms,
          (made) => ({ kind: ContentKind.post, id: made.id })
        )
      );
    } catch {
      // What failed has said so.
    } finally {
      setPosting(false);
    }
  };

  // A half-written poll blocks the post rather than being quietly dropped:
  // somebody who started one meant to ask something.
  const canSubmit =
    name.trim().length > 0 &&
    (poll === null || isPollDraftValid(poll)) &&
    !required.isLoading &&
    missing.length === 0;

  // A composer full of links, mentions and chips is a composer full of things
  // that navigate, and navigating away closes the dialog with the whole
  // unwritten post inside it. Ask first — but only while there is something to
  // lose, and never once the post has been created.
  const isDirty =
    !posting && (name.trim().length > 0 || body !== null || scheduledFor !== "" || poll !== null);
  const blocker = host.useBlocker(() => isDirty);

  return (
    <>
      <DialogHeader>
        <DialogTitle>{t("createPost")}</DialogTitle>
        <DialogDescription>{t("noPostsDescription")}</DialogDescription>
      </DialogHeader>

      <div className="space-y-4">
        <fieldset className="space-y-4" disabled={locked}>
          <Field label={t("name")}>
            <Input
              value={name}
              onChange={(event) => setName(event.target.value)}
              placeholder={t("namePlaceholder")}
              maxLength={255}
            />
          </Field>

          <div className="space-y-2">
            <Label htmlFor="create-post-body">{t("body")}</Label>
            {/* `bg-card`, like the board: what you are writing should look
                like what you are about to post. */}
            <div id="create-post-body" className="rounded-md border bg-card">
              <Suspense fallback={<Skeleton className="h-40 w-full" />}>
                <Editor
                  onSerializedChange={setBody}
                  initiativeId={initiativeId}
                  supportsEntityMentions
                  variant="post"
                  maxLength={MAX_POST_TEXT_CHARS}
                  readOnly={locked}
                />
              </Suspense>
            </div>
          </div>
        </fieldset>

        <RequiredValues
          keys={required.keys}
          definitions={definitions ?? []}
          draft={values}
          onChange={setValues}
          initiativeId={initiativeId}
          idPrefix="create-post"
          locked={locked}
        />

        <fieldset className="space-y-4" disabled={locked}>
          <div className="space-y-2">
            {poll === null ? (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => setPoll(emptyPollDraft())}
              >
                <Vote className="size-4" aria-hidden />
                {t("poll.add")}
              </Button>
            ) : (
              <PollEditor
                idPrefix="create-post-poll"
                value={poll}
                onChange={setPoll}
                onRemove={() => setPoll(null)}
              />
            )}
          </div>

          <Field label={t("schedule.label")} hint={t("schedule.hint")}>
            <DateTimePicker
              includeTime
              value={scheduledFor}
              placeholder={t("schedule.placeholder")}
              onChange={setScheduledFor}
            />
          </Field>

          <CreateAccessSection initiativeId={initiativeId} grants={grants} onChange={setGrants} />
        </fieldset>
      </div>

      <DialogFooter
        className="items-center"
        submitLabel={scheduledFor ? t("schedule.submit") : t("createPost")}
        pendingLabel={t("creating")}
        pending={posting}
        disabled={!canSubmit}
        onSubmit={() => void post()}
      >
        {missing.length > 0 ? (
          <p className="text-muted-foreground text-xs">{t("layouts:required.toAdd")}</p>
        ) : null}
      </DialogFooter>

      <ConfirmDialog
        open={blocker.blocked}
        onOpenChange={(next) => {
          if (!next) blocker.reset();
        }}
        title={t("unsaved.title")}
        description={t("unsaved.body")}
        confirmLabel={t("unsaved.leave")}
        cancelLabel={t("unsaved.stay")}
        onConfirm={() => blocker.proceed()}
        destructive
      />
    </>
  );
};
