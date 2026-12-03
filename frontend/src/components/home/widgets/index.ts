/**
 * Every home widget's component, by type. `lib/home/widgetTypes` lists the
 * types and their sizes; this says how each one is drawn, and the record's
 * type makes a missing one a compile error.
 */

import {
  Activity,
  Bookmark,
  CalendarClock,
  CalendarDays,
  Clock,
  Crosshair,
  Hand,
  History,
  Rocket,
  SquareCheckBig,
  Trophy,
  Users,
} from "lucide-react";

import type { HomeWidgetType } from "@/lib/home/widgetTypes";

import { ActivitySettings, ActivityWidget, activityPhone } from "./ActivityWidget";
import { BookmarksSettings, BookmarksWidget, bookmarksPhone } from "./BookmarksWidget";
import { CalendarWidget } from "./CalendarWidget";
import { ClockSettings, ClockWidget } from "./ClockWidget";
import { ComingUpSettings, ComingUpWidget, comingUpPhone } from "./ComingUpWidget";
import { CommunitiesWidget } from "./CommunitiesWidget";
import { FocusWidget, focusPhone } from "./FocusWidget";
import { GettingStartedWidget } from "./GettingStartedWidget";
import { GreetingSettings, GreetingWidget } from "./GreetingWidget";
import { ProgressWidget } from "./ProgressWidget";
import { RecentSettings, RecentWidget, recentPhone } from "./RecentWidget";
import { TasksSettings, TasksWidget, tasksPhone } from "./TasksWidget";
import type { HomeWidgetDefinition } from "./types";

export const HOME_WIDGETS: Record<HomeWidgetType, HomeWidgetDefinition> = {
  greeting: { icon: Hand, Component: GreetingWidget, Settings: GreetingSettings },
  gettingStarted: { icon: Rocket, Component: GettingStartedWidget },
  focus: { icon: Crosshair, Component: FocusWidget, phone: focusPhone },
  tasks: {
    icon: SquareCheckBig,
    Component: TasksWidget,
    Settings: TasksSettings,
    phone: tasksPhone,
  },
  comingUp: {
    icon: CalendarClock,
    Component: ComingUpWidget,
    Settings: ComingUpSettings,
    phone: comingUpPhone,
  },
  calendar: { icon: CalendarDays, Component: CalendarWidget },
  activity: {
    icon: Activity,
    Component: ActivityWidget,
    Settings: ActivitySettings,
    phone: activityPhone,
  },
  recent: { icon: History, Component: RecentWidget, Settings: RecentSettings, phone: recentPhone },
  bookmarks: {
    icon: Bookmark,
    Component: BookmarksWidget,
    Settings: BookmarksSettings,
    phone: bookmarksPhone,
  },
  communities: { icon: Users, Component: CommunitiesWidget },
  progress: { icon: Trophy, Component: ProgressWidget, phone: () => ({}) },
  clock: { icon: Clock, Component: ClockWidget, Settings: ClockSettings },
};

export type { HomeWidgetDefinition } from "./types";
