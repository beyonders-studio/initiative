/**
 * The walkthrough: a week of notes on scraps of paper, from a business, a
 * volunteer group and a family, folded up and filed into Initiative as the
 * page scrolls.
 *
 * It is pinned while the page scrolls past it, in scenes:
 *
 * 1. The notes lie scattered around an empty outline of the app, which grows
 *    and fills in as the page scrolls.
 * 2. Every note folds in half, then in half again, and goes into the app the
 *    way paper goes into a folder: the med spa's onto its task board, the
 *    volunteer group's and the family's into their communities' cards beside
 *    it. Over the mess the heading says the team has a lot going on; as the
 *    notes fold, the tagline folds in over it a letter at a time.
 * 3. The med spa's window turns to its dashboard.
 * 4. Each card swaps places with the big window in turn (scrolling does it, or
 *    its + button), and the window opens on that community: the volunteers'
 *    calendar, where their automation adds an event, then the family's chores
 *    on their board.
 * 5. The window turns into a phone showing the same chores.
 *
 * Until the last scene, a hint at its bottom left says to scroll, and goes on
 * to the next scene when it is selected.
 *
 * What the window shows is Initiative's own: the rail, the sidebar's parts,
 * the board's columns and task cards, dashboard tiles drawn by the widgets'
 * scene renderer, the calendar, the notification line and the community
 * cards, from sample tasks, numbers and events, so it changes when the app
 * does. The med spa is marked HIPAA only where the server signs that
 * agreement: Initiative Cloud and the demo. The drawing is laid out at one
 * fixed size and scaled to fit. On a phone, or for somebody who asked for less
 * motion, each scene stands still in a row that scrolls sideways. It is a
 * picture, not a working screen, so a screen reader gets the tagline, which is
 * the page's heading, and skips it.
 */

import "@fontsource-variable/caveat";

import {
  Battery,
  ChevronsRight,
  CircleChevronRight,
  Home,
  Menu,
  Plus,
  Search,
  Settings,
  Tag,
  Wifi,
} from "lucide-react";
import {
  type CSSProperties,
  Fragment,
  type ReactNode,
  type RefObject,
  Suspense,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useTranslation } from "react-i18next";

import {
  ActorKind,
  type CommunityBannerRead,
  type TaskAssigneeSummary,
  type TaskListRead,
  type TaskStatusRead,
  type TaskTypeRead,
  Tool,
} from "@/api/generated/initiativeAPI.schemas";
import { type CalendarEntry, CalendarView } from "@/components/calendar/CalendarView";
import { CommunityCardFace } from "@/components/communities/CommunityCardFace";
import { CommunityAvatar } from "@/components/communities/CommunitySidebar";
import { BetaBadge } from "@/components/icons/BetaBadge";
import { InitiativeMark } from "@/components/icons/InitiativeMark";
import { LogoIcon } from "@/components/icons/LogoIcon";
import { SidebarSearchButton } from "@/components/sidebar/SidebarSearchButton";
import {
  SidebarContent,
  SidebarGroup,
  SidebarGroupContent,
  SidebarGroupLabel,
  SidebarHeader,
  SidebarMenu,
  SidebarMenuItem,
  sidebarMenuButtonVariants,
} from "@/components/sidebar/sidebar";
import { ColumnCount } from "@/components/tools/projects/KanbanColumn";
import { useIsDemoServer } from "@/hooks/useDemoCopy";
import { LAYOUT_NAMESPACES } from "@/hooks/useLayoutEnv";
import { useServer } from "@/hooks/useServer";
import { isCloudOrigin } from "@/lib/cloud";
import { TASK_CARD, taskFields } from "@/lib/layouts/tasks";
import { TOOL_ICONS, TOOLS, toolNavLabelKey } from "@/lib/tools";
import { DarkBand } from "@/pages/site/DarkBand";
import type { TranslateFn } from "@/types/i18n";
import { Badge } from "@/ui/badge";
import { BoardColumn, boardStackClass } from "@/ui/board-column";
import {
  Breadcrumb,
  BreadcrumbItem,
  BreadcrumbList,
  BreadcrumbPage,
  BreadcrumbSeparator,
} from "@/ui/breadcrumb";
import { Button } from "@/ui/button";
import { DataTable } from "@/ui/data-table";
import { fieldColumn } from "@/ui/layouts/columns";
import type { LayoutEnv } from "@/ui/layouts/fields";
import { type LayoutContext, LayoutTree } from "@/ui/layouts/tree";
import { atLeast, useWidthClass } from "@/ui/lib/useWidthClass";
import { cn } from "@/ui/lib/utils";
import { pillClassName } from "@/ui/pop-up";
import { RelativeTime } from "@/ui/relative-time";
import { SceneRenderer } from "@/ui/scene/SceneRenderer";
import type { SceneNode } from "@/ui/scene/sceneSpec";
import { Tabs, TabsBar, TabsContent, TabsTrigger } from "@/ui/tabs";
import { TooltipProvider } from "@/ui/tooltip";

const SCENES = ["mess", "spa", "dashboard", "volunteers", "family", "phone"] as const;
type Scene = (typeof SCENES)[number];

const COMMUNITIES = ["spa", "volunteers", "family"] as const;
type Community = (typeof COMMUNITIES)[number];

/** How far through the walkthrough each scene starts, as a share of it. */
const STARTS: Record<Scene, number> = {
  mess: 0,
  spa: 0.15,
  dashboard: 0.3,
  volunteers: 0.46,
  family: 0.62,
  phone: 0.8,
};

// ---------------------------------------------------------------------------
// The layout, in the drawing's own pixels
// ---------------------------------------------------------------------------

const W = 1600;
const H = 800;

interface Place {
  x: number;
  y: number;
  w: number;
  h: number;
}

/** The app at a laptop's size, the size the help center's pictures are. */
const APP = { width: 1280, height: 800 };
const LARGE: Place = { x: 0, y: 0, w: APP.width, h: APP.height };
const CENTER: Place = { ...LARGE, x: (W - APP.width) / 2 };
const SMALL_A: Place = { x: 1304, y: 0, w: 296, h: 392 };
const SMALL_B: Place = { x: 1304, y: 408, w: 296, h: 392 };
const PHONE: Place = { x: 615, y: 0, w: 370, h: 800 };
const BEZEL = 10;

/** Where each community's box sits in each scene. */
const SLOTS: Record<Scene, Record<Community, Place>> = {
  mess: { spa: CENTER, volunteers: SMALL_A, family: SMALL_B },
  spa: { spa: LARGE, volunteers: SMALL_A, family: SMALL_B },
  dashboard: { spa: LARGE, volunteers: SMALL_A, family: SMALL_B },
  volunteers: { volunteers: LARGE, spa: SMALL_A, family: SMALL_B },
  family: { family: LARGE, spa: SMALL_A, volunteers: SMALL_B },
  phone: { family: PHONE, spa: SMALL_A, volunteers: SMALL_B },
};

const at = (place: Place): CSSProperties => ({
  left: place.x,
  top: place.y,
  width: place.w,
  height: place.h,
});

const COLORS: Record<Community, string> = {
  spa: "#0f766e",
  volunteers: "#b45309",
  family: "#be185d",
};
const PHOTOS: Record<Community, string> = {
  spa: "/homepage/med-spa.webp",
  volunteers: "/homepage/food-bank.webp",
  family: "/homepage/family.webp",
};
const MEMBERS: Record<Community, number> = { spa: 14, volunteers: 38, family: 5 };
const ONLINE: Record<Community, number> = { spa: 4, volunteers: 5, family: 3 };

/** The tools each community has switched on, and how many of each it holds. */
const TOOL_COUNTS: Record<Community, Partial<Record<Tool, number>>> = {
  spa: {
    [Tool.project]: 3,
    [Tool.file]: 186,
    [Tool.calendar]: 2,
    [Tool.dashboard]: 1,
    [Tool.form]: 4,
  },
  volunteers: { [Tool.project]: 2, [Tool.calendar]: 1, [Tool.post]: 14, [Tool.form]: 1 },
  family: { [Tool.project]: 2, [Tool.file]: 31, [Tool.calendar]: 1, [Tool.wiki]: 1 },
};

/** The tool a community's window is open on: the med spa's board, then its
 *  dashboard. */
const openTool = (community: Community, scene: Scene): Tool =>
  community === "volunteers"
    ? Tool.calendar
    : community === "spa" && scene === "dashboard"
      ? Tool.dashboard
      : Tool.project;

/** A community's tools, in the order the app lists them. */
const toolsOf = (community: Community) =>
  TOOLS.filter((tool) => TOOL_COUNTS[community][tool] !== undefined);

/** Whether this server signs a business associate agreement, which only
 *  Initiative Cloud and the demo do: the med spa says HIPAA only there. */
const useSignsBaa = () => {
  const cloud = isCloudOrigin(useServer().getServerOrigin());
  return useIsDemoServer() || cloud;
};

const useName = () => {
  const { t } = useTranslation("landing");
  return (community: Community) => t(`tour.app.${community}.name`);
};

// ---------------------------------------------------------------------------
// The sample tasks and events, in the shapes the app reads
// ---------------------------------------------------------------------------

type NoteKey =
  | "consults"
  | "restock"
  | "laser"
  | "reviews"
  | "promo"
  | "meeting"
  | "sort"
  | "grant"
  | "truck"
  | "distribution"
  | "dishes"
  | "lawn"
  | "laundry"
  | "trash"
  | "dog";

const status = (
  id: number,
  category: TaskStatusRead["category"],
  color: string,
  icon: string
): TaskStatusRead => ({
  id,
  project_id: 1,
  name: "",
  category,
  position: id,
  is_default: id === 1,
  color,
  icon,
});

const TASK_TYPE: TaskTypeRead = {
  id: 1,
  project_id: 1,
  name: "Task",
  position: 0,
  is_default: true,
  color: "#64748B",
  icon: "square-check",
  layout_preset: "plain",
  starting_values: null,
};

const person = (id: number, name: string): TaskAssigneeSummary => ({
  id,
  username: name.toLowerCase(),
  discriminator: 1000 + id,
  display_name: name,
  avatar_url: null,
  status: "active",
});

const PEOPLE = {
  dana: person(1, "Dana"),
  luis: person(2, "Luis"),
  jen: person(3, "Jen"),
  mark: person(4, "Mark"),
  ava: person(5, "Ava"),
};

/** A day from today, at an hour, as the API writes it. */
const dayAt = (days: number, hour: number) => {
  const date = new Date();
  date.setDate(date.getDate() + days);
  date.setHours(hour, 0, 0, 0);
  return date.toISOString();
};

const task = (
  id: number,
  title: string,
  taskStatus: TaskStatusRead,
  more: Partial<TaskListRead>
): TaskListRead => ({
  id,
  title,
  description_excerpt: null,
  has_description: false,
  task_status_id: taskStatus.id,
  task_status: taskStatus,
  task_type_id: TASK_TYPE.id,
  task_type: TASK_TYPE,
  priority: "medium",
  project_id: 1,
  assignees: [],
  start_date: null,
  due_date: null,
  recurrence: null,
  recurrence_strategy: "fixed",
  recurrence_limit: null,
  recurrence_occurrence_count: 0,
  recurrence_shift: 0,
  recurrence_anchor: null,
  recurrence_anchor_count: 0,
  recurrence_until: null,
  created_at: dayAt(-3, 9),
  updated_at: dayAt(0, 9),
  position: id,
  archived_at: null,
  created_by: 1,
  created_by_kind: ActorKind.member,
  created_by_install: null,
  comment_count: 0,
  blocked_by_open_count: 0,
  community_id: null,
  community_name: null,
  project_name: null,
  initiative_id: null,
  initiative_name: null,
  initiative_color: null,
  checklist_progress: null,
  parent: null,
  subtask_progress: null,
  completed_at: null,
  tags: [],
  properties: [],
  ...more,
});

type ColumnKey = "todo" | "doing" | "done";

const STATUSES: Record<ColumnKey, TaskStatusRead> = {
  todo: status(1, "todo", "#94A3B8", "circle"),
  doing: status(2, "in_progress", "#3B82F6", "circle-play"),
  done: status(3, "done", "#22C55E", "circle-check"),
};

/** The med spa's board: which notes end up in each column. */
const BOARD: { key: ColumnKey; notes: NoteKey[] }[] = [
  { key: "todo", notes: ["consults", "restock"] },
  { key: "doing", notes: ["laser", "reviews"] },
  { key: "done", notes: ["promo"] },
];

/** The family's chores, soonest first. */
const CHORES: NoteKey[] = ["dog", "dishes", "trash", "laundry", "lawn"];

/** What each task has besides a title. */
const TASKS: Partial<Record<NoteKey, Partial<TaskListRead>>> = {
  consults: { priority: "high", assignees: [PEOPLE.dana], due_date: dayAt(4, 9) },
  restock: { assignees: [PEOPLE.luis], due_date: dayAt(2, 12) },
  laser: { assignees: [PEOPLE.luis], due_date: dayAt(1, 10) },
  reviews: { priority: "low", assignees: [PEOPLE.dana], due_date: dayAt(3, 17) },
  promo: { assignees: [PEOPLE.dana, PEOPLE.luis], due_date: dayAt(0, 9) },
  dishes: { assignees: [PEOPLE.ava], due_date: dayAt(0, 20) },
  lawn: { assignees: [PEOPLE.mark], due_date: dayAt(5, 10) },
  laundry: { assignees: [PEOPLE.jen], due_date: dayAt(1, 18) },
  trash: { assignees: [PEOPLE.mark], due_date: dayAt(0, 21) },
  dog: { priority: "high", assignees: [PEOPLE.ava], due_date: dayAt(0, 18) },
};

/** The board's tasks, column by column, with ids that stay put. */
const boardTasks = (title: (key: NoteKey) => string) =>
  BOARD.map((column, c) => ({
    ...column,
    tasks: column.notes.map((key, row) =>
      task(c * 10 + row + 1, title(key), STATUSES[column.key], { ...TASKS[key] })
    ),
  }));

/** The volunteers' shifts, as calendar events this week. */
const SHIFTS: { key: NoteKey; day: number; from: number; to: number }[] = [
  { key: "meeting", day: 0, from: 19, to: 20 },
  { key: "sort", day: 1, from: 17, to: 19 },
  { key: "grant", day: 2, from: 14, to: 16 },
  { key: "truck", day: 3, from: 10, to: 11 },
  // The coming Saturday's.
  { key: "distribution", day: (6 - new Date().getDay() + 7) % 7 || 7, from: 9, to: 12 },
];

/** The event the volunteers' automation adds when a donation is offered. */
const PICKUP = { day: 2, from: 16, to: 17 };

// ---------------------------------------------------------------------------
// The notes
// ---------------------------------------------------------------------------

/** One note's sheet of paper, and each of the quarters it folds into. */
const NOTE = { w: 260, h: 150 };
const HALF = { w: NOTE.w / 2, h: NOTE.h / 2 };

const PAPERS = {
  // Amber-200 and sky-200 paper, shaded with the 300s: the landing page's accents.
  amber: { color: "#fde68a", dark: "#fcd34d", clear: "rgb(253 230 138 / 0)", shadow: 1 },
  sky: { color: "#bae6fd", dark: "#7dd3fc", clear: "rgb(186 230 253 / 0)", shadow: 3 },
};
type Paper = keyof typeof PAPERS;

/** The paper's face: shaded from one corner, with the creases it folds on. */
const paperFace = ({ color, dark, clear }: (typeof PAPERS)[Paper]) =>
  [
    `linear-gradient(${clear}, 50%, ${dark}, 51%, ${clear})`,
    `linear-gradient(to right, ${clear}, 50%, ${dark}, 51%, ${clear})`,
    `linear-gradient(to bottom right, ${dark}, 20%, ${clear})`,
    color,
  ].join(", ");

/** Its back, the side a fold turns up. */
const paperBack = ({ color, dark, clear }: (typeof PAPERS)[Paper]) =>
  `linear-gradient(to top left, ${dark}, 30%, ${clear}), ${color}`;

interface Note {
  key: NoteKey;
  community: Community;
  paper: Paper;
  /** Taped up at its corners, along its top, or not at all. */
  tape: "corners" | "top" | "none";
  x: number;
  y: number;
  /** How far it is turned, in degrees. */
  r: number;
}

const NOTES: Note[] = [
  { key: "consults", community: "spa", paper: "amber", tape: "corners", x: 40, y: 40, r: -6 },
  { key: "dishes", community: "family", paper: "sky", tape: "top", x: 370, y: 10, r: 4 },
  { key: "sort", community: "volunteers", paper: "amber", tape: "none", x: 690, y: 50, r: -3 },
  { key: "restock", community: "spa", paper: "sky", tape: "corners", x: 1020, y: 20, r: 5 },
  {
    key: "distribution",
    community: "volunteers",
    paper: "amber",
    tape: "top",
    x: 1320,
    y: 60,
    r: -4,
  },
  { key: "truck", community: "volunteers", paper: "sky", tape: "none", x: 20, y: 340, r: 5 },
  { key: "lawn", community: "family", paper: "amber", tape: "corners", x: 360, y: 300, r: -7 },
  { key: "laser", community: "spa", paper: "sky", tape: "top", x: 700, y: 360, r: 3 },
  { key: "laundry", community: "family", paper: "amber", tape: "none", x: 1030, y: 320, r: -2 },
  { key: "grant", community: "volunteers", paper: "sky", tape: "corners", x: 1330, y: 350, r: 6 },
  { key: "promo", community: "spa", paper: "amber", tape: "top", x: 60, y: 620, r: 3 },
  {
    key: "meeting",
    community: "volunteers",
    paper: "sky",
    tape: "corners",
    x: 380,
    y: 640,
    r: -5,
  },
  { key: "trash", community: "family", paper: "amber", tape: "none", x: 700, y: 610, r: 4 },
  { key: "reviews", community: "spa", paper: "sky", tape: "corners", x: 1010, y: 630, r: -6 },
  { key: "dog", community: "family", paper: "amber", tape: "top", x: 1320, y: 620, r: 2 },
];

const EASE = "cubic-bezier(.65,0,.35,1)";
const MOVES =
  "transition-[left,top,width,height,opacity,transform,border-radius,border-color,box-shadow] duration-700 ease-[cubic-bezier(.65,0,.35,1)]";

/** How long one fold takes, and the trip into the app. */
const FOLD_MS = 450;
const MOVE_MS = 700;

interface Point {
  x: number;
  y: number;
}

/** Where a note goes when it is filed, until the app has been measured: the
 *  top of its community's card, or about where its card is on the board. */
const guessTarget = (note: Note): Point => {
  if (note.community !== "spa") {
    const box = SLOTS.spa[note.community];
    return { x: box.x + box.w / 2, y: box.y + 60 };
  }
  const column = BOARD.findIndex((each) => each.notes.includes(note.key));
  const row = BOARD[column]?.notes.indexOf(note.key) ?? 0;
  return { x: 500 + column * 300, y: 300 + row * 125 };
};

/** A quarter of the sheet, showing its share of the writing. */
const Quarter = ({
  note,
  text,
  col,
  row,
  shade,
}: {
  note: Note;
  text: string;
  col: 0 | 1;
  row: 0 | 1;
  shade?: { on: boolean; delay: number };
}) => (
  <div
    className="absolute top-0 left-0 overflow-hidden"
    style={{ width: HALF.w, height: HALF.h, backfaceVisibility: "hidden" }}
  >
    <div
      className="absolute flex items-center justify-center px-5 text-center text-slate-800"
      style={{
        left: -col * HALF.w,
        top: -row * HALF.h,
        width: NOTE.w,
        height: NOTE.h,
        background: paperFace(PAPERS[note.paper]),
        fontFamily: "'Caveat Variable', cursive",
        fontSize: 30,
        lineHeight: 1.05,
      }}
    >
      {text}
    </div>
    {/* The side turning away from the light darkens as it lifts. */}
    {shade ? (
      <div
        className="absolute inset-0 bg-slate-950"
        style={{
          opacity: shade.on ? 0.35 : 0,
          transition: `opacity ${FOLD_MS / 2}ms linear ${shade.delay}ms`,
        }}
      />
    ) : null}
  </div>
);

/** The back of a quarter, which a fold turns face up. */
const Back = ({ note, turn, lift }: { note: Note; turn: "X" | "Y"; lift: number }) => (
  <div
    className="absolute top-0 left-0"
    style={{
      width: HALF.w,
      height: HALF.h,
      background: paperBack(PAPERS[note.paper]),
      backfaceVisibility: "hidden",
      transform: `rotate${turn}(180deg) translateZ(${lift}px)`,
    }}
  />
);

/** The tape holding a note up, peeled off before it is folded. */
const Tapes = ({ tape, on, delay }: { tape: Note["tape"]; on: boolean; delay: number }) => {
  if (tape === "none") return null;
  const piece = (place: CSSProperties): CSSProperties => ({
    position: "absolute",
    width: 94,
    height: 34,
    background: "#dbd8be",
    borderLeft: "1px dotted #b7b49d",
    borderRight: "1px dotted #b7b49d",
    opacity: on ? 0.5 : 0,
    transition: `opacity 200ms linear ${delay}ms`,
    ...place,
  });
  if (tape === "top") {
    return <div style={piece({ left: "-5%", top: -5, width: "110%" })} />;
  }
  return (
    <>
      <div style={piece({ left: -36, top: 0, transform: "rotate(-45deg)" })} />
      <div style={piece({ right: -36, top: 0, transform: "rotate(45deg)" })} />
      <div style={piece({ left: -36, bottom: 0, transform: "rotate(45deg)" })} />
      <div style={piece({ right: -36, bottom: 0, transform: "rotate(-45deg)" })} />
    </>
  );
};

/**
 * One note. Filed, the sheet's bottom half turns up over its top on the crease
 * across it, then its right half over its left on the crease down it, each
 * part a copy of the writing clipped to its share; then the folded square goes
 * to its place in the app and slips out of sight there. Unfiled, the same
 * steps run backwards.
 */
const NoteSheet = ({
  note,
  index,
  filed,
  target,
  still,
}: {
  note: Note;
  index: number;
  filed: boolean;
  target: Point;
  still: boolean;
}) => {
  const { t } = useTranslation("landing");
  const text = t(`tour.notes.${note.key}`);
  const s = index * 45;
  const steps = filed
    ? {
        tape: s,
        fold1: s,
        fold2: s + FOLD_MS,
        move: s + 2 * FOLD_MS,
        fade: s + 2 * FOLD_MS + MOVE_MS - 250,
      }
    : {
        fade: s,
        move: s,
        fold2: s + MOVE_MS,
        fold1: s + MOVE_MS + FOLD_MS,
        tape: s + MOVE_MS + 2 * FOLD_MS,
      };
  const timed = (property: string, ms: number, delay: number) =>
    `${property} ${ms}ms ${EASE} ${delay}ms`;
  const turned = filed ? 180 : 0;
  // A fold darkens in the first half of its turn, and lightens in the second
  // half of the turn back.
  const shade = (delay: number) => ({ on: filed, delay: filed ? delay : delay + FOLD_MS / 2 });
  const flap = (delay: number): CSSProperties => ({
    top: HALF.h,
    width: HALF.w,
    height: HALF.h,
    transformOrigin: "center top",
    transformStyle: "preserve-3d",
    transform: `rotateX(${turned}deg)`,
    transition: still ? "none" : timed("transform", FOLD_MS, delay),
  });
  const paper = PAPERS[note.paper];

  return (
    <div
      className="absolute"
      style={{
        left: filed ? target.x - NOTE.w / 4 : note.x,
        top: filed ? target.y - NOTE.h / 4 : note.y,
        width: NOTE.w,
        height: NOTE.h,
        perspective: 900,
        opacity: filed ? 0 : 1,
        transform: filed ? "scale(0.45)" : "none",
        transformOrigin: `${NOTE.w / 4}px ${NOTE.h / 4}px`,
        transition: still
          ? "none"
          : [
              timed("left", MOVE_MS, steps.move),
              timed("top", MOVE_MS, steps.move),
              timed("transform", MOVE_MS, steps.move),
              `opacity 250ms linear ${steps.fade}ms`,
            ].join(", "),
      }}
    >
      <div
        className="relative size-full"
        style={{
          transformStyle: "preserve-3d",
          transform: `rotate(${filed ? 0 : note.r}deg)`,
          transition: still ? "none" : timed("transform", FOLD_MS, steps.fold1),
        }}
      >
        {/* Its shadow on the wall, gone once it is taken down. */}
        <div
          className="absolute inset-0"
          style={{
            boxShadow: `${paper.shadow}px ${paper.shadow}px 2px ${paper.dark}`,
            opacity: filed ? 0 : 1,
            transition: `opacity 200ms linear ${steps.tape}ms`,
          }}
        />
        {/* The left half: its top quarter stays put; its bottom one folds up. */}
        <div
          className="absolute top-0 left-0"
          style={{ width: HALF.w, height: NOTE.h, transformStyle: "preserve-3d" }}
        >
          <Quarter note={note} text={text} col={0} row={0} />
          <div className="absolute left-0" style={flap(steps.fold1)}>
            <Quarter note={note} text={text} col={0} row={1} shade={shade(steps.fold1)} />
            <Back note={note} turn="X" lift={0.5} />
          </div>
        </div>
        {/* The right half, which folds over the left once the first fold is in. */}
        <div
          className="absolute top-0"
          style={{
            left: HALF.w,
            width: HALF.w,
            height: NOTE.h,
            transformOrigin: "left center",
            transformStyle: "preserve-3d",
            transform: `rotateY(${-turned}deg)`,
            transition: still ? "none" : timed("transform", FOLD_MS, steps.fold2),
          }}
        >
          <Quarter note={note} text={text} col={1} row={0} shade={shade(steps.fold2)} />
          <div className="absolute left-0" style={flap(steps.fold1)}>
            <Quarter note={note} text={text} col={1} row={1} shade={shade(steps.fold1)} />
            <Back note={note} turn="X" lift={0.5} />
          </div>
          <Back note={note} turn="Y" lift={1} />
        </div>
        <Tapes tape={note.tape} on={!filed} delay={steps.tape} />
      </div>
    </div>
  );
};

// ---------------------------------------------------------------------------
// The app
// ---------------------------------------------------------------------------

/** What the app's lists draw the sample tasks with. */
const useTaskView = (): LayoutContext<TaskListRead> => {
  const { t } = useTranslation(LAYOUT_NAMESPACES);
  return useMemo(() => {
    const env: LayoutEnv<TaskListRead> = {
      t: t as TranslateFn,
      communityPath: (path) => path,
      itemHref: () => "/welcome",
    };
    return { fields: taskFields([]), variant: "card", env };
  }, [t]);
};

/** The rail of communities down the left edge. */
const Rail = ({ community }: { community: Community }) => {
  const name = useName();
  return (
    <div className="flex w-20 shrink-0 flex-col items-center gap-3 border-r bg-sidebar px-2 pt-4 pb-4">
      <div className="relative flex flex-col items-center rounded-2xl p-1">
        <LogoIcon className="h-10 w-10" aria-hidden="true" focusable="false" />
        <BetaBadge className="-mt-1 px-1.5 py-0 text-[0.625rem]" />
      </div>
      <div className="flex min-h-0 flex-1 flex-col items-center gap-3 border-t py-3">
        {COMMUNITIES.map((each) => (
          <span
            key={each}
            className={cn(
              "relative flex h-12 w-12 items-center justify-center rounded-2xl border-3",
              each === community
                ? "border-primary/60 bg-primary/10 text-primary"
                : "border-transparent bg-muted text-muted-foreground"
            )}
          >
            <CommunityAvatar name={name(each)} icon={PHOTOS[each]} active={each === community} />
          </span>
        ))}
      </div>
      <div className="flex flex-col items-center gap-2 border-t pt-3">
        <Button variant="ghost" size="icon" className="h-8 w-8 rounded-full text-muted-foreground">
          <ChevronsRight className="h-4 w-4" />
        </Button>
      </div>
    </div>
  );
};

/** The community's sidebar: its name, search, and its one initiative's tools. */
const Sidebar = ({ community, scene }: { community: Community; scene: Scene }) => {
  const { t } = useTranslation(["landing", "nav"]);
  const { t: tNav } = useTranslation("nav");
  const name = useName()(community);
  const color = COLORS[community];
  return (
    <div className="flex w-60 shrink-0 flex-col overflow-hidden border-r bg-sidebar text-sidebar-foreground">
      <SidebarHeader className="gap-0 p-0">
        <div className="border-b">
          <div className="flex h-12 min-w-0 items-center justify-between gap-2 px-2.5">
            <p className="min-w-0 flex-1 truncate font-semibold text-lg">{name}</p>
            <Button variant="ghost" size="icon" className="h-8 w-8 shrink-0">
              <Settings className="h-4 w-4" />
            </Button>
          </div>
        </div>
        <SidebarSearchButton communityName={name} />
      </SidebarHeader>
      <Tabs defaultValue="initiatives" className="flex flex-1 flex-col overflow-hidden">
        <TabsBar className="h-9 rounded-none">
          <TabsTrigger value="initiatives" className="text-xs">
            <InitiativeMark className="mr-2 h-3.5 w-3.5" />
            {t("nav:initiatives")}
          </TabsTrigger>
          <TabsTrigger value="tags" className="text-xs">
            <Tag className="mr-2 h-3.5 w-3.5" />
            {t("nav:tags")}
          </TabsTrigger>
        </TabsBar>
        <TabsContent value="initiatives" className="mt-0 flex-1 overflow-hidden">
          <SidebarContent className="overflow-hidden">
            <SidebarGroup>
              <SidebarGroupLabel className="flex items-center gap-2 py-2">
                <InitiativeMark className="h-4 w-4" />
                <span className="flex-1">{t("nav:initiatives")}</span>
              </SidebarGroupLabel>
              <SidebarGroupContent>
                <div className="flex min-w-0 items-center gap-1">
                  <Button variant="ghost" size="icon" className="h-7 w-7 shrink-0">
                    <CircleChevronRight className="h-4 w-4 rotate-90" style={{ color }} />
                  </Button>
                  <span className="min-w-0 flex-1 truncate py-1.5 font-medium text-sm">
                    {t(`landing:tour.app.${community}.initiative`)}
                  </span>
                </div>
                <div className="ml-3 space-y-0.5 border-l" style={{ borderColor: color }}>
                  <SidebarMenu>
                    {toolsOf(community).map((tool) => {
                      const Icon = TOOL_ICONS[tool];
                      return (
                        <SidebarMenuItem key={tool}>
                          <span
                            data-sidebar="menu-button"
                            data-size="sm"
                            data-active={tool === openTool(community, scene)}
                            className={cn(sidebarMenuButtonVariants({ size: "sm" }), "min-w-0")}
                          >
                            <Icon className="h-4 w-4" />
                            <span className="min-w-0 flex-1 truncate">
                              {tNav(toolNavLabelKey(tool))}
                            </span>
                            <span className="text-muted-foreground text-xs">
                              {TOOL_COUNTS[community][tool]}
                            </span>
                          </span>
                        </SidebarMenuItem>
                      );
                    })}
                  </SidebarMenu>
                </div>
              </SidebarGroupContent>
            </SidebarGroup>
          </SidebarContent>
        </TabsContent>
      </Tabs>
    </div>
  );
};

/** A tool page's top: where it is, then its name, and the med spa's HIPAA
 *  mark where the server signs for it. */
const ToolHeading = ({
  community,
  tool,
  title,
}: {
  community: Community;
  tool: Tool;
  title: string;
}) => {
  const { t } = useTranslation("landing");
  const { t: tNav } = useTranslation("nav");
  const signsBaa = useSignsBaa();
  return (
    <div className="space-y-2">
      <Breadcrumb>
        <BreadcrumbList>
          <BreadcrumbItem>{t(`tour.app.${community}.initiative`)}</BreadcrumbItem>
          <BreadcrumbSeparator />
          <BreadcrumbItem>
            <BreadcrumbPage>{tNav(toolNavLabelKey(tool))}</BreadcrumbPage>
          </BreadcrumbItem>
        </BreadcrumbList>
      </Breadcrumb>
      <div className="flex items-center gap-3">
        <p className="font-semibold text-3xl tracking-tight">{title}</p>
        {community === "spa" && signsBaa ? <Badge>{t("tour.app.hipaa")}</Badge> : null}
      </div>
    </div>
  );
};

const TasksHeading = () => {
  const { t } = useTranslation("projects");
  return (
    <div className="flex items-center justify-between gap-3">
      <p className="font-semibold text-2xl tracking-tight">{t("tasks.projectTasks")}</p>
      <Button variant="outline">
        <Plus className="h-4 w-4" />
        {t("tasks.addTask")}
      </Button>
    </div>
  );
};

/** The med spa's board. Its cards come in once the notes are filed, and say
 *  where they are so the notes can be aimed at them. */
const BoardPage = ({ shown }: { shown: boolean }) => {
  const { t } = useTranslation("landing");
  const view = useTaskView();
  const columns = boardTasks((key) => t(`tour.notes.${key}`));
  return (
    <div className="space-y-6">
      <ToolHeading community="spa" tool={Tool.project} title={t("tour.app.spa.project")} />
      <TasksHeading />
      <div className="flex gap-3">
        {columns.map((column, c) => (
          <BoardColumn
            key={column.key}
            status={{ ...STATUSES[column.key], name: t(`tour.app.status.${column.key}`) }}
            count={<ColumnCount taskCount={column.tasks.length} />}
            className="h-auto min-w-0 flex-1"
          >
            <div className={boardStackClass()}>
              {column.tasks.map((item, row) => (
                <div
                  key={item.id}
                  data-note={column.notes[row]}
                  className="space-y-3 rounded-lg border bg-card p-3 shadow-sm"
                  style={
                    shown
                      ? {
                          animation: `liveIn 0.4s ease-out ${1.5 + (c + row) * 0.12}s both`,
                        }
                      : { opacity: 0 }
                  }
                >
                  <LayoutTree node={TASK_CARD} item={item} view={view} />
                </div>
              ))}
            </div>
          </BoardColumn>
        ))}
      </div>
    </div>
  );
};

/** A week ago, two weeks ago…: the x of a weekly series, oldest first. */
const weeksBack = (count: number) =>
  Array.from({ length: count }, (_, index) => {
    const date = new Date();
    date.setHours(0, 0, 0, 0);
    date.setDate(date.getDate() - 7 * (count - 1 - index));
    return date.getTime();
  });

type TileLabel =
  | "appointments"
  | "revenue"
  | "noShows"
  | "weekly"
  | "services"
  | "facials"
  | "laser"
  | "injectables"
  | "peels";

/** The med spa's dashboard: what its work adds up to, in tiles the widgets'
 *  own renderer draws. */
const DashboardPage = ({ shown }: { shown: boolean }) => {
  const { t } = useTranslation("landing");
  const tiles = useMemo(() => {
    const label = (key: TileLabel) => t(`tour.app.spa.tiles.${key}`);
    const weekly = [52, 58, 61, 57, 66, 71, 74, 86];
    const services = ["facials", "laser", "injectables", "peels"] as const;
    const tiles: { key: TileLabel; wide?: boolean; scene: SceneNode }[] = [
      {
        key: "appointments",
        scene: { kind: "metric", value: 86, delta: 0.16, deltaGood: "up" },
      },
      {
        key: "revenue",
        scene: { kind: "metric", value: 48200, format: "currency", delta: 0.18, deltaGood: "up" },
      },
      {
        key: "noShows",
        scene: { kind: "metric", value: 3, delta: -0.4, deltaGood: "down" },
      },
      {
        key: "weekly",
        wide: true,
        scene: {
          kind: "series",
          mark: "area",
          xTime: "week",
          labels: "end",
          series: [
            {
              name: label("weekly"),
              points: weeksBack(weekly.length).map((x, index) => ({ x, y: weekly[index] })),
            },
          ],
        },
      },
      {
        key: "services",
        scene: {
          kind: "series",
          mark: "bar",
          horizontal: true,
          series: [
            {
              points: services.map((key, index) => ({
                x: label(key),
                y: [34, 22, 19, 11][index],
              })),
            },
          ],
        },
      },
    ];
    return tiles.map((tile) => ({ ...tile, title: label(tile.key) }));
  }, [t]);
  return (
    <div className="space-y-6">
      <ToolHeading community="spa" tool={Tool.dashboard} title={t("tour.app.spa.dashboard")} />
      <div className="grid grid-cols-3 gap-4">
        {tiles.map((tile, index) => (
          <section
            key={tile.key}
            className={cn(
              "flex flex-col overflow-hidden rounded-lg border bg-card p-3 text-card-foreground",
              tile.wide && "col-span-2",
              tile.scene.kind === "metric" ? "h-36" : "h-72"
            )}
            style={
              shown ? { animation: `liveIn 0.4s ease-out ${0.2 + index * 0.1}s both` } : undefined
            }
          >
            <h3 className="mb-2 shrink-0 truncate font-semibold text-sm">{tile.title}</h3>
            <div className="min-h-0 flex-1">
              <SceneRenderer node={tile.scene} />
            </div>
          </section>
        ))}
      </div>
    </div>
  );
};

/** The volunteer group's initiative, open on its calendar. A moment after it
 *  opens, their automation adds a pickup, and says so the way the bell does. */
const VolunteersPage = ({ shown }: { shown: boolean }) => {
  const { t } = useTranslation(["landing", "initiatives", "communities"]);
  const { t: tNav } = useTranslation("nav");
  const color = COLORS.volunteers;
  const [addedAt, setAddedAt] = useState<number | null>(null);
  useEffect(() => {
    if (!shown) {
      setAddedAt(null);
      return;
    }
    const timer = window.setTimeout(() => setAddedAt(Date.now()), reducedMotion() ? 0 : 1400);
    return () => window.clearTimeout(timer);
  }, [shown]);
  const pickup = t("landing:tour.app.volunteers.pickup");
  const entries = useMemo<CalendarEntry[]>(
    () => [
      ...SHIFTS.map((shift) => ({
        id: shift.key,
        title: t(`landing:tour.notes.${shift.key}`),
        startAt: dayAt(shift.day, shift.from),
        endAt: dayAt(shift.day, shift.to),
        color,
        draggable: false,
      })),
      ...(addedAt
        ? [
            {
              id: "pickup",
              title: pickup,
              startAt: dayAt(PICKUP.day, PICKUP.from),
              endAt: dayAt(PICKUP.day, PICKUP.to),
              color,
              draggable: false,
              unread: true,
            },
          ]
        : []),
    ],
    [t, color, addedAt, pickup]
  );
  const [today] = useState(() => new Date());
  return (
    <div className="relative h-full space-y-6">
      <div className="flex items-start justify-between gap-4">
        <div className="min-w-0 flex-1 border-l-2 pl-4" style={{ borderColor: color }}>
          <p className="font-semibold text-3xl tracking-tight">
            {t("landing:tour.app.volunteers.initiative")}
          </p>
          <p className="mt-2 text-muted-foreground text-sm">
            {t("initiatives:detail.member", { count: MEMBERS.volunteers })}
          </p>
        </div>
        <Button variant="outline">
          <Settings className="h-4 w-4" />
          {t("initiatives:detail.initiativeSettings")}
        </Button>
      </div>
      <Tabs value={Tool.calendar}>
        <TabsBar
          className="h-auto gap-5 rounded-none border-b bg-transparent p-0"
          style={{ "--initiative": color } as CSSProperties}
        >
          {toolsOf("volunteers").map((tool) => (
            <TabsTrigger
              key={tool}
              value={tool}
              className="-mb-px rounded-none border-transparent border-b-2 px-0 pt-1 pb-2 data-[state=active]:border-(--initiative) data-[state=active]:bg-transparent data-[state=active]:shadow-none"
            >
              {tNav(toolNavLabelKey(tool))}
            </TabsTrigger>
          ))}
        </TabsBar>
      </Tabs>
      <div style={shown ? { animation: "liveIn 0.5s ease-out 0.3s both" } : undefined}>
        <CalendarView
          entries={entries}
          viewMode="month"
          onViewModeChange={() => {}}
          focusDate={today}
          onFocusDateChange={() => {}}
          hideListView
        />
      </div>
      {addedAt ? (
        <div
          className="absolute right-0 bottom-0 w-80 rounded-md border bg-popover p-4 text-popover-foreground shadow-md"
          style={{ animation: "liveIn 0.4s ease-out both" }}
        >
          <p className="border-b pb-2 font-semibold text-sm">
            {t("communities:notifications.title")}
          </p>
          <div className="flex items-start gap-3 px-2 pt-3">
            <div className="flex-1">
              <p className="text-foreground text-sm">
                {t("landing:tour.app.volunteers.added", {
                  plugin: t("landing:tour.app.volunteers.plugin"),
                  event: pickup,
                })}
              </p>
              <RelativeTime date={addedAt} className="mt-1 block text-muted-foreground text-xs" />
            </div>
            <span className="mt-1 h-2.5 w-2.5 rounded-full bg-primary" />
          </div>
        </div>
      ) : null}
    </div>
  );
};

const useChores = () => {
  const { t } = useTranslation("landing");
  return useMemo(
    () =>
      CHORES.map((key, index) =>
        task(index + 1, t(`tour.notes.${key}`), STATUSES.todo, { ...TASKS[key] })
      ),
    [t]
  );
};

/** The family's chores, as its project's task table. */
const FamilyPage = ({ shown }: { shown: boolean }) => {
  const { t } = useTranslation("landing");
  const view = useTaskView();
  const chores = useChores();
  const columns = useMemo(
    () =>
      ["title", "assignees", "dueDate"].flatMap((id) => {
        const field = view.fields.get(id);
        return field ? [fieldColumn(field, view.env)] : [];
      }),
    [view]
  );
  return (
    <div className="space-y-6">
      <ToolHeading community="family" tool={Tool.project} title={t("tour.app.family.project")} />
      <TasksHeading />
      <div style={shown ? { animation: "liveIn 0.5s ease-out 0.3s both" } : undefined}>
        <DataTable columns={columns} data={chores} />
      </div>
    </div>
  );
};

/** The whole app, open on one community. */
const Desktop = ({
  community,
  scene,
  shown,
}: {
  community: Community;
  scene: Scene;
  shown: boolean;
}) => (
  <div className="flex size-full bg-background text-left text-foreground">
    <Rail community={community} />
    <Sidebar community={community} scene={scene} />
    <div className="min-w-0 flex-1 overflow-hidden p-8">
      {community === "volunteers" ? (
        <VolunteersPage shown={shown} />
      ) : community === "spa" && scene === "dashboard" ? (
        <DashboardPage shown={shown} />
      ) : community === "spa" ? (
        <BoardPage shown={shown} />
      ) : (
        <FamilyPage shown={shown} />
      )}
    </div>
  </div>
);

const PHONE_NAV = [
  { key: "menu", Icon: Menu },
  { key: "home", Icon: Home },
  { key: "search", Icon: Search },
];

/** The family's chores on a phone, under the app's floating navigation. */
const PhoneApp = () => {
  const { t } = useTranslation("landing");
  const view = useTaskView();
  const tasks = useChores();
  return (
    <div className="relative flex size-full flex-col bg-background text-left text-foreground">
      <div className="flex h-10 shrink-0 items-center justify-between px-6 font-semibold text-sm">
        9:41
        <span className="flex items-center gap-1.5">
          <Wifi className="h-4 w-4" />
          <Battery className="h-4 w-4" />
        </span>
      </div>
      <div className="min-h-0 flex-1 space-y-4 overflow-hidden px-4 pt-2">
        <ToolHeading community="family" tool={Tool.project} title={t("tour.app.family.project")} />
        {tasks.map((item, index) => (
          <div
            key={item.id}
            className="space-y-3 rounded-lg border bg-card p-3 shadow-sm"
            style={{ animation: `liveIn 0.4s ease-out ${0.4 + index * 0.1}s both` }}
          >
            <LayoutTree node={TASK_CARD} item={item} view={view} />
          </div>
        ))}
      </div>
      <div className="absolute inset-x-0 bottom-6 flex items-end justify-center gap-3 px-4">
        <span className={pillClassName}>
          {PHONE_NAV.map(({ key, Icon }) => (
            <Button key={key} variant="ghost" size="icon" className="h-11 w-11 rounded-full">
              <Icon className="h-5 w-5" />
            </Button>
          ))}
        </span>
        <Button size="icon" className="h-12 w-12 rounded-full shadow-lg shadow-primary/40">
          <Plus className="h-5 w-5" />
        </Button>
      </div>
    </div>
  );
};

/** A community as the directory and the rail's long view show it. */
const CommunityCard = ({ community }: { community: Community }) => {
  const { t } = useTranslation("landing");
  const name = useName()(community);
  const banner: CommunityBannerRead = {
    image_url: PHOTOS[community],
    color: COLORS[community],
    text_color: "#ffffff",
    text_align: "center",
    fade: "none",
  };
  return (
    <CommunityCardFace
      locationDetails={false}
      className="rounded-xl"
      community={{
        name,
        description: t(`tour.app.${community}.description`),
        categories: [],
        member_count: MEMBERS[community],
        online_count: ONLINE[community],
        banner,
        location: null,
      }}
      avatar={<CommunityAvatar name={name} icon={PHOTOS[community]} active={false} />}
    />
  );
};

/** The faint outline of the app the first scene grows into. */
const Outline = ({ still }: { still: boolean }) => (
  <div
    className="absolute inset-0"
    style={{ opacity: still ? 1 : "calc(1 - var(--tour-fill, 1))" }}
  >
    <div className="absolute inset-y-4 left-4 w-14 rounded-xl border-2 border-white/30" />
    <div className="absolute inset-y-4 left-22 w-56 rounded-xl border-2 border-white/30" />
    <div className="absolute top-4 right-4 left-84 h-24 rounded-xl border-2 border-white/30" />
    <div className="absolute top-32 right-4 bottom-4 left-84 rounded-xl border-2 border-white/30" />
  </div>
);

/** One community's box: the whole app while it is the big one, its card while
 *  it is small, and for the family a phone at the end. Standing still, only
 *  what shows is drawn. */
const Box = ({
  community,
  scene,
  still,
  onOpen,
}: {
  community: Community;
  scene: Scene;
  still: boolean;
  onOpen?: (community: Community) => void;
}) => {
  const place = SLOTS[scene][community];
  const phone = place === PHONE;
  const big = place === LARGE || place === CENTER || phone;
  const mess = scene === "mess";
  const away = !big && (mess || scene === "phone");
  const desktop = big && !phone;
  return (
    <div
      data-box={community}
      className={cn(
        "absolute overflow-hidden",
        !still && MOVES,
        phone
          ? "rounded-[2.5rem] border-slate-800 shadow-2xl ring-1 ring-white/30"
          : big
            ? "rounded-xl border shadow-2xl"
            : "rounded-xl shadow-2xl",
        mess && big && "border-white/40",
        away && "pointer-events-none translate-x-12 opacity-0"
      )}
      style={{
        ...at(place),
        borderWidth: phone ? BEZEL : big ? 1 : 0,
        // The outline grows as the page scrolls into the first scene.
        transform: mess && big ? "scale(calc(0.6 + 0.4 * var(--tour-grow, 1)))" : undefined,
        transformOrigin: "top center",
      }}
    >
      {mess && big ? <Outline still={still} /> : null}
      {!still || (desktop && !mess) ? (
        <div
          inert
          className={cn("absolute top-0 left-0", !still && MOVES, !desktop && "opacity-0")}
          style={{ ...APP, opacity: desktop && mess ? "var(--tour-fill, 1)" : undefined }}
        >
          <Desktop community={community} scene={scene} shown={desktop && !mess} />
        </div>
      ) : null}
      {phone ? (
        <div
          inert
          className="absolute top-0 left-0"
          style={{
            width: PHONE.w - 2 * BEZEL,
            height: PHONE.h - 2 * BEZEL,
            animation: still ? undefined : "liveIn 0.5s ease-out 0.4s both",
          }}
        >
          <PhoneApp />
        </div>
      ) : null}
      {!still || !big ? (
        <div
          className={cn(
            "absolute inset-0",
            !still && MOVES,
            big && "pointer-events-none opacity-0"
          )}
        >
          <div inert className="size-full">
            <CommunityCard community={community} />
          </div>
          {/* Opens this community, the way scrolling on would. */}
          <Button
            type="button"
            variant="secondary"
            size="icon"
            tabIndex={-1}
            className="absolute right-4 bottom-4 h-11 w-11 rounded-full shadow-md"
            onClick={() => onOpen?.(community)}
          >
            <Plus className="h-5 w-5" />
          </Button>
        </div>
      ) : null}
    </div>
  );
};

/** Where each note goes when it is filed, measured from the app once the
 *  med spa's board is drawn: a med spa note onto its own card. */
const useTargets = (stage: RefObject<HTMLDivElement | null>, scene: Scene) => {
  const [measured, setMeasured] = useState<Partial<Record<NoteKey, Point>>>({});
  useLayoutEffect(() => {
    const root = stage.current;
    if (!root || scene !== "spa") return;
    const box = root.querySelector<HTMLElement>('[data-box="spa"]');
    const found: Partial<Record<NoteKey, Point>> = {};
    for (const card of root.querySelectorAll<HTMLElement>("[data-note]")) {
      let x = card.offsetWidth / 2;
      let y = card.offsetHeight / 2;
      let node: HTMLElement | null = card;
      while (node && node !== box) {
        x += node.offsetLeft;
        y += node.offsetTop;
        node = node.offsetParent as HTMLElement | null;
      }
      if (node === box && card.offsetWidth > 0) {
        found[card.dataset.note as NoteKey] = { x: LARGE.x + x, y: LARGE.y + y };
      }
    }
    if (Object.keys(found).length > 0) setMeasured(found);
  }, [stage, scene]);
  return (note: Note) => measured[note.key] ?? guessTarget(note);
};

/** The whole stage for one scene, drawn at its own size. */
const Stage = ({
  scene,
  still = false,
  onOpen,
}: {
  scene: Scene;
  still?: boolean;
  onOpen?: (community: Community) => void;
}) => {
  const stage = useRef<HTMLDivElement>(null);
  const target = useTargets(stage, scene);
  const filed = scene !== "mess";
  return (
    <div ref={stage} className="relative" style={{ width: W, height: H }}>
      {/* The app's parts read namespaces the front page has not loaded yet,
          and their tooltips want the provider the app's shell gives them. */}
      <Suspense fallback={null}>
        <TooltipProvider>
          {COMMUNITIES.map((community) => (
            <Box
              key={community}
              community={community}
              scene={scene}
              still={still}
              onOpen={onOpen}
            />
          ))}
        </TooltipProvider>
      </Suspense>
      {/* Standing still, a filed note is nowhere to be seen, so it isn't drawn. */}
      {still && filed
        ? null
        : NOTES.map((note, index) => (
            <NoteSheet
              key={note.key}
              note={note}
              index={index}
              filed={filed}
              target={target(note)}
              still={still}
            />
          ))}
    </div>
  );
};

/** Scale a fixed-size drawing down to whatever room its box has. */
const useFit = (box: RefObject<HTMLElement | null>) => {
  const [scale, setScale] = useState(0);
  useEffect(() => {
    const el = box.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => {
      if (!entry) return;
      const { width, height } = entry.contentRect;
      setScale(Math.min(width / W, height > 0 ? height / H : Number.POSITIVE_INFINITY, 1));
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, [box]);
  return scale;
};

const Fitted = ({ className, children }: { className?: string; children: ReactNode }) => {
  const box = useRef<HTMLDivElement>(null);
  const scale = useFit(box);
  return (
    <div ref={box} className={cn("relative", className)} aria-hidden="true">
      {/* Until it is measured, it is not drawn, so it never flashes at full size. */}
      {scale > 0 ? (
        <div
          className="absolute top-1/2 left-1/2"
          style={{
            width: W,
            height: H,
            transform: `translate(-50%, -50%) scale(${scale})`,
            transformOrigin: "center",
          }}
        >
          {children}
        </div>
      ) : null}
    </div>
  );
};

// ---------------------------------------------------------------------------
// The tagline
// ---------------------------------------------------------------------------

/**
 * A line of the heading, folding in a letter at a time, each letter turning
 * on its left edge, and folding away when it is no longer shown. Screen
 * readers get the heading whole instead.
 */
const FoldedLine = ({
  text,
  shown,
  className,
}: {
  text: string;
  shown: boolean;
  className: string;
}) => {
  // Nothing folds away before it has folded in. The line the page opens on
  // folds in at once; one taking the other's place waits for it to go.
  const [played, setPlayed] = useState(shown);
  const [opening, setOpening] = useState(shown);
  useEffect(() => {
    if (shown) setPlayed(true);
    else setOpening(false);
  }, [shown]);
  const words = useMemo(() => {
    let next = 0;
    return text.split(" ").map((word) => ({
      id: next,
      letters: Array.from(word, (letter) => ({ letter, id: next++ })),
    }));
  }, [text]);
  const motion = (index: number): CSSProperties =>
    played || shown
      ? {
          animation: `${shown ? "landingFoldIn 840ms" : "landingFoldOut 1060ms"} cubic-bezier(.4,0,.2,1) ${(shown && !opening ? 600 : 0) + index * 35}ms both`,
        }
      : { opacity: 0 };
  return (
    <span aria-hidden="true" className={cn("[grid-area:1/1]", className)}>
      {words.map((word, w) => (
        <Fragment key={word.id}>
          <span className="inline-block whitespace-nowrap" style={{ perspective: 640 }}>
            {word.letters.map(({ letter, id }) => (
              <span
                key={id}
                className="inline-block origin-left"
                style={{ backfaceVisibility: "hidden", ...motion(id) }}
              >
                {letter}
              </span>
            ))}
          </span>
          {w < words.length - 1 ? " " : null}
        </Fragment>
      ))}
    </span>
  );
};

/** The heading: the lead over the mess, then the tagline folding in over it as
 *  the notes fold up, and back if the page scrolls back to the mess. */
const FoldedHeading = ({ mess }: { mess: boolean }) => {
  const { t } = useTranslation("landing");
  return (
    <>
      <span className="sr-only">{`${t("taglineLead")} ${t("tagline")}`}</span>
      <span className="grid">
        <FoldedLine text={t("taglineLead")} shown={mess} className={LEAD} />
        <FoldedLine text={t("tagline")} shown={!mess} className={TAGLINE} />
      </span>
    </>
  );
};

// ---------------------------------------------------------------------------
// The scrolling
// ---------------------------------------------------------------------------

/** Where the pinned stage starts travelling, against the viewport, and how
 *  far it travels. */
const pinRun = (track: HTMLElement | null, pin: HTMLElement | null) => {
  if (!track || !pin) return null;
  const rect = track.getBoundingClientRect();
  const top = Number.parseFloat(getComputedStyle(pin).top) || 0;
  return { start: rect.top - top, run: rect.height - pin.offsetHeight };
};

const clamp = (value: number) => Math.min(Math.max(value, 0), 1);

/**
 * Which scene the page has scrolled to while the stage is pinned. The first
 * scene's growing outline follows the scroll exactly, through `--tour-grow`
 * and `--tour-fill` on the track, without drawing anything again.
 */
const useScrolledScene = (
  track: RefObject<HTMLElement | null>,
  pinned: RefObject<HTMLElement | null>
) => {
  const [scene, setScene] = useState<Scene>("mess");

  useEffect(() => {
    let frame = 0;
    const update = () => {
      frame = 0;
      const run = pinRun(track.current, pinned.current);
      if (!run || !track.current) return;
      const done = run.run > 0 ? clamp(-run.start / run.run) : 0;
      setScene([...SCENES].reverse().find((each) => done >= STARTS[each]) ?? "mess");
      track.current.style.setProperty("--tour-grow", String(clamp(done / 0.1)));
      track.current.style.setProperty("--tour-fill", String(clamp((done - 0.05) / 0.08)));
    };
    const onScroll = () => {
      if (!frame) frame = window.requestAnimationFrame(update);
    };
    update();
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", onScroll);
    return () => {
      window.cancelAnimationFrame(frame);
      window.removeEventListener("scroll", onScroll);
      window.removeEventListener("resize", onScroll);
    };
  }, [track, pinned]);

  /** Scroll to a scene, a little way in so it reads as arrived. */
  const go = (to: Scene) => {
    const run = pinRun(track.current, pinned.current);
    if (!run) return;
    window.scrollTo({ top: window.scrollY + run.start + (STARTS[to] + 0.03) * run.run });
  };

  return { scene, go };
};

const reducedMotion = () =>
  typeof window.matchMedia === "function" &&
  window.matchMedia("(prefers-reduced-motion: reduce)").matches;

/** The tagline's look, the hero's. */
const HEADING = "font-extrabold tracking-tight";
const LEAD = "text-white";
const TAGLINE = "text-amber-400";

const Pinned = () => {
  const track = useRef<HTMLDivElement>(null);
  const pinned = useRef<HTMLDivElement>(null);
  const { scene, go } = useScrolledScene(track, pinned);

  return (
    // Each scene gets most of a screen of scrolling.
    <div ref={track} className="relative" style={{ height: "720dvh" }}>
      <div
        ref={pinned}
        className="sticky top-17 mx-auto flex h-[calc(100dvh-4.25rem)] max-w-7xl flex-col gap-6 px-8 pt-8 pb-6"
      >
        <h1
          id="landing-tour-title"
          className={cn(HEADING, "text-center text-4xl leading-[1.05] xl:text-5xl")}
        >
          <FoldedHeading mess={scene === "mess"} />
        </h1>
        <Fitted className="min-h-0 flex-1">
          <Stage scene={scene} onOpen={go} />
        </Fitted>
        <ScrollHint scene={scene} onGo={go} />
      </div>
    </div>
  );
};

/**
 * Says the walkthrough goes on as the page scrolls, and goes to the next
 * scene when it is selected. Beside the word a drop falls out of a coin every
 * third of a second. It leaves on the last scene, where the page goes on.
 */
const ScrollHint = ({ scene, onGo }: { scene: Scene; onGo: (to: Scene) => void }) => {
  const { t } = useTranslation("landing");
  const next = SCENES[SCENES.indexOf(scene) + 1];
  return (
    <Button
      size="sm"
      variant="outline"
      className={cn(
        "absolute bottom-6 left-8 gap-2 rounded-full border-white/10 bg-white/10 text-white transition-[opacity,visibility,background-color] duration-300 hover:bg-white/20 hover:text-white active:bg-white/25",
        !next && "invisible opacity-0"
      )}
      onClick={() => next && onGo(next)}
    >
      <span className="grid size-2 rounded-full bg-white" aria-hidden="true">
        {[0, 1, 2, 3, 4, 5].map((drop) => (
          <span
            key={drop}
            className="col-start-1 row-start-1 rounded-full"
            style={{
              animation: `coinDrop 2s cubic-bezier(.445,.05,.55,.95) ${drop / 3}s infinite`,
            }}
          />
        ))}
      </span>
      {t("tour.scroll")}
    </Button>
  );
};

/** The scenes standing still: a row that scrolls sideways on a phone. */
const Still = () => {
  const { t } = useTranslation("landing");
  const name = useName();
  return (
    <div className="relative">
      <h1
        id="landing-tour-title"
        className={cn(
          HEADING,
          "mx-auto max-w-6xl text-balance px-4 pt-14 text-3xl sm:px-8 sm:pt-22 sm:text-5xl"
        )}
      >
        <span className={cn("block", LEAD)}>{t("taglineLead")}</span>{" "}
        <span className={cn("block", TAGLINE)}>{t("tagline")}</span>
      </h1>
      <section
        // biome-ignore lint/a11y/noNoninteractiveTabindex: a scrolling region has to be reachable by keyboard
        tabIndex={0}
        aria-labelledby="landing-tour-title"
        className="mx-auto mt-8 max-w-6xl snap-x snap-mandatory overflow-x-auto px-4 pb-14 focus-visible:outline-2 focus-visible:outline-white sm:px-8 sm:pb-22 md:overflow-visible"
      >
        <ul className="flex w-max gap-3 md:grid md:w-auto md:grid-cols-2 md:gap-5">
          {SCENES.map((scene) => (
            <li key={scene} className="flex w-80 shrink-0 snap-start flex-col gap-3 md:w-auto">
              <Fitted className="aspect-[2/1]">
                <Stage scene={scene} still />
              </Fitted>
              {scene === "mess" || scene === "phone" ? null : (
                <p className="font-bold text-lg leading-tight">
                  {name(scene === "dashboard" ? "spa" : scene)}
                </p>
              )}
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
};

export const Walkthrough = () => {
  const wide = atLeast(useWidthClass(), "md");
  const [still] = useState(reducedMotion);

  return (
    // Clipped rather than hidden: a hidden overflow would stop the stage
    // pinning, since it makes the band a scroll container of its own.
    <DarkBand stars className="overflow-clip" aria-labelledby="landing-tour-title">
      {wide && !still ? <Pinned /> : <Still />}
    </DarkBand>
  );
};
