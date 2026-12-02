/**
 * A document's suggestions in its margin, with what its editors say about
 * each: comments said to the document's editors, each naming the suggestion
 * it is about, read in one list for the document and kept apart from its
 * thread.
 */

import { useLexicalEditable } from "@lexical/react/useLexicalEditable";
import { useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { CommentAudience, type CommentRead } from "@/api/generated/initiativeAPI.schemas";
import { CommentInput } from "@/components/comments/CommentInput";
import { CommentThread } from "@/components/comments/CommentThread";
import { PersonName } from "@/components/tools/history/VersionChanges";
import { useAuth } from "@/hooks/useAuth";
import {
  type CommentThreadParams,
  useComments,
  useCommentsCache,
  useCreateComment,
  useDeleteComment,
  useUpdateComment,
} from "@/hooks/useComments";
import { getErrorMessage } from "@/lib/errorMessage";
import { referenceRef } from "@/lib/smartChips";
import type { SuggestionSummary } from "@/ui/editor/suggestions/suggestion";
import { SuggestionMargin } from "@/ui/editor/suggestions/suggestion-margin";

const byTime = (a: CommentRead, b: CommentRead) =>
  a.created_at === b.created_at ? a.id - b.id : a.created_at < b.created_at ? -1 : 1;

/** What the editors said about one suggestion, oldest first, and a box to say
 *  more while it is the one picked. */
function SuggestionConversation({
  params,
  suggestion,
  comments,
  open,
  initiativeId,
}: {
  params: CommentThreadParams;
  suggestion: SuggestionSummary;
  comments: CommentRead[];
  open: boolean;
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
      {open ? (
        <CommentInput
          compact
          value={content}
          onChange={setContent}
          onSubmit={(words) => {
            const normalized = words.trim();
            if (!normalized) return;
            // One conversation a suggestion: the first word starts it, and
            // the rest answer it, so whoever started it hears back.
            create.mutate({
              content: normalized,
              subject_type: params.subject_type,
              subject_id: params.subject_id,
              audience: CommentAudience.editors,
              suggestion_id: suggestion.id,
              parent_comment_id: comments[0]?.id,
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
}: {
  subjectType: string;
  subjectId: number;
  initiativeId: number;
}) {
  // Only its editors read what is said about its suggestions.
  const editable = useLexicalEditable();
  const params = useMemo<CommentThreadParams>(
    () => ({
      subject_type: subjectType,
      subject_id: subjectId,
      audience: CommentAudience.editors,
    }),
    [subjectType, subjectId]
  );
  const comments = useComments(params, { enabled: editable });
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
  return (
    <SuggestionMargin
      person={(id) => (
        <span className="truncate font-medium">
          <PersonName id={id} />
        </span>
      )}
      conversation={
        editable
          ? (suggestion, open) => (
              <SuggestionConversation
                params={params}
                suggestion={suggestion}
                comments={bySuggestion.get(suggestion.id) ?? []}
                open={open}
                initiativeId={initiativeId}
              />
            )
          : undefined
      }
    />
  );
}
