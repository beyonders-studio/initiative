import { Copy, Loader2, MoreHorizontal, Trash2, Unlink } from "lucide-react";
import { type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";

import { type CalendarEventSummary, ContentKind } from "@/api/generated/initiativeAPI.schemas";
import { isRepeating, occurrenceTarget } from "@/components/calendar/eventCalendarEntry";
import { useScopePrompt } from "@/components/recurrence/OccurrenceScopeDialog";
import {
  CopyLinkEntry,
  HistoryEntry,
  menuGroups,
  OpenEntries,
  SubscribeEntry,
  useSendEntry,
} from "@/components/tools/ItemMenuEntries";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import {
  useDeleteCalendarEvent,
  useDuplicateCalendarEvent,
  useOccurrenceAction,
} from "@/hooks/useCalendarEvents";
import { usePluginMenuActions } from "@/lib/layouts/plugins";
import { toast } from "@/lib/mascotToast";
import { eventRoute } from "@/lib/tools";
import { Button } from "@/ui/button";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import { ContextMenuContent } from "@/ui/context-menu";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/ui/dropdown-menu";

/** What the menu reads of an event: a calendar's or its page's. */
type MenuEvent = Pick<
  CalendarEventSummary,
  | "id"
  | "calendar_id"
  | "initiative_id"
  | "community_id"
  | "series_id"
  | "recurrence"
  | "original_start"
  | "start_at"
  | "can"
>;

export interface EventMenuOptions {
  /** The date it was opened at, for a repeating event. */
  occurrence?: string;
  /** Where it opens, community-relative, for a calendar's menu: Open leads
   *  there, and Version history opens the page with it showing. */
  to?: string;
  /** The page's own Version history (`useVersionHistoryMenu`'s `item`). */
  history?: ReactNode;
  /** Leaves for the event a duplicate or a detached date made, from its
   *  page. A calendar stays where it is and shows it. */
  leave?: (to: string) => void;
  onDeleted?: () => void;
}

/**
 * What can be done with an event, the same from the ⋯ on its page and from a
 * right click or a long press on it in a calendar: Duplicate, Detach the date
 * it was opened at, Version history and the plug-ins' actions; Subscribe,
 * Send and Copy link; and Delete, which for a repeating event asks which
 * dates.
 */
export const useEventMenu = (
  event: MenuEvent,
  { occurrence, to, history, leave, onDeleted }: EventMenuOptions = {}
): { items: ReactNode; dialogs: ReactNode; pending: boolean } => {
  const { t } = useTranslation(["calendars", "common"]);
  const activeCommunityId = useActiveCommunityId();
  const scopePrompt = useScopePrompt();
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const toEvent = (shown: Pick<CalendarEventSummary, "id" | "calendar_id">) =>
    leave?.(eventRoute(event.initiative_id, shown.calendar_id, shown.id));
  const remove = useDeleteCalendarEvent({
    onSuccess: () => {
      toast.success(t("eventDeleted"));
      onDeleted?.();
    },
  });
  const duplicate = useDuplicateCalendarEvent({
    onSuccess: (copy) => {
      toast.success(t("common:subToolDuplicate.done"));
      toEvent(copy);
    },
  });
  const detach = useOccurrenceAction(event.series_id ?? event.id, "detach", {
    onSuccess: (detached) => {
      toast.success(t("occurrence.detached"));
      toEvent(detached);
    },
  });
  const send = useSendEntry(ContentKind.calendar_event, event.id);
  const pluginActions = usePluginMenuActions("calendar_event", event.id, event.initiative_id);

  // An event takes its level from its calendar; changing and deleting both ask
  // for write on it.
  const canWrite = event.can.edit;
  const repeating = isRepeating(event);
  // The occurrence a change here is about, by its start in the series.
  const occurrenceStart =
    event.original_start ?? (event.recurrence && occurrence ? occurrence : event.start_at);

  // Opened at one date of a repeating event: that date alone, or the series.
  const handleDuplicate = async () => {
    const scope =
      event.recurrence && occurrence
        ? await scopePrompt.ask("duplicate", { scopes: ["this", "all"] })
        : "all";
    if (scope)
      duplicate.mutate({
        eventId: event.id,
        occurrence: scope === "this" ? occurrenceStart : undefined,
      });
  };
  const handleDelete = async () => {
    if (!repeating) {
      setConfirmingDelete(true);
      return;
    }
    const scope = await scopePrompt.ask("delete");
    if (scope) {
      remove.mutate({ eventId: event.id, ...occurrenceTarget(event, scope, occurrenceStart) });
    }
  };

  // Opened at one date of a repeating event, its page opens at that date.
  const search = occurrence ? { occurrence } : undefined;
  const items = menuGroups([
    to ? [<OpenEntries key="open" to={to} search={search} />] : [],
    [
      canWrite ? (
        <DropdownMenuItem
          key="duplicate"
          disabled={duplicate.isPending}
          onSelect={() => void handleDuplicate()}
        >
          <Copy />
          {t("common:subToolDuplicate.action")}
        </DropdownMenuItem>
      ) : null,
      canWrite && repeating ? (
        <DropdownMenuItem
          key="detach"
          disabled={detach.isPending}
          onSelect={() => detach.mutate(occurrenceStart)}
        >
          <Unlink />
          {t("occurrence.detach")}
        </DropdownMenuItem>
      ) : null,
      to && canWrite ? <HistoryEntry key="history" to={to} search={search} /> : history,
      ...pluginActions.items,
    ],
    [
      <SubscribeEntry
        key="subscribe"
        kind={ContentKind.calendar_event}
        id={event.id}
        communityId={event.community_id}
      />,
      // Sent within the community the page is in, so only an event of it.
      event.community_id === activeCommunityId ? send.item : null,
      <CopyLinkEntry key="link" kind={ContentKind.calendar_event} id={event.id} />,
    ],
    [
      canWrite ? (
        <DropdownMenuItem
          key="delete"
          className="text-destructive"
          disabled={remove.isPending}
          onSelect={() => void handleDelete()}
        >
          <Trash2 />
          {t("deleteEvent")}
        </DropdownMenuItem>
      ) : null,
    ],
  ]);

  const dialogs = (
    <>
      {pluginActions.dialog}
      {send.dialog}
      {scopePrompt.dialog}
      <ConfirmDialog
        open={confirmingDelete}
        onOpenChange={setConfirmingDelete}
        title={t("deleteEvent")}
        description={t("deleteEventConfirm")}
        confirmLabel={t("deleteEvent")}
        onConfirm={() => remove.mutate({ eventId: event.id })}
        isLoading={remove.isPending}
        destructive
      />
    </>
  );

  return { items, dialogs, pending: duplicate.isPending || detach.isPending };
};

/** An event's right-click menu on a calendar, for a {@link ContextMenuArea}. */
export const EventContextMenu = ({
  event,
  ...options
}: { event: MenuEvent } & EventMenuOptions) => {
  const { items, dialogs } = useEventMenu(event, options);
  return (
    <>
      <ContextMenuContent>{items}</ContextMenuContent>
      {dialogs}
    </>
  );
};

/** The ⋯ on an event's page: its calendar menu without Open, busy while a
 *  duplicate or a detached date is on its way. */
export const EventPageMenu = ({ event, ...options }: { event: MenuEvent } & EventMenuOptions) => {
  const { t } = useTranslation("common");
  const { items, dialogs, pending } = useEventMenu(event, options);
  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            type="button"
            variant="outline"
            size="icon"
            aria-label={t("toolbar.moreActions")}
            aria-busy={pending}
          >
            {pending ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <MoreHorizontal className="h-4 w-4" />
            )}
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end">{items}</DropdownMenuContent>
      </DropdownMenu>
      {dialogs}
    </>
  );
};
