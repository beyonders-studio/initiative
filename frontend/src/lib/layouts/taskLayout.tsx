import { format } from "date-fns";
import { Info, X } from "lucide-react";
import {
  createContext,
  type ReactNode,
  type RefObject,
  useContext,
  useEffect,
  useEffectEvent,
  useMemo,
  useRef,
  useState,
} from "react";
import { useTranslation } from "react-i18next";

import {
  ActorKind,
  ApprovalAnswer,
  ContentKind,
  SearchEntityType,
  type TaskApprovalRead,
  type TaskListRead,
  type TaskPriority,
  type TaskRead,
  type TaskStatusRead,
  type TaskTypeRead,
  type TaskUpdate,
  Tool,
} from "@/api/generated/initiativeAPI.schemas";
import { CommentSection } from "@/components/comments/CommentSection";
import { usePersonMention } from "@/components/comments/usePersonMention";
import type { useScopePrompt } from "@/components/recurrence/OccurrenceScopeDialog";
import { TagsField } from "@/components/tags/TagsField";
import { SmartTitleHints } from "@/components/tasks/SmartTitleHints";
import { PART_MARK, SmartTitleParts } from "@/components/tasks/SmartTitleParts";
import { TaskChecklist } from "@/components/tasks/TaskChecklist";
import { TaskPriorityOption } from "@/components/tasks/TaskPriorityOption";
import { TaskReminderField } from "@/components/tasks/TaskReminderField";
import { statusTriggerStyle, TaskStatusOption } from "@/components/tasks/TaskStatusOption";
import { TaskTypeOption } from "@/components/tasks/TaskTypeOption";
import { CasePanel } from "@/components/tickets/CasePanel";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useActorName } from "@/hooks/useActorName";
import { useAIEnabled } from "@/hooks/useAIEnabled";
import { useComments, useCommentsCache, useCommentThreadState } from "@/hooks/useComments";
import { itemSaves } from "@/hooks/useFieldSave";
import { useFillRequired } from "@/hooks/useFillRequired";
import { useOwnedDefinitions } from "@/hooks/useProperties";
import { useSmartTitle, useSmartTitlesOn } from "@/hooks/useSmartTitle";
import {
  TASK_SAVES,
  type TaskEdit,
  useAnswerApproval,
  useGenerateTaskDescription,
  useTaskFieldSave,
  useTaskSaveOptions,
  useUpdateTask,
} from "@/hooks/useTasks";
import { instanceTarget, useToolLayouts } from "@/hooks/useToolLayouts";
import { useSearchMembers } from "@/hooks/useUsers";
import { dateRangeBounds } from "@/lib/dateRange";
import { toast } from "@/lib/mascotToast";
import { referenceRef } from "@/lib/smartChips";
import { type Applied, NOTHING_APPLIED, readingEdit } from "@/lib/smartTaskTitle";
import { PRIORITY_ORDER } from "@/lib/sorting";
import { startedFrom, startsWith } from "@/lib/taskTypeStart";
import {
  getAvatarSrc,
  getInitialsForUser,
  getUserDisplayName,
  isAnonymizedUser,
  toMember,
} from "@/lib/userDisplay";
import { Avatar, AvatarFallback, AvatarImage } from "@/ui/avatar";
import { Badge } from "@/ui/badge";
import { Button } from "@/ui/button";
import { DateTimePicker } from "@/ui/date-time-picker";
import { Label } from "@/ui/label";
import { useItemContext } from "@/ui/layouts/DetailLayoutView";
import {
  filledBy,
  hasAny,
  hasText,
  missingRequired,
  requiredKeys,
  type StoredRegions,
  sentOr,
} from "@/ui/layouts/detailLayout";
import {
  FieldFrame,
  ItemDraftContext,
  type ItemEdit,
  sameIds,
  sameJson,
  useFieldDraft,
  type Written,
} from "@/ui/layouts/editing";
import { TitleField, type TypeaheadField } from "@/ui/layouts/fieldEditors";
import { PROPERTY_FIELD_PREFIX, TAG_FIELD_PREFIX } from "@/ui/layouts/fields";
import { detailLayoutOf } from "@/ui/layouts/layoutSet";
import { fromPickerValue, toPickerValue } from "@/ui/lib/localDateTime";
import { dateTimePattern } from "@/ui/lib/timeFormat";
import { useDateLocale } from "@/ui/lib/useDateLocale";
import { useRelativeTime } from "@/ui/lib/useRelativeTime";
import { MemberPicker } from "@/ui/member-picker";
import { RecurrenceEditor } from "@/ui/recurrence/RecurrenceEditor";
import {
  fromStored,
  isHourlyRule,
  isValidTaskRecurrence,
  rulePayload,
  type TaskRecurrenceValue,
} from "@/ui/recurrence/recurrence";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";
import { Textarea } from "@/ui/textarea";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/ui/tooltip";

import { DescriptionField } from "./DescriptionField";
import { type InitiativeDetail, useInitiativeExtension } from "./initiativeExtension";
import { TASK_LAYOUT, taskFields, taskLayoutFor } from "./tasks";

/** What the task's detail shares with its parts, beside the task itself. */
export interface TaskLayoutContext {
  /** The server says the reader cannot change the task. */
  readOnly: boolean;
  /** Why, when it does. */
  readOnlyMessage: string | null;
  /** The project's statuses, which the task's own joins when the project dropped it. */
  statuses: TaskStatusRead[];
  /** The project's task types. One alone is not shown: it tells nothing apart. */
  types: TaskTypeRead[];
  /** Whether a column takes one more task; left out where none is limited. */
  isFull?: (taskStatusId: number) => boolean;
  initiativeId: number | null;
  currentUserId?: number;
  /** The reader may change who the project is shared with, and so take any
   *  approval off its tasks. */
  sharesProject?: boolean;
  askScope: ReturnType<typeof useScopePrompt>["ask"];
  /** The overflow menu of what else can be done with the task. */
  actions: ReactNode;
  /** Set when the detail is left on purpose, so an open draft does not hold it. */
  leaving: RefObject<boolean>;
  /** Drawn in the layout editor, where nothing is changed: a description
   *  draft kept on the device stays there. */
  preview?: boolean;
}

const useTaskLayout = useItemContext<TaskLayoutContext>;

type EditorProps = { item: TaskRead; label: string };

/** The task's title, which is the detail's heading. One being added is read
 *  for its details where the reader has that on. */
const TitleEditor = (props: EditorProps) => {
  const adding = useContext(ItemDraftContext) !== null;
  const smart = useSmartTitlesOn();
  return adding && smart ? <SmartTitleEditor {...props} /> : <PlainTitleEditor {...props} />;
};

const PlainTitleEditor = ({ item: task, label }: EditorProps) => {
  const { t } = useTranslation("tasks");
  const { readOnly, askScope } = useTaskLayout();
  return (
    <TitleField
      id="task-title"
      label={label}
      value={task.title}
      save={useTaskFieldSave(task, label, askScope)}
      readOnly={readOnly}
      placeholder={t("taskForm.titlePlaceholder")}
    />
  );
};

/**
 * The title of a task being added, read as it is typed: the due date, repeat,
 * priority, tags and people it names are set on the task's own fields, marked
 * in the title and listed under it, and the title is added without them.
 */
const SmartTitleEditor = ({ item: task, label }: EditorProps) => {
  const { t } = useTranslation("tasks");
  const { readOnly, askScope, initiativeId } = useTaskLayout();
  const drafting = useContext(ItemDraftContext);
  const save = useTaskFieldSave(task, label, askScope);
  // The field shows the title as typed; the task is added as it reads.
  const smart = useSmartTitle({
    text: task.title,
    communityId: useActiveCommunityId(),
    initiativeId,
    projectId: task.project_id,
    enabled: true,
  });
  const applied = useRef<Applied>({ ...NOTHING_APPLIED, title: task.title });
  const latest = useRef(task);
  latest.current = task;
  // A reading that moved — the title typed on, a name looked up, a part kept —
  // sets what it says on the task's fields.
  useEffect(() => {
    if (!smart.reading || !drafting) return;
    const { edit, applied: next } = readingEdit(latest.current, smart.reading, applied.current);
    applied.current = next;
    if (edit) drafting.edit(edit as ItemEdit<unknown, unknown>);
  }, [smart.reading, drafting]);
  // Add can follow a change in the same event (Enter), before the reading
  // above has run, so each change already sends the title as it reads.
  const titleSave: typeof save = {
    ...save,
    save: (edit, undo) => {
      if (!("patch" in edit) || typeof edit.patch.title !== "string") return save.save(edit, undo);
      const title = smart.read(edit.patch.title).title;
      applied.current = { ...applied.current, title };
      return save.save({ patch: { ...edit.patch, title }, shows: edit.shows }, undo);
    },
  };
  // `@` offers the project's people, and writes the picked one's handle.
  const usePeople = (field: TypeaheadField) =>
    usePersonMention({
      ...field,
      members: { type: "canOpen", tool: Tool.project, id: task.project_id },
      onPick: smart.picked,
    });
  const parts = smart.reading?.parts ?? [];
  return (
    <TitleField
      id="task-title"
      label={label}
      value={task.title}
      save={titleSave}
      readOnly={readOnly}
      placeholder={t("taskForm.titlePlaceholder")}
      marks={parts.map((part) => ({ ...part, className: PART_MARK[part.type] }))}
      below={<SmartTitleParts reading={smart.reading} onKeep={smart.keep} className="px-3 pt-1" />}
      trailing={<SmartTitleHints />}
      useTypeahead={usePeople}
    />
  );
};

/** The description ({@link DescriptionField}), which AI can write a first
 *  draft of where it is on. */
const DescriptionEditor = ({ item: task, label }: EditorProps) => {
  const { t } = useTranslation("tasks");
  const { readOnly, initiativeId, leaving, askScope, preview } = useTaskLayout();
  const { isEnabled: aiEnabled } = useAIEnabled(initiativeId);
  const generate = useGenerateTaskDescription();
  // A task being added has nothing yet for AI to write from.
  const adding = useContext(ItemDraftContext) !== null;
  return (
    <DescriptionField
      kind={TASK_SAVES}
      id={task.id}
      options={useTaskSaveOptions(task, askScope)}
      label={label}
      htmlId="task-description"
      value={task.description}
      readOnly={readOnly}
      preview={preview}
      initiativeId={initiativeId}
      subject={referenceRef(SearchEntityType.task, task.id)}
      leaving={leaving}
      placeholder={t("edit.descriptionPlaceholder")}
      suggest={
        aiEnabled && !adding
          ? {
              label: t("edit.aiGenerate"),
              run: async () => {
                const written = await generate.mutateAsync(task.id);
                toast.success(t("edit.descriptionGenerated"), {
                  description:
                    written.comments_read < written.comments_total
                      ? t("ai.fromComments", {
                          read: written.comments_read,
                          count: written.comments_total,
                        })
                      : undefined,
                });
                return written.description;
              },
            }
          : undefined
      }
    />
  );
};

const StatusEditor = ({ task }: { task: TaskRead }) => {
  const { t } = useTranslation(["tasks", "projects"]);
  const { readOnly, statuses, isFull, askScope } = useTaskLayout();
  const label = t("taskForm.statusLabel");
  const save = useTaskFieldSave(task, label, askScope);
  // A task keeps the status it was given after the project drops it, and the
  // select can only name a status it lists.
  const options = statuses.some((status) => status.id === task.task_status_id)
    ? statuses
    : [...statuses, task.task_status];
  const edit = (status: TaskStatusRead): TaskEdit => ({
    patch: { task_status_id: status.id },
    shows: { task_status_id: status.id, task_status: status },
  });
  return (
    <FieldFrame label={label} htmlFor="task-status" save={save}>
      <Select
        value={String(task.task_status_id)}
        onValueChange={(selected) => {
          const next = options.find((status) => String(status.id) === selected);
          if (next && next.id !== task.task_status_id) {
            void save.save(edit(next), edit(task.task_status));
          }
        }}
        disabled={readOnly}
      >
        <SelectTrigger
          id="task-status"
          className="border-2"
          style={statusTriggerStyle(task.task_status)}
        >
          <TaskStatusOption status={task.task_status} />
        </SelectTrigger>
        <SelectContent>
          {options.map((status) => {
            const full = status.id !== task.task_status_id && isFull?.(status.id) === true;
            return (
              <SelectItem key={status.id} value={String(status.id)} disabled={full}>
                <TaskStatusOption status={status} />
                {full ? (
                  <span className="text-muted-foreground text-xs">{t("projects:kanban.full")}</span>
                ) : null}
              </SelectItem>
            );
          })}
        </SelectContent>
      </Select>
    </FieldFrame>
  );
};

/** What the fields a change of a task asks for are drawn in: writable, and
 *  with nothing of its page around them. */
export const taskFillContext = (initiativeId: number | null): TaskLayoutContext => ({
  readOnly: false,
  readOnlyMessage: null,
  statuses: [],
  types: [],
  initiativeId,
  askScope: async () => null,
  actions: null,
  leaving: { current: false },
});

/** `task` with what `keys` names left empty, as a change the server refused
 *  for them leaves it: a move drops the people who cannot open the
 *  destination and the values it cannot carry, so what is asked for starts
 *  from nothing rather than from what the task held before. */
export const withoutValues = (task: TaskRead, keys: readonly string[]): TaskRead => {
  const asked = new Set(keys);
  return {
    ...task,
    ...(asked.has("description") ? { description: null } : {}),
    ...(asked.has("assignees") ? { assignees: [] } : {}),
    ...(asked.has("approvals") ? { approvals: [] } : {}),
    ...(asked.has("checklist") ? { checklist: [] } : {}),
    ...(asked.has("recurrence") ? { recurrence: null } : {}),
    tags: asked.has("tags")
      ? []
      : task.tags.filter((tag) => !asked.has(`${TAG_FIELD_PREFIX}${tag.id}`)),
    ...(asked.has("dates") ? { start_date: null, due_date: null } : {}),
    properties: task.properties.filter(
      (each) => !asked.has(`${PROPERTY_FIELD_PREFIX}${each.property_id}`)
    ),
  };
};

/** What was filled in for a change of a task, as the change sends it: its
 *  fields, and the properties it was given beside those it holds. */
export const taskChanges = ({ fields, properties }: Written<TaskRead, TaskUpdate>): TaskUpdate => ({
  ...fields,
  ...(properties.length > 0 ? { properties, merge_properties: true } : {}),
});

/** What a task of `projectId` would leave empty that its page as another of
 *  the project's types requires, with `patch` applied: nothing until the
 *  project's layouts and fields are read, when the server still holds it to
 *  them. */
export const useMissingAsType = (projectId: number, initiativeId: number | null) => {
  const { missing } = useMissingByType(projectId, initiativeId);
  return (task: TaskRead, typeId: number, patch: Partial<TaskUpdate> = {}): string[] =>
    missing(typeId, (key) => TASK_DETAIL.filled?.(task, key, patch) ?? true);
};

/** The same, of a task as a list reads it: what a change of type made to many
 *  tasks at once checks, without reading each one. Until `ready`, it can't
 *  tell, and many tasks have nobody to ask for what each leaves empty. */
export const useListedMissingAsType = (projectId: number, initiativeId: number | null) => {
  const { ready, missing } = useMissingByType(projectId, initiativeId);
  return {
    ready,
    missing: (task: TaskListRead, typeId: number, patch: Partial<TaskUpdate> = {}): string[] =>
      missing(typeId, (key) => filledInList(task, key, patch)),
  };
};

/** What a type's page requires that `filled` says is empty, once the
 *  project's layouts and fields are read (`ready`). */
const useMissingByType = (projectId: number, initiativeId: number | null) => {
  const layouts = useToolLayouts(instanceTarget(Tool.project, projectId)).data;
  const definitions = useOwnedDefinitions({
    initiativeId: initiativeId ?? undefined,
    owner: { kind: "project", id: projectId },
    enabled: initiativeId !== null,
  }).data;
  return {
    ready: Boolean(layouts && definitions),
    missing: (typeId: number, filled: (key: string) => boolean): string[] =>
      layouts && definitions
        ? missingRequired(
            requiredKeys(detailLayoutOf(layouts, "task", typeId) as StoredRegions | null),
            filled,
            definitions
          )
        : [],
  };
};

/** How a listed task reads as filled, as `TASK_DETAIL.filled` reads a whole
 *  one: the list carries whether it has a description and checklist, not
 *  their text. */
const filledInList = filledBy<TaskListRead, TaskUpdate>(
  {
    description: (task, sent) =>
      Object.hasOwn(sent, "description") ? hasText(sent.description) : task.has_description,
    assignees: (task, sent) => hasAny(sentOr(sent, "assignee_ids", task.assignees)),
    approvals: (task, sent) => hasAny(task.approvals) || hasAny(sent.add_approver_ids),
    checklist: (task) => (task.checklist_progress?.total ?? 0) > 0,
    recurrence: (task, sent) => sentOr(sent, "recurrence", task.recurrence) != null,
    tags: (task) => hasAny(task.tags),
    dates: (task, sent) =>
      sentOr(sent, "start_date", task.start_date) != null ||
      sentOr(sent, "due_date", task.due_date) != null,
  },
  (task) => task
);

/** Asks for what a type's page requires before a task becomes one, and makes
 *  the change with it: the task page's own, above its layout. */
const Retyping = createContext<
  ((task: TaskRead, type: TaskTypeRead, keys: string[]) => void) | null
>(null);

/**
 * Holds the question a change of type asks above the layout it changes, so a
 * type whose page leaves out the type picker still keeps what was filled in
 * until the change is saved. The task shows its new type once it is.
 */
const TaskShell = ({ context, children }: { context: TaskLayoutContext; children: ReactNode }) => {
  const { t } = useTranslation("layouts");
  const fill = useFillRequired(TASK_DETAIL);
  const update = useUpdateTask(undefined, "common:error");
  const retype = (task: TaskRead, type: TaskTypeRead, keys: string[]) =>
    fill.ask({
      item: { ...task, task_type_id: type.id, task_type: type },
      context: taskFillContext(context.initiativeId),
      keys,
      title: t("required.retypeTitle", { type: type.name }),
      send: async (written) => {
        // A repeating task's type is its series', so whose it is asked first.
        const scope = task.recurrence
          ? await context.askScope("edit", { tool: "tasks", count: task.series_size })
          : undefined;
        if (scope === null) throw new Error("not sent");
        return update.mutateAsync({
          taskId: task.id,
          data: { task_type_id: type.id, ...taskChanges(written), ...(scope ? { scope } : {}) },
        });
      },
    });
  return (
    <Retyping.Provider value={retype}>
      {children}
      {fill.dialog}
    </Retyping.Provider>
  );
};

/** Which of the project's types the task is. Changing it redraws the page as
 *  the new type lays it out; nothing the task holds is lost, only what the new
 *  page leaves out is not shown. A type whose page requires what the task
 *  leaves empty asks for it first, and the change is sent with it. While the
 *  task is being added, what it starts with follows the type, until the
 *  person changes it. */
const TypeEditor = ({ item: task, label }: EditorProps) => {
  const { readOnly, types, askScope, initiativeId } = useTaskLayout();
  const save = useTaskFieldSave(task, label, askScope);
  const adding = useContext(ItemDraftContext) !== null;
  const missingAs = useMissingAsType(task.project_id, initiativeId);
  const retype = useContext(Retyping);
  if (types.length < 2) return null;
  const options = types.some((type) => type.id === task.task_type_id)
    ? types
    : [...types, task.task_type];
  const edit = (type: TaskTypeRead): TaskEdit => {
    const started = adding ? startedFrom(task, task.task_type, type) : {};
    return {
      patch: { task_type_id: type.id, ...started },
      shows: { task_type_id: type.id, task_type: type, ...started },
    };
  };
  return (
    <FieldFrame label={label} htmlFor="task-type" save={save}>
      <Select
        value={String(task.task_type_id)}
        onValueChange={(selected) => {
          const next = options.find((type) => String(type.id) === selected);
          if (!next || next.id === task.task_type_id) return;
          // One being added draws its whole page, required fields up front.
          const keys = adding || !retype ? [] : missingAs(task, next.id);
          if (keys.length === 0) {
            void save.save(edit(next), edit(task.task_type));
            return;
          }
          retype?.(task, next, keys);
        }}
        disabled={readOnly}
      >
        <SelectTrigger id="task-type">
          <TaskTypeOption type={task.task_type} />
        </SelectTrigger>
        <SelectContent>
          {options.map((type) => (
            <SelectItem key={type.id} value={String(type.id)}>
              <TaskTypeOption type={type} />
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </FieldFrame>
  );
};

const PriorityEditor = ({ item: task, label }: EditorProps) => {
  const { t } = useTranslation("tasks");
  const { readOnly, askScope } = useTaskLayout();
  const save = useTaskFieldSave(task, label, askScope);
  return (
    <FieldFrame label={label} htmlFor="task-priority" save={save}>
      <Select
        value={task.priority}
        onValueChange={(selected) => {
          const priority = selected as TaskPriority;
          void save.save({ patch: { priority }, shows: { priority } });
        }}
        disabled={readOnly}
      >
        <SelectTrigger id="task-priority">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {PRIORITY_ORDER.map((option) => (
            <SelectItem key={option} value={option}>
              <TaskPriorityOption priority={option} label={t(`priority.${option}` as never)} />
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </FieldFrame>
  );
};

const AssigneesEditor = ({ item: task, label }: EditorProps) => {
  const { t } = useTranslation(["tasks", "projects"]);
  const { readOnly, currentUserId, askScope } = useTaskLayout();
  const save = useTaskFieldSave(task, label, askScope);
  const searchMembers = useSearchMembers();
  const saved = task.assignees.map((assignee) => assignee.id);
  // Who is added shows from the draft until the task comes back naming them.
  const edit = (ids: number[]): TaskEdit => ({
    patch: { assignee_ids: ids },
    shows: { assignees: task.assignees.filter((assignee) => ids.includes(assignee.id)) },
  });
  const draft = useFieldDraft(
    saved,
    (ids) =>
      save.save(
        edit(ids),
        ids.length === 0
          ? { patch: { assignee_ids: saved }, shows: { assignees: task.assignees } }
          : undefined
      ),
    sameIds
  );
  return (
    <FieldFrame label={label} save={save}>
      <MemberPicker
        multiple
        searchMembers={searchMembers}
        scope={{ type: "canOpen", tool: Tool.project, id: task.project_id }}
        value={draft.value}
        selected={task.assignees.map(toMember)}
        onChange={draft.edit}
        disabled={readOnly}
        placeholder={t("projects:assignee.searchPlaceholder")}
        emptyMessage={t("taskForm.assigneesEmptyMessage")}
        currentUserId={currentUserId}
      />
    </FieldFrame>
  );
};

const ANSWER_BADGE = {
  [ApprovalAnswer.approved]: "default",
  [ApprovalAnswer.changes_requested]: "warning",
} as const;

/** Who the task asks to approve it, and what each answered. Whoever can change
 *  the task asks; whoever asked, or whoever may share the project, takes one
 *  off, and anyone else who can change it is told who can. The reader asked
 *  answers, with a comment if they like while its conversation is open, until
 *  the task is done. One being added is created asking whoever is picked. */
const ApprovalsEditor = ({ item: task, label }: EditorProps) => {
  const { t } = useTranslation(["projects", "common", "tasks"]);
  const { readOnly, currentUserId, sharesProject, askScope, preview } = useTaskLayout();
  const save = useTaskFieldSave(task, label, askScope);
  const searchMembers = useSearchMembers();
  const answer = useAnswerApproval(task.id);
  const [comment, setComment] = useState("");
  const adding = useContext(ItemDraftContext) !== null;
  const draft = useFieldDraft<number[]>(
    [],
    (ids) => save.save({ patch: { add_approver_ids: ids }, shows: {} }),
    sameIds
  );
  const scope = { type: "canOpen", tool: Tool.project, id: task.project_id } as const;
  const mine = task.approvals.find((approval) => approval.approver?.id === currentUserId);
  const answering = mine !== undefined && task.completed_at === null && !preview;
  // A locked conversation takes no comment, so the answer goes without one
  // until the conversation is known to be open.
  const locked =
    useCommentThreadState(
      { subject_type: ContentKind.task, subject_id: task.id },
      { enabled: answering && !adding }
    ).data?.locked ?? true;
  if (adding) {
    return (
      <FieldFrame label={label} save={save}>
        <MemberPicker
          multiple
          searchMembers={searchMembers}
          scope={scope}
          value={draft.value}
          onChange={draft.edit}
          placeholder={t("approvals.ask")}
          emptyMessage={t("tasks:taskForm.assigneesEmptyMessage")}
          currentUserId={currentUserId}
        />
      </FieldFrame>
    );
  }
  const takesOff = (approval: TaskApprovalRead) =>
    sharesProject ||
    (approval.created_by_kind === ActorKind.member && approval.created_by === currentUserId);
  const send = (given: ApprovalAnswer) =>
    answer.mutate(
      { answer: given, comment: locked ? null : comment.trim() || null },
      { onSuccess: () => setComment("") }
    );
  return (
    <FieldFrame label={label} save={save}>
      <div className="flex flex-col gap-2">
        {task.approvals.map((approval) => {
          const name = approval.approver
            ? getUserDisplayName(approval.approver)
            : t("common:formerMember");
          return (
            <div key={approval.id} className="flex items-center gap-2 text-sm">
              <span className="min-w-0 flex-1 truncate">{name}</span>
              <Badge variant={approval.answer ? ANSWER_BADGE[approval.answer] : "secondary"}>
                {t(`approvals.${approval.answer ?? "waiting"}`)}
              </Badge>
              {readOnly ? null : takesOff(approval) ? (
                <Button
                  variant="ghost"
                  size="icon-sm"
                  aria-label={t("approvals.takeOff", { name })}
                  onClick={() =>
                    void save.save({
                      patch: { remove_approval_ids: [approval.id] },
                      shows: {
                        approvals: task.approvals.filter((each) => each.id !== approval.id),
                      },
                    })
                  }
                >
                  <X />
                </Button>
              ) : (
                <TooltipProvider delayDuration={200}>
                  <Tooltip>
                    <TooltipTrigger asChild>
                      <Info
                        className="size-4 shrink-0 text-muted-foreground"
                        aria-label={t("approvals.whoTakesOff")}
                      />
                    </TooltipTrigger>
                    <TooltipContent>{t("approvals.whoTakesOff")}</TooltipContent>
                  </Tooltip>
                </TooltipProvider>
              )}
            </div>
          );
        })}
        {readOnly || task.completed_at !== null ? null : (
          <MemberPicker
            searchMembers={searchMembers}
            scope={scope}
            value={null}
            onChange={(id) =>
              id === null
                ? undefined
                : void save.save({ patch: { add_approver_ids: [id] }, shows: {} })
            }
            placeholder={t("approvals.ask")}
            emptyMessage={t("tasks:taskForm.assigneesEmptyMessage")}
          />
        )}
        {mine && answering ? (
          <>
            {locked ? null : (
              <Textarea
                value={comment}
                onChange={(event) => setComment(event.target.value)}
                placeholder={t("approvals.comment")}
                aria-label={t("approvals.comment")}
                rows={2}
              />
            )}
            <div className="flex flex-wrap gap-2">
              {[ApprovalAnswer.approved, ApprovalAnswer.changes_requested].map((given) => (
                <Button
                  key={given}
                  size="sm"
                  variant={mine.answer === given ? "default" : "outline"}
                  aria-pressed={mine.answer === given}
                  disabled={answer.isPending}
                  onClick={() => send(given)}
                >
                  {t(
                    given === ApprovalAnswer.approved
                      ? "approvals.approve"
                      : "approvals.requestChanges"
                  )}
                </Button>
              ))}
            </div>
          </>
        ) : null}
      </div>
    </FieldFrame>
  );
};

/** A task's fields' saves, by label, asking which of a series they change. */
const fieldSaves = (task: TaskRead, askScope: TaskLayoutContext["askScope"]) => ({
  useSave: (label: string) => useTaskFieldSave(task, label, askScope),
});

const TagsEditor = ({ item: task, label }: EditorProps) => {
  const { t } = useTranslation("tasks");
  const { readOnly, askScope, initiativeId } = useTaskLayout();
  return (
    <TagsField
      id={task.id}
      label={label}
      tags={task.tags}
      saves={fieldSaves(task, askScope)}
      readOnly={readOnly}
      placeholder={t("taskForm.tagsPlaceholder")}
      initiativeId={initiativeId}
      canOpen={{ tool: Tool.project, id: task.project_id }}
      updatedAt={task.updated_at}
    />
  );
};

const DATE_FIELDS = [
  { key: "start", field: "start_date", label: "taskForm.startDateLabel", id: "task-start-date" },
  { key: "due", field: "due_date", label: "taskForm.dueDateLabel", id: "task-due-date" },
] as const;

type DatePair = Record<(typeof DATE_FIELDS)[number]["key"], string>;

/** The start and due dates, as one control: checked and saved as a pair. */
const DatesEditor = ({ task }: { task: TaskRead }) => {
  const { t } = useTranslation(["tasks", "dates", "common"]);
  const { readOnly, askScope } = useTaskLayout();
  const save = useTaskFieldSave(task, t("taskForm.sections.schedule"), askScope);
  const saved: DatePair = {
    start: toPickerValue(task.start_date),
    due: toPickerValue(task.due_date),
  };
  const inverted = (pair: DatePair) => dateRangeBounds(pair.start, pair.due).isInverted;
  // Only the dates that moved are sent; Undo puts back what was stored.
  const draft = useFieldDraft(
    saved,
    (pair) => {
      const moved = DATE_FIELDS.filter(({ key }) => pair[key] !== saved[key]);
      const at = fromPickerValue;
      const edit: TaskEdit = { patch: {}, shows: {} };
      const undo: TaskEdit = { patch: {}, shows: {} };
      for (const { key, field } of moved) {
        edit.patch[field] = at(pair[key]);
        edit.shows[field] = at(pair[key]);
        undo.patch[field] = task[field];
        undo.shows[field] = task[field];
      }
      return save.save(edit, moved.some(({ key }) => !pair[key]) ? undo : undefined);
    },
    sameJson,
    (pair) => !inverted(pair)
  );
  const range = dateRangeBounds(draft.value.start, draft.value.due);
  const calendarProps = { start: range.startCalendarProps, due: range.endCalendarProps };
  return (
    <FieldFrame
      label={t("taskForm.sections.schedule")}
      save={save}
      changed={draft.changed}
      keys={draft.keys}
    >
      <div className="grid grid-cols-pair gap-4">
        {DATE_FIELDS.map(({ key, label, id }) => (
          <div key={key} className="space-y-2">
            <Label htmlFor={id} className="font-normal text-muted-foreground text-xs">
              {t(label)}
            </Label>
            <DateTimePicker
              id={id}
              value={draft.value[key]}
              onChange={(next) => draft.edit({ ...draft.value, [key]: next })}
              disabled={readOnly}
              placeholder={t("common:optional")}
              calendarProps={calendarProps[key]}
            />
          </div>
        ))}
      </div>
      {range.isInverted ? (
        <p className="text-destructive text-sm" role="alert">
          {t("dates:invalidRange")}
        </p>
      ) : null}
      {/* The reader's own, so it is theirs to set where the task is read-only,
          and there once the task is. */}
      {task.id > 0 ? <TaskReminderField task={task} /> : null}
    </FieldFrame>
  );
};

type Repeat = TaskRecurrenceValue;

const TaskRecurrenceEditor = ({ item: task, label }: EditorProps) => {
  const { readOnly, askScope } = useTaskLayout();
  const save = useTaskFieldSave(task, label, askScope);
  const start = task.due_date ?? task.start_date;
  const saved: Repeat = {
    rule: fromStored(
      task.recurrence,
      start,
      task.recurrence_shift,
      false,
      task.recurrence_strategy === "rolling"
    ),
    strategy: task.recurrence_strategy ?? "fixed",
    limit: task.recurrence_limit ?? null,
  };
  const edit = ({ rule, strategy, limit }: Repeat): TaskEdit => ({
    patch: {
      ...rulePayload(rule),
      recurrence_strategy: rule ? strategy : "fixed",
      recurrence_limit: rule && strategy === "rolling" && isHourlyRule(rule) ? limit : null,
    },
    // The stored rule is the server's to work out from the zone it is sent with.
    shows: rule
      ? { recurrence_strategy: strategy, recurrence_limit: limit }
      : { recurrence: null, recurrence_strategy: "fixed", recurrence_limit: null },
  });
  // A rule this editor cannot show cannot be sent back, so only a rule it can
  // is offered back after it is removed.
  const draft = useFieldDraft(
    saved,
    (repeat) =>
      save.save(
        edit(repeat),
        repeat.rule === null && saved.rule !== "custom"
          ? {
              ...edit(saved),
              shows: {
                recurrence: task.recurrence,
                recurrence_strategy: saved.strategy,
                recurrence_limit: saved.limit,
              },
            }
          : undefined
      ),
    sameJson,
    (repeat) =>
      isValidTaskRecurrence(repeat) && (!isHourlyRule(repeat.rule) || Boolean(task.due_date))
  );
  // Adding the first due date also releases an hourly repeat held until then.
  const revalidateDueDate = useEffectEvent(() => {
    if (isHourlyRule(draft.value.rule)) {
      draft.change(draft.value);
      draft.finish();
    }
  });
  useEffect(() => {
    revalidateDueDate();
  }, [task.due_date]);
  return (
    <FieldFrame label={label} hideLabel save={save} changed={draft.changed} keys={draft.keys}>
      <RecurrenceEditor
        kind="task"
        value={draft.value.rule}
        onChange={(rule) => draft.edit({ ...draft.value, rule })}
        strategy={draft.value.strategy}
        limit={draft.value.limit}
        onTaskChange={draft.edit}
        hasDueDate={Boolean(task.due_date)}
        disabled={readOnly}
        referenceDate={start}
        stored={task.recurrence ? { rule: task.recurrence, shift: task.recurrence_shift } : null}
      />
    </FieldFrame>
  );
};

const Checklist = ({ item: task, label }: EditorProps) => {
  const { readOnly, askScope, initiativeId } = useTaskLayout();
  const save = useTaskFieldSave(task, label, askScope);
  // A task being added keeps its list in the draft, sent with it.
  const adding = useContext(ItemDraftContext) !== null;
  return (
    <TaskChecklist
      taskId={task.id}
      initiativeId={initiativeId}
      items={task.checklist ?? []}
      canEdit={!readOnly}
      onDraftChange={
        adding
          ? (checklist) => void save.save({ patch: { checklist }, shows: { checklist } })
          : undefined
      }
    />
  );
};

/** Who made the task and when. */
const Byline = ({ task }: { task: TaskRead }) => {
  const { t } = useTranslation("tasks");
  const dateLocale = useDateLocale();
  const createdAt = useMemo(() => new Date(task.created_at), [task.created_at]);
  const relative = useRelativeTime(createdAt);
  const actorName = useActorName();
  const creator = task.creator;
  const anonymized = isAnonymizedUser(creator);
  const member = task.created_by_kind === ActorKind.member;
  // A creator who has since left the community is named by id.
  const name = member
    ? getUserDisplayName(creator ?? { id: task.created_by })
    : actorName(task.created_by_kind, task.created_by_install);
  const avatarSrc = creator && !anonymized ? getAvatarSrc(creator) : undefined;
  return (
    <TooltipProvider delayDuration={200}>
      <Tooltip>
        <TooltipTrigger asChild>
          <div className="flex w-fit items-center gap-2 text-muted-foreground text-xs">
            {member ? (
              <Avatar className="h-5 w-5 border text-3xs">
                {avatarSrc ? <AvatarImage src={avatarSrc} alt={name} /> : null}
                <AvatarFallback userId={anonymized ? null : (creator?.id ?? null)}>
                  {getInitialsForUser(creator)}
                </AvatarFallback>
              </Avatar>
            ) : null}
            <span>{t("edit.createdBy", { name, time: relative })}</span>
          </div>
        </TooltipTrigger>
        <TooltipContent>
          {format(createdAt, dateTimePattern("PP", { seconds: true }), { locale: dateLocale })}
        </TooltipContent>
      </Tooltip>
    </TooltipProvider>
  );
};

const Notice = () => {
  const { readOnlyMessage } = useTaskLayout();
  return readOnlyMessage ? (
    <p className="rounded-md border border-border bg-muted/50 px-3 py-2 text-muted-foreground text-sm">
      {readOnlyMessage}
    </p>
  ) : null;
};

// The operations case behind the task; a task that is none shows nothing here.
// Its type can make it a published idea, so the panel asks again when it changes.
const Case = ({ task }: { task: TaskRead }) => {
  const { readOnly } = useTaskLayout();
  return (
    <CasePanel
      key={task.task_type_id}
      taskId={task.id}
      canEdit={!readOnly}
      assigneeIds={task.assignees.map((assignee) => assignee.id)}
    />
  );
};

const Comments = ({ task }: { task: TaskRead }) => {
  const { t } = useTranslation("tasks");
  const { initiativeId } = useTaskLayout();
  const subject = { subject_type: ContentKind.task, subject_id: task.id };
  const query = useComments(subject);
  const cache = useCommentsCache(subject);
  const thread = useCommentThreadState(subject);
  return (
    <>
      {query.isError ? <p className="text-destructive text-sm">{t("edit.commentsError")}</p> : null}
      <CommentSection
        entityType="task"
        entityId={task.id}
        comments={query.data ?? []}
        isLoading={query.isLoading}
        hasOlder={query.hasNextPage}
        isLoadingOlder={query.isFetchingNextPage}
        onLoadOlder={() => void query.fetchNextPage()}
        onCommentCreated={cache.putComment}
        onCommentDeleted={cache.removeComment}
        onCommentUpdated={cache.putComment}
        initiativeId={initiativeId ?? 0}
        locked={thread.data?.locked ?? false}
        canModerate={thread.data?.canModerate ?? false}
      />
    </>
  );
};

/** A task's detail: its fields, its own parts and where it lives. A task is
 *  addressed inside its project, so that is the tool its links refresh. */
export const TASK_DETAIL: InitiativeDetail<TaskRead, TaskLayoutContext, TaskUpdate> = {
  spec: TASK_LAYOUT,
  // Each type of task has its own page, drawn as its shape until it is changed.
  typed: {
    typeOf: (task) => task.task_type_id,
    spec: (task) => taskLayoutFor(task.task_type?.layout_preset),
  },
  fields: taskFields,
  namespaces: ["projects"],
  editors: {
    title: TitleEditor,
    type: TypeEditor,
    description: DescriptionEditor,
    assignees: AssigneesEditor,
    approvals: ApprovalsEditor,
    priority: PriorityEditor,
    recurrence: TaskRecurrenceEditor,
    tags: TagsEditor,
    checklist: Checklist,
  },
  parts: {
    status: (_node, task) => <StatusEditor task={task} />,
    dates: (_node, task) => <DatesEditor task={task} />,
    byline: (_node, task) => <Byline task={task} />,
    notice: () => <Notice />,
    case: (_node, task) => <Case task={task} />,
    comments: (_node, task) => <Comments task={task} />,
  },
  home: (task, context) => ({
    saves: itemSaves(TASK_SAVES, task.id),
    readOnly: context.readOnly,
    initiativeId: context.initiativeId,
    canOpen: { tool: Tool.project, id: task.project_id },
    owner: { kind: "project", id: task.project_id },
    links: {
      entity: { id: task.project_id, initiative_id: task.project?.initiative_id ?? null },
      target: { type: SearchEntityType.task, id: task.id },
      title: task.title,
      layout: "rows",
    },
    actions: context.actions,
  }),
  useExtension: useInitiativeExtension,
  Shell: TaskShell,
  addingParts: ["status", "dates"],
  // The type picks the page the rest is laid out as.
  addingUpFront: ["type"],
  filled: filledBy<TaskRead, TaskUpdate>(
    {
      description: (task, sent) => hasText(sentOr(sent, "description", task.description)),
      assignees: (task, sent) => hasAny(sentOr(sent, "assignee_ids", task.assignees)),
      approvals: (task, sent) => hasAny(task.approvals) || hasAny(sent.add_approver_ids),
      checklist: (task, sent) => hasAny(sentOr(sent, "checklist", task.checklist)),
      recurrence: (task, sent) => sentOr(sent, "recurrence", task.recurrence) != null,
      tags: (task, sent) => hasAny(sentOr(sent, "tags", task.tags)),
      // Either date fills them.
      dates: (task, sent) =>
        sentOr(sent, "start_date", task.start_date) != null ||
        sentOr(sent, "due_date", task.due_date) != null,
    },
    (task) => task
  ),
  // A task held for an approval says by whom, wherever its layout leaves the
  // field out.
  keepsShown: (task) => (task.approvals.length > 0 ? ["approvals"] : []),
};

/** A task not yet added to `projectId`, in `status` and of `type`, as its
 *  detail draws it while it is. */
export const blankTask = (
  projectId: number,
  status: TaskStatusRead,
  type: TaskTypeRead
): TaskRead => ({
  id: 0,
  project_id: projectId,
  title: "",
  ...startsWith(type),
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
  series_id: null,
  series_size: 0,
  task_status_id: status.id,
  task_status: status,
  task_type_id: type.id,
  task_type: type,
  created_at: "",
  updated_at: "",
  completed_at: null,
  position: 0,
  archived_at: null,
  created_by: null,
  created_by_kind: ActorKind.system,
  created_by_install: null,
  creator: null,
  assignees: [],
  approvals: [],
  comment_count: 0,
  blocked_by_open_count: 0,
  project: null,
  checklist: [],
  checklist_progress: null,
  parent: null,
  subtask_progress: null,
  tags: [],
  properties: [],
});
