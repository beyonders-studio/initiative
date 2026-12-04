import { useContext, useMemo } from "react";

import { HomeTileActions, HomeTileFold } from "@/components/home/HomeWidgetCard";
import { FocusSummary } from "@/components/tasks/FocusSummary";
import { useTaskColumnLimits } from "@/hooks/useColumnLimits";
import {
  FOCUS_PREFERENCES_KEY,
  normalizePreferences,
  useFocusSummary,
} from "@/hooks/useFocusSummary";
import { useMyTaskStatusChanges } from "@/hooks/useMyTaskStatusChanges";
import type { HomeWidgetOptions } from "@/lib/home/layout";

import type { HomeWidgetProps, PhoneWidgetQuery } from "./types";

/**
 * The focus card: what needs doing now, with today's wins kept in view.
 *
 * On the grid it fills its cell, which the reader sizes instead. Stacked on a
 * narrow screen it folds away like every other tile.
 */
export const FocusWidget = ({ stacked }: HomeWidgetProps) => {
  const focus = useFocusSummary();
  const status = useMyTaskStatusChanges();
  const { pinned, upcoming, completedToday } = focus;
  const tasks = useMemo(
    () => [...pinned, ...upcoming, ...completedToday],
    [pinned, upcoming, completedToday]
  );
  const columnLimits = useTaskColumnLimits(tasks);
  const actions = useContext(HomeTileActions);
  const fold = useContext(HomeTileFold);
  return (
    <FocusSummary
      actions={actions}
      fold={fold}
      fill={!stacked}
      focus={focus}
      activeCommunityId={null}
      changeTaskStatus={status.changeTaskStatus}
      isUpdatingTask={status.isUpdatingTask}
      columnLimits={columnLimits}
    />
  );
};

/** On a phone, the reader's horizons and pins, counted from the day it is asked. */
export const focusPhone = (
  _options: HomeWidgetOptions,
  preferences: Record<string, unknown>
): PhoneWidgetQuery => {
  const { horizons, pins } = normalizePreferences(preferences[FOCUS_PREFERENCES_KEY]);
  return {
    horizons: JSON.stringify(horizons),
    pins: pins.flatMap((pin) =>
      pin.community_id == null ? [] : [`${pin.community_id}:${pin.task_id}`]
    ),
  };
};
