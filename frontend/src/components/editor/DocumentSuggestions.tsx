/**
 * A document's suggestions in its margin, with what its editors say about
 * each, and their comments on its words: comments said to the document's
 * editors, each naming the suggestion or the marked words it is about, read
 * in one list for the document and kept apart from its thread. A reader sees
 * the suggestions' cards without them, and no comment on words.
 */

import { useLexicalEditable } from "@lexical/react/useLexicalEditable";
import { useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { CommentAudience, type CommentRead } from "@/api/generated/initiativeAPI.schemas";
import { CommentContent } from "@/components/comments/CommentContent";
import { CommentInput } from "@/components/comments/CommentInput";
import { CommentThread } from "@/components/comments/CommentThread";
import { ProfileAvatar } from "@/components/user/ProfileAvatar";
import { UserHoverLink } from "@/components/user/UserHoverLink";
import { useAuth } from "@/hooks/useAuth";
import {
  type CommentThreadParams,
  useComments,
  useCommentsCache,
  useCreateComment,
  useDeleteComment,
  useUpdateComment,
} from "@/hooks/useComments";
import { useMentionedPerson } from "@/hooks/useMentionedPeople";
import { getErrorMessage } from "@/lib/errorMessage";
import { referenceRef } from "@/lib/smartChips";
import { getUserDisplayName } from "@/lib/userDisplay";
import { SuggestionMargin } from "@/ui/editor/suggestions/suggestion-margin";
import type { WordComment } from "@/ui/editor/suggestions/suggestions-extension";

/** The most of the words a comment keeps: `QUOTE_LENGTH` on the server. */
const QUOTE_LENGTH = 2000;

const byTime = (a: CommentRead, b: CommentRead) =>
  a.created_at === b.created_at ? a.id - b.id : a.created_at < b.created_at ? -1 : 1;

/** Who made a suggestion, drawn as a comment draws its author. */
function Suggester({ id }: { id: number }) {
  const { t } = useTranslation("common");
  const { person, ready } = useMentionedPerson(id);
  return (
    <span className="flex min-w-0 items-center gap-2">
      <ProfileAvatar
        user={person ?? { id }}
        decorations={person?.profile_decorations}
        className="size-6"
      />
      <UserHoverLink user={person} className="truncate font-medium text-foreground">
        {person ? getUserDisplayName(person) : ready ? t("formerMember") : "…"}
      </UserHoverLink>
    </span>
  );
}

/** What the editors said about one suggestion, or on one run of words,
 *  oldest first, and a box to say more while it is the one picked and the
 *  document can be written in. Until it is picked it shows how it starts and
 *  how much more there is, so the margin's cards stay short enough to sit by
 *  their words. `words` are what a comment's first words are said on. */
function SuggestionConversation({
  params,
  id,
  comments,
  open,
  writes,
  words,
  initiativeId,
}: {
  params: CommentThreadParams;
  id: string;
  comments: CommentRead[];
  open: boolean;
  writes: boolean;
  words?: string;
  initiativeId: number;
}) {
  const { t } = useTranslation("comments");
  const { user } = useAuth();
  const [content, setContent] = useState("");
  const [error, setError] = useState<string | null>(null);
  const cache = useCommentsCache(params);
  const subject = referenceRef(params.subject_type, params.subject_id);
  const create = useCreateComment({
    onSuccess: (comment) => {
      setContent("");
      setError(null);
      cache.putComment(comment);
    },
    onError: (err) => setError(getErrorMessage(err, "comments:createError")),
  });
  const remove = useDeleteComment();
  const update = useUpdateComment({ onSuccess: cache.putComment });
  const [first, ...rest] = comments;
  if (!open) {
    return first ? (
      <div className="flex flex-col gap-1">
        {first.imported_author_name ? (
          <span className="truncate font-medium text-foreground">{first.imported_author_name}</span>
        ) : first.created_by === null ? null : (
          <Suggester id={first.created_by} />
        )}
        {first.imported_from ? (
          <span className="truncate text-muted-foreground text-xs">
            {t("importedFrom", { file: first.imported_from })}
          </span>
        ) : null}
        <div className="line-clamp-2 text-muted-foreground">
          <CommentContent content={first.content} disableLinks />
        </div>
        {rest.length > 0 ? (
          <span className="text-muted-foreground text-xs">
            {t("replyCount", { count: rest.length })}
          </span>
        ) : null}
      </div>
    ) : null;
  }
  return (
    <div className="flex flex-col gap-2">
      {comments.map((comment) => (
        <CommentThread
          key={comment.id}
          comment={{ ...comment, replies: [] }}
          depth={0}
          onReply={() => {}}
          onDelete={(id) => remove.mutate(id)}
          onEdit={async (id, edited) => {
            const words = edited.trim();
            if (!words) return false;
            await update.mutateAsync({ commentId: id, data: { content: words } });
            return true;
          }}
          currentUserId={user?.id}
          initiativeId={initiativeId}
          subject={subject}
          canReply={false}
        />
      ))}
      {writes ? (
        <CommentInput
          compact
          autoFocus={words !== undefined}
          value={content}
          onChange={setContent}
          onSubmit={(said) => {
            const normalized = said.trim();
            if (!normalized) return;
            // One conversation a suggestion or a run of words: the first
            // word starts it, and the rest answer it, so whoever started it
            // hears back.
            create.mutate({
              content: normalized,
              subject_type: params.subject_type,
              subject_id: params.subject_id,
              audience: CommentAudience.editors,
              suggestion_id: id,
              // A deleted comment takes no answer: the next one that stands.
              parent_comment_id: comments.find((comment) => comment.removed === null)?.id,
              quote: first ? undefined : words?.slice(0, QUOTE_LENGTH),
            });
          }}
          placeholder={t(comments.length > 0 ? "replyPlaceholder" : "placeholder")}
          isSubmitting={create.isPending}
          initiativeId={initiativeId}
          subject={subject}
          error={error}
          onClearError={() => setError(null)}
        />
      ) : null}
    </div>
  );
}

/**
 * The margin of a document or wiki page's editor: its suggestions, each with
 * its conversation. Rendered inside the editor, beside its text.
 */
export function DocumentSuggestions({
  subjectType,
  subjectId,
  initiativeId,
  row,
  readOnly,
}: {
  subjectType: string;
  subjectId: number;
  initiativeId: number;
  /** The row the text and the margin share. */
  row: HTMLElement | null;
  /** A reader's page: only its editors read what is said about its
   *  suggestions. */
  readOnly: boolean;
}) {
  // Read in Viewing too; answered only where the document can be written in.
  const editable = useLexicalEditable();
  const params = useMemo<CommentThreadParams>(
    () => ({
      subject_type: subjectType,
      subject_id: subjectId,
      audience: CommentAudience.editors,
    }),
    [subjectType, subjectId]
  );
  const comments = useComments(params, { enabled: !readOnly });
  // Every conversation, however many: a card shows all that was said on it.
  const { hasNextPage, isFetchingNextPage, fetchNextPage } = comments;
  useEffect(() => {
    if (hasNextPage && !isFetchingNextPage) void fetchNextPage();
  }, [hasNextPage, isFetchingNextPage, fetchNextPage]);
  const bySuggestion = useMemo(() => {
    const grouped = new Map<string, CommentRead[]>();
    for (const comment of [...(comments.data ?? [])].sort(byTime)) {
      if (!comment.suggestion_id) continue;
      grouped.set(comment.suggestion_id, [...(grouped.get(comment.suggestion_id) ?? []), comment]);
    }
    return grouped;
  }, [comments.data]);
  // The conversations on words: the ones whose first comment quotes them.
  const heads = useMemo(() => {
    const found = new Map<string, CommentRead>();
    for (const [id, [first]] of bySuggestion) {
      if (typeof first?.quote === "string") found.set(id, first);
    }
    return found;
  }, [bySuggestion]);
  const wordComments = useMemo(
    () =>
      new Map<string, WordComment>(
        [...heads].map(([id, head]) => [
          id,
          {
            quote: head.quote ?? "",
            resolved: head.resolved_at !== null,
            // A deleted first comment is out of its editors' reach.
            settles: head.removed === null,
          },
        ])
      ),
    [heads]
  );
  const cache = useCommentsCache(params);
  const resolve = useUpdateComment({ onSuccess: cache.putComment });
  return (
    <SuggestionMargin
      row={row}
      person={(id) => <Suggester id={id} />}
      wordComments={wordComments}
      onResolve={(id, resolved) => {
        const head = heads.get(id);
        if (head) resolve.mutate({ commentId: head.id, data: { resolved } });
      }}
      conversation={
        readOnly
          ? undefined
          : (id, open, words) => (
              <SuggestionConversation
                params={params}
                id={id}
                comments={bySuggestion.get(id) ?? []}
                open={open}
                writes={open && editable}
                words={words}
                initiativeId={initiativeId}
              />
            )
      }
    />
  );
}
