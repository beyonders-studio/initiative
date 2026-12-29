import { useNavigate, useSearch } from "@tanstack/react-router";
import { useRef } from "react";
import { useTranslation } from "react-i18next";

import {
  type CalendarEventRead,
  ContentKind,
  ItemMode,
  SearchEntityType,
  Tool,
} from "@/api/generated/initiativeAPI.schemas";
import { SendButton } from "@/components/access/SendTo";
import { ModerationMenu } from "@/components/moderation/ModerationMenu";
import { ReportButton } from "@/components/moderation/ReportButton";
import { useScopePrompt } from "@/components/recurrence/OccurrenceScopeDialog";
import { useVersionHistoryMenu } from "@/components/tools/history/VersionHistory";
import { SubscribeButton } from "@/components/tools/SubscribeButton";
import { ToolAccessStatus } from "@/components/tools/ToolAccessStatus";
import { ToolBreadcrumb } from "@/components/tools/ToolBreadcrumb";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { eventSaves, useCalendarEvent } from "@/hooks/useCalendarEvents";
import { useCanonicalInitiativeId } from "@/hooks/useCanonicalInitiativeId";
import { useFieldRestore } from "@/hooks/useHistory";
import { useInitiative } from "@/hooks/useInitiatives";
import { useReadOnOpen } from "@/hooks/useNotifications";
import { useItemMode, useRecordOpen } from "@/hooks/usePersonalItems";
import { useRouteId } from "@/hooks/useRouteId";
import { sharedTarget, useToolLayouts } from "@/hooks/useToolLayouts";
import { useCommunityPath } from "@/lib/communityUrl";
import { EVENT_DETAIL } from "@/lib/layouts/eventLayout";
import { eventRoute, toolDetailRoute, toolListRoute } from "@/lib/tools";
import { ModeSwitch } from "@/ui/editor/suggestions/mode-switch";
import { DetailLayoutView } from "@/ui/layouts/DetailLayoutView";
import type { StoredRegions } from "@/ui/layouts/detailLayout";
import { detailLayoutOf } from "@/ui/layouts/layoutSet";
import { DetailPageSkeleton, SkeletonRegion } from "@/ui/page-skeletons";

import { EventPageMenu } from "./EventMenu";

/**
 * An event's detail: every field of it, each saved on its own where the reader
 * may change it, laid out as the task detail is. A repeating event opened at
 * one of its dates shows that date, and a change to it asks which dates it is
 * for.
 */
export function EventPage() {
  const { t } = useTranslation(["calendars", "common"]);
  const eventId = useRouteId("eventId");
  const calendarId = useRouteId("calendarId");
  // Opened from a calendar, a repeating event names the occurrence it was.
  const { occurrence: occurrenceParam } = useSearch({ strict: false }) as { occurrence?: string };
  const occurrence =
    occurrenceParam && !Number.isNaN(Date.parse(occurrenceParam)) ? occurrenceParam : undefined;
  const navigate = useNavigate();
  const gp = useCommunityPath();
  const activeCommunityId = useActiveCommunityId();

  const eventQuery = useCalendarEvent(eventId, undefined, occurrence);
  const event = eventQuery.data;
  useReadOnOpen("calendar_event", event?.id);
  useRecordOpen("calendar_event", event?.id);
  // The path supplies the initiative while this loads; the entity is the
  // authority once it arrives, and a URL naming a different one is corrected.
  const initiativeId = useCanonicalInitiativeId(event?.initiative_id);
  const leaveTo = gp(
    calendarId == null
      ? toolListRoute(Tool.calendar, initiativeId)
      : toolDetailRoute(Tool.calendar, initiativeId, calendarId)
  );

  // Set when the page is left on purpose, so an open draft does not hold it.
  const leaving = useRef(false);
  const leave = (to: string) => {
    leaving.current = true;
    void navigate({ to });
  };
  const toEvent = (moved: Pick<CalendarEventRead, "id" | "calendar_id">) =>
    leave(gp(eventRoute(initiativeId, moved.calendar_id, moved.id)));

  // A repeating event's occurrence, or one with a row of its own: a change
  // asks which occurrences it is for.
  const scopePrompt = useScopePrompt();

  // An event takes its level from its calendar; changing and deleting both ask
  // for write on it.
  const canWrite = Boolean(event?.can.edit);
  const itemMode = useItemMode(ContentKind.calendar_event, eventId ?? 0, canWrite, {
    communityId: event?.community_id,
  });
  // Moderation is of initiative content, so an event on a community-level
  // calendar has no moderators to offer it to.
  const initiativeQuery = useInitiative(event?.initiative_id ?? null);
  const canModerate = event?.initiative_id != null && Boolean(initiativeQuery.data?.can.moderate);
  // The initiative's calendars share one event detail; an event on a
  // community-level calendar draws the shipped one.
  const layoutsQuery = useToolLayouts(
    event?.initiative_id != null ? sharedTarget(Tool.calendar, event.initiative_id) : null
  );
  const restore = useFieldRestore(eventSaves(occurrence), eventId ?? 0);
  const history = useVersionHistoryMenu({
    kind: ContentKind.calendar_event,
    item: event ?? { id: eventId ?? 0 },
    canEdit: canWrite,
    initiativeId: event?.initiative_id ?? null,
    save: restore,
  });

  if (eventQuery.isLoading || layoutsQuery.isLoading || !itemMode.ready) {
    return (
      <SkeletonRegion>
        <DetailPageSkeleton actions={2} />
      </SkeletonRegion>
    );
  }

  if (eventId === null || eventQuery.isError || !event) {
    return (
      <ToolAccessStatus
        error={eventQuery.error}
        keys="calendars:"
        backTo={leaveTo}
        backLabel={t("backToEvents")}
        entity={eventId === null ? undefined : { kind: "calendar_event", id: eventId }}
      />
    );
  }

  // The occurrence is the series at that start, with the series' length.
  const shownStart = event.recurrence && occurrence ? occurrence : event.start_at;
  const shownEnd = new Date(
    Date.parse(shownStart) + Date.parse(event.end_at) - Date.parse(event.start_at)
  ).toISOString();
  // The occurrence a change here is about, by its start in the series.
  const occurrenceStart = event.original_start ?? shownStart;

  const actions = (
    <div className="flex items-center gap-1">
      {canWrite ? <ModeSwitch mode={itemMode.mode} onChange={itemMode.set} /> : null}
      <SubscribeButton
        kind={ContentKind.calendar_event}
        entityId={event.id}
        communityId={event.community_id}
      />
      {/* Sent within the community the page is in, so only an event of it. */}
      {event.community_id === activeCommunityId ? (
        <SendButton kind={ContentKind.calendar_event} entityId={event.id} />
      ) : null}
      <ReportButton
        targetType={SearchEntityType.calendar_event}
        targetId={event.id}
        authorId={event.created_by}
      />
      <ModerationMenu
        targetType={SearchEntityType.calendar_event}
        targetId={event.id}
        canModerate={canModerate}
        communityId={event.community_id}
        onGone={() => leave(leaveTo)}
      />
      <EventPageMenu
        event={event}
        occurrence={occurrence}
        history={history.item}
        leave={(to) => leave(gp(to))}
        onDeleted={() => leave(leaveTo)}
      />
    </div>
  );

  return (
    <div className="space-y-6">
      <ToolBreadcrumb tool={Tool.calendar} initiativeId={initiativeId} trail={[]} />
      <DetailLayoutView
        detail={EVENT_DETAIL}
        item={event}
        layout={detailLayoutOf(layoutsQuery.data, "calendar_event") as StoredRegions | null}
        context={{
          readOnly: !canWrite || itemMode.mode === ItemMode.viewing,
          initiativeId,
          occurrence,
          occurrenceStart,
          shownStart,
          shownEnd,
          askScope: (action) => scopePrompt.ask(action),
          onMoved: toEvent,
          onShifted: (start) =>
            void navigate({
              to: gp(eventRoute(initiativeId, event.calendar_id, event.id)),
              search: { occurrence: start },
              replace: true,
            }),
          leaving,
          actions,
        }}
      />
      {history.sheet}
      {scopePrompt.dialog}
    </div>
  );
}
