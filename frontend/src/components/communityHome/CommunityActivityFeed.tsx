/**
 * What people and plug-ins changed lately in the community, under a heading for
 * each day, newest day first, ten items to a page. It fills the tray under the
 * front page's rail, one view per circle.
 *
 * The endpoint returns only what the reader can open, in order, so nothing is
 * filtered or sorted here. An entry the reader has not seen since their last
 * visit is marked as new.
 */

import { Activity, ChevronLeft, ChevronRight } from "lucide-react";
import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import type { ActivityEntry, FeedView } from "@/api/generated/initiativeAPI.schemas";
import { CommentReferences } from "@/components/comments/CommentReferences";
import { useActivityFeed } from "@/hooks/useActivity";
import type { ActivityScope } from "@/lib/recentRoute";
import { Button } from "@/ui/button";
import { Card } from "@/ui/card";
import { formatDayHeading, localDayKey } from "@/ui/lib/formatDate";
import { browserTimezone } from "@/ui/lib/timezones";
import { cn } from "@/ui/lib/utils";
import { Skeleton } from "@/ui/skeleton";
import { StatusMessage } from "@/ui/status-message";

import { ActivityCard, ActorPicture } from "./ActivityCard";

/** A card's shape while the first page arrives. */
export const FeedCardSkeleton = () => (
  <Card className="space-y-3 p-4">
    <div className="flex items-center gap-3">
      <Skeleton className="size-9 rounded-full" />
      <div className="flex-1 space-y-1">
        <Skeleton className="h-4 w-1/2" />
        <Skeleton className="h-3 w-1/4" />
      </div>
    </div>
    <Skeleton className="h-16 w-full rounded-lg" />
  </Card>
);

/** The entries under the day each last changed on, in the order they come. */
const byDay = (entries: ActivityEntry[]) => {
  const days = new Map<string, ActivityEntry[]>();
  for (const entry of entries) {
    const day = localDayKey(entry.latest);
    days.set(day, [...(days.get(day) ?? []), entry]);
  }
  return [...days];
};

interface CommunityActivityFeedProps {
  view: FeedView;
  /** When the reader was last here, as an ISO time; nothing is new without one. */
  lastVisit: string | null;
  /** The one tool or initiative to show, for a feed beside it. */
  scope?: ActivityScope | null;
  /** In a narrow place (a side panel, a widget): whoever did something is
   *  pictured on the card rather than beside it. */
  compact?: boolean;
}

/** Another view or place is a feed of its own, from its first page. */
export const CommunityActivityFeed = (props: CommunityActivityFeedProps) => (
  <Feed key={JSON.stringify([props.view, props.scope])} {...props} />
);

const Feed = ({ view, lastVisit, scope, compact = false }: CommunityActivityFeedProps) => {
  const { t } = useTranslation(["communityHome", "common", "ui"]);
  const heading = (day: string) => formatDayHeading(day, (key) => t(key as never));
  const [page, setPage] = useState(1);
  const top = useRef<HTMLDivElement>(null);
  const feed = useActivityFeed({
    view,
    initiative_id: scope?.initiativeId,
    tool: scope?.tool,
    tool_id: scope?.toolId,
    tz: browserTimezone(),
    page,
  });
  const turn = (to: number) => {
    setPage(to);
    top.current?.scrollIntoView?.({ block: "start" });
  };
  const since = lastVisit ? Date.parse(lastVisit) : null;

  if (feed.isLoading) {
    return (
      <div className="space-y-3">
        {Array.from({ length: 3 }).map((_, i) => (
          // biome-ignore lint/suspicious/noArrayIndexKey: a fixed list of skeletons has no id to key from
          <FeedCardSkeleton key={i} />
        ))}
      </div>
    );
  }
  const entries = feed.data?.items ?? [];
  const pager =
    page > 1 || feed.data?.has_next ? (
      <nav className="flex justify-end gap-2" aria-label={t("feed.pages")}>
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={page === 1 || feed.isPlaceholderData}
          onClick={() => turn(page - 1)}
        >
          <ChevronLeft />
          {t("common:previous")}
        </Button>
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={!feed.data?.has_next || feed.isPlaceholderData}
          onClick={() => turn(page + 1)}
        >
          {t("common:next")}
          <ChevronRight />
        </Button>
      </nav>
    ) : null;

  return (
    <div ref={top} className="scroll-mt-20 space-y-4">
      {feed.isError && !feed.data ? (
        <StatusMessage onRetry={feed.refetch} />
      ) : entries.length === 0 ? (
        <div className="flex h-50 flex-col items-center justify-center gap-2 text-muted-foreground text-sm">
          <Activity className="h-8 w-8 opacity-50" aria-hidden="true" />
          <span>{t(`feed.empty.${view}`)}</span>
        </div>
      ) : (
        <CommentReferences contents={entries.flatMap((entry) => entry.comment?.content ?? [])}>
          {byDay(entries).map(([day, changed]) => (
            <section key={day} aria-label={heading(day)}>
              <h2 className="mb-2 font-semibold text-sm">{heading(day)}</h2>
              <ul>
                {changed.map((entry, index) => (
                  <li
                    key={`${entry.entity_type}:${entry.entity_id}`}
                    className="flex gap-3 pb-2 last:pb-0"
                  >
                    <div
                      className={cn(
                        "shrink-0 flex-col items-center gap-1.5 pt-1",
                        compact ? "hidden" : "hidden sm:flex"
                      )}
                    >
                      <ActorPicture entry={entry} className="size-9" />
                      {index < changed.length - 1 ? (
                        <span className="flex-1 border-l-2 border-dashed" aria-hidden="true" />
                      ) : null}
                    </div>
                    <div className="min-w-0 flex-1">
                      <ActivityCard
                        entry={entry}
                        isNew={since !== null && Date.parse(entry.latest) > since}
                        picture={
                          <ActorPicture
                            entry={entry}
                            className={cn("size-5", !compact && "sm:hidden")}
                          />
                        }
                      />
                    </div>
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </CommentReferences>
      )}
      {pager}
    </div>
  );
};
