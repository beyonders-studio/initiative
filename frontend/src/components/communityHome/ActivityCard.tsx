/**
 * One item in the activity feed: what changed on it lately, who did it, and
 * the step the reader most likely takes next. `cardState` says what color it
 * is and which step it offers.
 */

import { Link } from "@tanstack/react-router";
import {
  ArrowRight,
  CalendarClock,
  Check,
  ChevronDown,
  CircleCheck,
  CircleMinus,
  CirclePlay,
  CircleX,
  Clock,
  type LucideIcon,
  MessageSquare,
  MoreHorizontal,
  Pencil,
  Plus,
  Puzzle,
  Reply,
  Send,
  UserCheck,
  UserPlus,
  X,
} from "lucide-react";
import { type ComponentProps, type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  type ActivityEntry,
  type ActivityEvent,
  ActorKind,
  ApprovalAnswer,
  ReactionTarget,
  RSVPStatus,
  type TaskListRead,
  TaskStatusCategory,
  type TaskUpdate,
  Verb,
} from "@/api/generated/initiativeAPI.schemas";
import { CommentContent } from "@/components/comments/CommentContent";
import { ReactionBar } from "@/components/reactions/ReactionBar";
import { TaskStatusOption } from "@/components/tasks/TaskStatusOption";
import { useFillInDialog } from "@/components/tools/forms/useFillInDialog";
import { useColumnLabel } from "@/components/tools/history/columnLabel";
import {
  CopyLinkEntry,
  HistoryEntry,
  menuGroups,
  OpenEntries,
  SubscribeEntry,
} from "@/components/tools/ItemMenuEntries";
import { TaskAssigneeStack } from "@/components/tools/projects/TaskAssigneeList";
import { useTaskMenu } from "@/components/tools/projects/TaskMenu";
import { MentionText } from "@/components/user/MentionText";
import { ProfileAvatar } from "@/components/user/ProfileAvatar";
import { useRefreshActivity } from "@/hooks/useActivity";
import { useActorName } from "@/hooks/useActorName";
import { useAuth } from "@/hooks/useAuth";
import { useUpdateEventRSVP } from "@/hooks/useCalendarEvents";
import { useCommunities } from "@/hooks/useCommunities";
import { useProjectTaskStatuses } from "@/hooks/useProjects";
import { useAnswerApproval, useUpdateTask } from "@/hooks/useTasks";
import { assigns, type CardState, type CardTone, cardState } from "@/lib/activityCard";
import { useCommunityPath } from "@/lib/communityUrl";
import { commentAnchor } from "@/lib/entityResolver";
import { reportedStates, StateBadge, usePluginsOnItems } from "@/lib/layouts/plugins";
import { FROM_FEED, hitIcon, searchHitPath } from "@/lib/searchResults";
import { getUserDisplayName } from "@/lib/userDisplay";
import { Badge } from "@/ui/badge";
import { Button } from "@/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from "@/ui/dropdown-menu";
import { formatDate, formatDateTime, localDayKey } from "@/ui/lib/formatDate";
import { dateTimeFormat, listFormat } from "@/ui/lib/intl";
import { hour12Option } from "@/ui/lib/timeFormat";
import { cn } from "@/ui/lib/utils";
import { RelativeTime } from "@/ui/relative-time";

const CARD_TONE: Record<CardTone, string> = {
  waiting: "border-muted-foreground/50 border-dashed",
  done: "border-success/40 bg-success/10",
  said: "border-(--preset-blue)/40 bg-(--preset-blue)/10",
  problem: "border-destructive/40 bg-destructive/10",
  plain: "bg-card",
};

const MARK_TONE: Record<CardTone, string> = {
  waiting: "border border-muted-foreground/50 border-dashed text-muted-foreground",
  done: "bg-success text-(--preset-green-ink)",
  said: "bg-(--preset-blue) text-(--preset-blue-ink)",
  problem: "bg-destructive text-(--preset-red-ink)",
  plain: "bg-muted text-muted-foreground",
};

const VERB_ICON: Record<Verb, LucideIcon> = {
  [Verb.created]: Plus,
  [Verb.completed]: Check,
  [Verb.commented]: MessageSquare,
  [Verb.edited]: Pencil,
  [Verb.moved]: ArrowRight,
  [Verb.scheduled]: CalendarClock,
  [Verb.published]: Send,
  [Verb.reported]: Puzzle,
};

/** The card's mark, which says the same as its color. */
const markOf = (entry: ActivityEntry, { tone, step }: CardState): LucideIcon => {
  if (tone === "waiting" && step === "approval") return UserCheck;
  if (tone === "waiting" && step === "rsvp") return CalendarClock;
  if (tone === "waiting" && entry.latest_verb === Verb.created) return UserPlus;
  if (tone === "done") return Check;
  if (tone === "problem") return X;
  return assigns(entry) ? UserPlus : VERB_ICON[entry.latest_verb];
};

/** Who did it: "Ada and 2 others", and what they did for whoever hears the
 *  card rather than sees it. */
const useWho = (entry: ActivityEntry) => {
  const { t, i18n } = useTranslation("communityHome");
  const and = listFormat(i18n.resolvedLanguage ?? i18n.language, { type: "conjunction" });
  const actorName = useActorName();
  const count = entry.actor_count;
  const people = entry.actors.map((person) => getUserDisplayName(person));
  // A plug-in's report is told as the plug-in's, whoever else was here.
  const reporter = entry.latest_verb === Verb.reported ? entry.latest_install : null;
  const plugins = entry.installs.filter((id) => id !== reporter);
  const named = (id: number) => actorName(ActorKind.plugin, id);
  const names = [...(reporter === null ? [] : [named(reporter)]), ...people, ...plugins.map(named)];
  const rest = count - names.length;
  const who = and.format(rest > 0 ? [...names, t("feed.others", { count: rest })] : names);
  const actions = and.format(entry.verbs.map((verb) => t(`feed.verbs.${verb}`, { count })));
  return { who, sentence: t("feed.sentence", { people: who, actions, count }) };
};

/** A quiet button for the likely next step, level with the card's badges. */
const StepButton = ({
  icon: Icon,
  children,
  ...props
}: { icon: LucideIcon } & ComponentProps<"button">) => (
  <button
    type="button"
    className="-my-2 inline-flex h-11 items-center gap-1.5 rounded-md px-2 text-muted-foreground text-sm transition-colors hover:text-foreground focus-visible:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50 data-[state=open]:text-foreground"
    {...props}
  >
    <Icon className="size-4" aria-hidden="true" />
    {children}
  </button>
);

/** The task's status, which picks another of its project's. */
const StatusPick = ({
  task,
  change,
  disabled,
}: {
  task: TaskListRead;
  change: (data: TaskUpdate) => void;
  disabled: boolean;
}) => {
  const { t } = useTranslation("communityHome");
  const [open, setOpen] = useState(false);
  const statuses = useProjectTaskStatuses(task.project_id, { enabled: open }).data ?? [
    task.task_status,
  ];
  return (
    <DropdownMenu open={open} onOpenChange={setOpen}>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          disabled={disabled}
          aria-label={t("feed.changeStatus", { status: task.task_status.name })}
          className="-my-2 inline-flex h-11 items-center rounded-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50"
        >
          <Badge variant="secondary" className="gap-1">
            <TaskStatusOption status={task.task_status} className="gap-1" iconClassName="size-3" />
            <ChevronDown className="size-3" aria-hidden="true" />
          </Badge>
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start">
        <DropdownMenuRadioGroup
          value={String(task.task_status_id)}
          onValueChange={(id) => change({ task_status_id: Number(id) })}
        >
          {statuses.map((status) => (
            <DropdownMenuRadioItem key={status.id} value={String(status.id)}>
              <TaskStatusOption status={status} />
            </DropdownMenuRadioItem>
          ))}
        </DropdownMenuRadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  );
};

/** The status of a task on the reader's list, and finishing or starting it. */
const TaskStep = ({ task, step }: { task: TaskListRead; step: "done" | "start" }) => {
  const { t } = useTranslation("communityHome");
  const refreshFeed = useRefreshActivity();
  const update = useUpdateTask({ onSuccess: refreshFeed });
  const change = (data: TaskUpdate) => update.mutate({ taskId: task.id, data });
  return (
    <>
      <StatusPick task={task} change={change} disabled={update.isPending} />
      <DueBadge task={task} />
      <StepButton
        icon={step === "done" ? CircleCheck : CirclePlay}
        disabled={update.isPending}
        onClick={() =>
          change({
            status_category:
              step === "done" ? TaskStatusCategory.done : TaskStatusCategory.in_progress,
          })
        }
      >
        {t(`feed.steps.${step}`)}
      </StepButton>
    </>
  );
};

const ApprovalStep = ({ taskId }: { taskId: number }) => {
  const { t } = useTranslation("projects");
  const refreshFeed = useRefreshActivity();
  const answer = useAnswerApproval(taskId);
  const send = (given: ApprovalAnswer) =>
    answer.mutate({ answer: given, comment: null }, { onSuccess: refreshFeed });
  return (
    <>
      <StepButton
        icon={CircleCheck}
        disabled={answer.isPending}
        onClick={() => send(ApprovalAnswer.approved)}
      >
        {t("approvals.approve")}
      </StepButton>
      <StepButton
        icon={Pencil}
        disabled={answer.isPending}
        onClick={() => send(ApprovalAnswer.changes_requested)}
      >
        {t("approvals.requestChanges")}
      </StepButton>
    </>
  );
};

const ANSWERS = [
  [RSVPStatus.accepted, CircleCheck],
  [RSVPStatus.tentative, CircleMinus],
  [RSVPStatus.declined, CircleX],
] as const;

/** Answering an invitation, and changing the answer. An event may ask for a
 *  form first: it opens, and the answer is sent again once it is submitted. */
const RsvpStep = ({ eventId, answered }: { eventId: number; answered: RSVPStatus }) => {
  const { t } = useTranslation("communityHome");
  const { refused, dialog } = useFillInDialog();
  const refreshFeed = useRefreshActivity();
  const answer = useUpdateEventRSVP(eventId, { onSuccess: refreshFeed });
  const send = (rsvp_status: RSVPStatus) =>
    answer.mutate(
      { rsvp_status },
      { onError: refused(() => send(rsvp_status), "calendars:error") }
    );
  const icon = ANSWERS.find(([status]) => status === answered)?.[1] ?? CalendarClock;
  return (
    <>
      {dialog}
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <StepButton icon={icon} disabled={answer.isPending}>
            {t(`feed.rsvp.${answered}`)}
            <ChevronDown className="size-3.5" aria-hidden="true" />
          </StepButton>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start">
          {ANSWERS.map(([status, Icon]) => (
            <DropdownMenuItem key={status} className="min-h-11" onSelect={() => send(status)}>
              <Icon />
              {t(`feed.rsvp.${status}`)}
            </DropdownMenuItem>
          ))}
        </DropdownMenuContent>
      </DropdownMenu>
    </>
  );
};

/** When a task is due, in amber once it is close. */
const DueBadge = ({ task }: { task: TaskListRead }) => {
  const { t } = useTranslation(["communityHome", "ui"]);
  if (!task.due_date) return null;
  const now = new Date();
  const tomorrow = new Date(now);
  tomorrow.setDate(now.getDate() + 1);
  const day = localDayKey(task.due_date);
  const soon = localDayKey(tomorrow.toISOString());
  const said =
    day === localDayKey(now.toISOString())
      ? t("feed.dueToday")
      : day === soon
        ? t("feed.dueTomorrow")
        : t("feed.due", { date: formatDate(task.due_date) });
  return (
    <Badge
      variant="secondary"
      className={cn("gap-1", task.completed_at === null && day <= soon && "text-warning")}
    >
      <Clock className="size-3" aria-hidden="true" />
      {said}
    </Badge>
  );
};

/** What a value was, struck through, and an arrow to what it is unless it is
 *  gone. */
const From = ({ children, gone = false }: { children: ReactNode; gone?: boolean }) => (
  <>
    <Badge variant="outline" className="text-muted-foreground line-through">
      {children}
    </Badge>
    {gone ? null : <ArrowRight className="size-3.5 text-muted-foreground" aria-hidden="true" />}
  </>
);

// An all-day event's days are UTC's, whatever the reader's zone.
const eventTime = (at: string, event: ActivityEvent) =>
  event.all_day ? formatDate(at.slice(0, 10)) : formatDateTime(at);

/** What the latest change was, drawn from the item as it is now. */
const Change = ({ entry }: { entry: ActivityEntry }) => {
  const { t, i18n } = useTranslation(["communityHome", "projects"]);
  const label = useColumnLabel();
  const { task, event, was, latest_verb: verb, latest_changed: changed } = entry;
  if (event) {
    return (
      <>
        {was?.start_at ? <From>{eventTime(was.start_at, event)}</From> : null}
        <Badge variant="secondary" className="gap-1">
          <CalendarClock className="size-3" aria-hidden="true" />
          {eventTime(event.start_at, event)}
        </Badge>
      </>
    );
  }
  if (task && (verb === Verb.moved || verb === Verb.completed)) {
    return was?.task_status && was.task_status.id !== task.task_status_id ? (
      <>
        <From>{was.task_status.name}</From>
        <Badge variant="secondary">
          <TaskStatusOption status={task.task_status} className="gap-1" iconClassName="size-3" />
        </Badge>
      </>
    ) : verb === Verb.moved ? (
      <Badge variant="secondary">
        <TaskStatusOption status={task.task_status} className="gap-1" iconClassName="size-3" />
      </Badge>
    ) : null;
  }
  if (task && verb === Verb.scheduled) {
    return (
      <>
        {changed.includes("start_date") ? (
          <>
            {was?.start_date ? (
              <From gone={!task.start_date}>{formatDate(was.start_date)}</From>
            ) : null}
            {task.start_date ? (
              <Badge variant="secondary">
                {t("feed.starts", { date: formatDate(task.start_date) })}
              </Badge>
            ) : null}
          </>
        ) : null}
        {changed.includes("due_date") ? (
          <>
            {was?.due_date ? <From gone={!task.due_date}>{formatDate(was.due_date)}</From> : null}
            <DueBadge task={task} />
          </>
        ) : null}
      </>
    );
  }
  if (task && (assigns(entry) || verb === Verb.created) && task.assignees.length > 0) {
    return <TaskAssigneeStack assignees={task.assignees} />;
  }
  if (verb !== Verb.edited) return null;
  const answers = new Set(task?.approvals.flatMap((approval) => approval.answer ?? []));
  if (changed.includes("approvals") && answers.size > 0) {
    return [...answers].map((answer) => (
      <Badge
        key={answer}
        variant="outline"
        className={answer === ApprovalAnswer.approved ? "text-success" : "text-destructive"}
      >
        {t(`projects:approvals.${answer}`)}
      </Badge>
    ));
  }
  const names = [...new Set(entry.fields.flatMap((field) => label(field) ?? []))];
  if (!names.length) return null;
  const and = listFormat(i18n.resolvedLanguage ?? i18n.language, { type: "conjunction" });
  return (
    <span className="text-muted-foreground text-sm">
      {t("feed.edited", { fields: and.format(names) })}
    </span>
  );
};

/** The card's ⋯: a task's own menu, or what every kind of item offers. Its
 *  entries mount at its first opening, and stay so a dialog one of them opens
 *  outlives the menu. */
const CardMenu = ({ entry, path }: { entry: ActivityEntry; path: string }) => {
  const { t } = useTranslation("ui");
  const [opened, setOpened] = useState(false);
  return (
    <DropdownMenu onOpenChange={(open) => open && setOpened(true)}>
      <DropdownMenuTrigger asChild>
        <Button
          variant="ghost"
          size="icon"
          className="text-muted-foreground"
          aria-label={t("rowActions.labelFor", { subject: entry.title })}
        >
          <MoreHorizontal className="size-4" />
        </Button>
      </DropdownMenuTrigger>
      {!opened ? null : entry.task ? (
        <TaskEntries task={entry.task} canEdit={entry.editable} path={path} />
      ) : (
        <DropdownMenuContent align="end">
          {menuGroups([
            [<OpenEntries key="open" to={path} />],
            [entry.editable ? <HistoryEntry key="history" to={path} /> : null],
            [
              <SubscribeEntry key="subscribe" kind={entry.entity_type} id={entry.entity_id} />,
              <CopyLinkEntry key="link" kind={entry.entity_type} id={entry.entity_id} />,
            ],
          ])}
        </DropdownMenuContent>
      )}
    </DropdownMenu>
  );
};

const TaskEntries = ({
  task,
  canEdit,
  path,
}: {
  task: TaskListRead;
  canEdit: boolean;
  path: string;
}) => {
  const refreshFeed = useRefreshActivity();
  const { items, dialogs } = useTaskMenu(task, { canEdit, to: path, onDeleted: refreshFeed });
  return (
    <>
      <DropdownMenuContent align="end" className="w-56">
        {items}
      </DropdownMenuContent>
      {dialogs}
    </>
  );
};

/** Whoever did it, as a picture. */
export const ActorPicture = ({
  entry,
  className,
}: {
  entry: ActivityEntry;
  className?: string;
}) => {
  const [person] = entry.actors;
  return person && entry.latest_verb !== Verb.reported ? (
    <ProfileAvatar user={person} className={className} />
  ) : (
    <span
      className={cn(
        "flex shrink-0 items-center justify-center rounded-full bg-muted text-muted-foreground",
        className
      )}
    >
      <Puzzle className="size-1/2" aria-hidden="true" />
    </span>
  );
};

/** How long ago today, and the time of day before. */
const When = ({ at }: { at: string }) => {
  const className = "shrink-0 text-muted-foreground text-xs";
  return localDayKey(at) === localDayKey(new Date().toISOString()) ? (
    <RelativeTime date={at} className={className} />
  ) : (
    <time dateTime={at} title={formatDateTime(at)} className={className}>
      {dateTimeFormat(undefined, {
        hour: "numeric",
        minute: "2-digit",
        hour12: hour12Option(),
      }).format(new Date(at))}
    </time>
  );
};

export const ActivityCard = ({
  entry,
  isNew,
  picture,
}: {
  entry: ActivityEntry;
  isNew: boolean;
  /** Whoever did it, where nothing beside the card shows them. */
  picture?: ReactNode;
}) => {
  const { t } = useTranslation(["communityHome", "comments", "search"]);
  const gp = useCommunityPath();
  const { user } = useAuth();
  const { activeCommunityReadOnly } = useCommunities();
  const { who, sentence } = useWho(entry);
  const { task, event, comment } = entry;

  const reported = entry.latest_verb === Verb.reported;
  const plugins = usePluginsOnItems(entry.initiative_id, reported && task !== null);
  const reports =
    reported && entry.latest_install !== null
      ? reportedStates(plugins.get(entry.latest_install), task?.properties)
      : [];
  // Each state once, and only those that say something.
  const states = [
    ...new Map(
      reports
        .flat(2)
        .filter((state) => state.tone !== "muted")
        .map((state) => [`${state.facet}:${state.key}`, state])
    ).values(),
  ];

  const state = cardState(entry, user?.id, reports);
  const { tone, step: likely } = state;
  // A status is its project's editors' to change; an answer is the reader's own.
  const step =
    activeCommunityReadOnly || ((likely === "done" || likely === "start") && !entry.editable)
      ? null
      : likely;
  const Mark = markOf(entry, state);
  const Kind = hitIcon(entry);
  const path = searchHitPath(entry);
  const place = [entry.tool_title, entry.initiative_name].filter(Boolean).join(" · ");
  const title = <MentionText text={entry.title} disableLink />;
  const said = entry.latest_verb === Verb.commented ? comment : null;

  return (
    <article
      className={cn(
        "relative min-w-0 rounded-xl border p-3 transition-colors",
        CARD_TONE[tone],
        path && "hover:border-foreground/30"
      )}
    >
      <div className="flex items-start gap-2">
        <span
          className={cn(
            "mt-1 flex size-6 shrink-0 items-center justify-center rounded-full",
            MARK_TONE[tone]
          )}
          title={sentence}
        >
          <Mark className="size-3.5" aria-hidden="true" />
          <span className="sr-only">{sentence}</span>
        </span>
        <div className="flex min-h-8 min-w-0 flex-1 flex-wrap items-center gap-x-2 gap-y-0.5">
          <Kind
            className="size-4 shrink-0 text-muted-foreground"
            role="img"
            aria-label={t(`search:types.${entry.entity_type}` as never, {
              defaultValue: entry.entity_type,
            })}
          />
          {path ? (
            // Its hit area is the whole card; what else is on the card sits
            // above it.
            <Link
              to={gp(path)}
              state={FROM_FEED}
              className="min-w-0 truncate font-medium after:absolute after:inset-0 after:rounded-xl focus-visible:outline-none focus-visible:after:ring-2 focus-visible:after:ring-ring"
            >
              {title}
            </Link>
          ) : (
            <span className="min-w-0 truncate font-medium">{title}</span>
          )}
          {isNew ? (
            <span className="size-2 shrink-0 rounded-full bg-(--preset-blue)" title={t("feed.new")}>
              <span className="sr-only">{t("feed.new")}</span>
            </span>
          ) : null}
          <span className="flex min-w-0 items-center gap-1.5 text-muted-foreground text-xs">
            {picture}
            <span className="truncate">
              <span className="font-medium text-foreground/80">{who}</span>
              {place ? ` · ${place}` : null}
            </span>
          </span>
        </div>
        <div className="flex shrink-0 items-center gap-1">
          {path && !said && entry.commentable ? (
            <Button
              asChild
              variant="ghost"
              size="icon"
              className="relative text-muted-foreground"
              aria-label={t("comments:title")}
            >
              <Link to={gp(path)} hash="comments" state={FROM_FEED}>
                <MessageSquare className="size-4" />
              </Link>
            </Button>
          ) : null}
          {path ? (
            <span className="relative">
              <CardMenu entry={entry} path={path} />
            </span>
          ) : null}
          <span className="flex min-h-8 items-center">
            <When at={entry.latest} />
          </span>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2 pl-8 empty:hidden">
        {said ? (
          <>
            <CommentContent
              content={said.content}
              // The card is itself a link, so the body must not hold one.
              disableLinks
              className="line-clamp-3 w-full"
            />
            <div className="relative -ml-2 flex flex-wrap items-center gap-1">
              {path ? (
                <Link
                  to={gp(path)}
                  hash={commentAnchor(said.id).slice(1)}
                  state={FROM_FEED}
                  className="-my-2 inline-flex h-11 items-center gap-1.5 rounded-md px-2 text-muted-foreground text-sm transition-colors hover:text-foreground focus-visible:text-foreground"
                >
                  <Reply className="size-4" aria-hidden="true" />
                  {t("comments:reply")}
                </Link>
              ) : null}
              <ReactionBar
                targetType={ReactionTarget.comment}
                targetId={said.id}
                groups={said.reactions}
                canReact={!activeCommunityReadOnly}
              />
            </div>
          </>
        ) : (
          <>
            {states.map((state) => (
              <StateBadge key={`${state.facet}:${state.key}`} state={state} />
            ))}
            {task && (step === "done" || step === "start") ? (
              <div className="relative flex flex-wrap items-center gap-2">
                <TaskStep task={task} step={step} />
              </div>
            ) : (
              <Change entry={entry} />
            )}
          </>
        )}
        {step === "approval" ? (
          <div className="relative -ml-2 flex flex-wrap items-center">
            <ApprovalStep taskId={entry.entity_id} />
          </div>
        ) : null}
        {step === "rsvp" && event?.rsvp_status ? (
          <div className="relative">
            <RsvpStep eventId={entry.entity_id} answered={event.rsvp_status} />
          </div>
        ) : null}
      </div>
    </article>
  );
};
