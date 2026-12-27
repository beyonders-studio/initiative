/**
 * The details the layout editor lays out: a project's task, the initiative
 * calendar's event and a collection's file; and the presets each tool's lists
 * offer, with its own filter controls. Each says what kind of detail it is, what the editor calls
 * it and its parts, what its fields are, whether plug-ins draw on it, and
 * draws itself with one of its own while it is laid out.
 */

import { MoreHorizontal } from "lucide-react";
import { useMemo } from "react";
import { useTranslation } from "react-i18next";

import {
  type CollectionFileSummary,
  type CollectionRead,
  FileKind,
  type PropertySummary,
  type TaskTypeRead,
  Tool,
} from "@/api/generated/initiativeAPI.schemas";
import records from "@/api/generated/tools.json";
import { useScopePrompt } from "@/components/recurrence/OccurrenceScopeDialog";
import { TaskFilters } from "@/components/tasks/TaskFilters";
import { TaskStatusPriorityFilters } from "@/components/tasks/TaskStatusPriorityFilters";
import { useAuth } from "@/hooks/useAuth";
import { useCalendarEntries } from "@/hooks/useCalendarEntries";
import { useCalendarEvent } from "@/hooks/useCalendarEvents";
import { usePost, usePostsFeed } from "@/hooks/usePosts";
import { useTask, useTasks } from "@/hooks/useTasks";
import { type CalendarFilters, EMPTY_CALENDAR_FILTERS } from "@/lib/filters/calendarFilters";
import { buildTaskListParams, EMPTY_TASK_FILTERS } from "@/lib/filters/taskFilters";
import { EVENT_DETAIL } from "@/lib/layouts/eventLayout";
import { CALENDAR_PRESETS } from "@/lib/layouts/events";
import { FILE_DETAIL } from "@/lib/layouts/fileLayout";
import { collectionFileFields } from "@/lib/layouts/files";
import { POST_DETAIL } from "@/lib/layouts/postLayout";
import { TASK_DETAIL } from "@/lib/layouts/taskLayout";
import { TASK_PRESETS, taskLayoutFor } from "@/lib/layouts/tasks";
import { resolveUploadUrl } from "@/lib/uploadUrl";
import type { TranslateFn } from "@/types/i18n";
import { Button } from "@/ui/button";
import { type DetailKind, DetailLayoutView } from "@/ui/layouts/DetailLayoutView";
import type { StoredRegions } from "@/ui/layouts/detailLayout";
import type { EditableDetail } from "@/ui/layouts/LayoutEditor";
import type { PickerForm } from "@/ui/layouts/LayoutOutline";
import { editablePresets } from "@/ui/layouts/LayoutPresets";
import type { LayoutNode } from "@/ui/layouts/tree";
import { PropertyFilter } from "@/ui/properties/PropertyFilter";
import type { PropertyInputProps } from "@/ui/properties/PropertyInput";
import type { PropertyDefinition } from "@/ui/properties/propertyHelpers";

import { TaskSortPicker } from "./TaskSortPicker";
import type { LayoutProject } from "./taskLists";

/** The forms a detail of `kind` can ask about its item: those given, where
 *  the backend lays out a form part on that kind of page. */
const formsOn = (kind: string, forms: PickerForm[]) =>
  (records.detail_parts as Record<string, string[]>)[kind]?.includes("form") ? forms : undefined;

/** A detail's words, kept under `key` in the layouts namespace. */
const wordsOf = (key: string): EditableDetail["words"] => ({
  name: `layouts:${key}.name`,
  help: `layouts:${key}.help`,
  shipped: `layouts:${key}.shipped`,
  titleHelp: `layouts:${key}.titleHelp`,
  hiddenHelp: `layouts:${key}.hiddenHelp`,
  parts: `layouts:${key}.`,
});

/** The detail tree's regions, as a detail draws them. */
export const regionsOf = (tree: LayoutNode): StoredRegions => ({
  header: tree.children?.[0]?.children ?? [],
  main: tree.children?.[1]?.children ?? [],
  side: tree.children?.[2]?.children ?? [],
});

/** What a detail's menu is drawn as, where nothing in it is used. */
export const ActionsPreview = () => (
  <Button type="button" variant="outline" size="icon" tabIndex={-1} aria-hidden>
    <MoreHorizontal className="h-4 w-4" />
  </Button>
);

const noop = () => {};

// A preview is never left with a draft open: nothing in it is saved.
const LEFT = { current: true };

/** A detail drawn with `item`, one of its own, laid out as `tree` says; or,
 *  once there is none to draw it with, `empty`. */
const ItemPreview = <I extends { id: number; properties: PropertySummary[] }, C, P>({
  detail,
  tree,
  item,
  none,
  empty,
  context,
}: {
  detail: DetailKind<I, C, P>;
  tree: LayoutNode;
  item: I | undefined;
  none: boolean;
  empty: string;
  context: (item: I) => C;
}) => {
  const t = useTranslation("layouts").t as TranslateFn;
  const layout = useMemo(() => regionsOf(tree), [tree]);
  if (item) {
    return (
      <DetailLayoutView
        detail={detail}
        item={item}
        layout={layout}
        editing
        context={context(item)}
      />
    );
  }
  return none ? <p className="text-muted-foreground text-sm">{t(empty)}</p> : null;
};

/** A task type's page drawn with the project's first task of that type, or
 *  its first task, shown as that type, where none is. */
const TaskPreview = ({
  project,
  type,
  tree,
}: {
  project: LayoutProject;
  type: TaskTypeRead;
  tree: LayoutNode;
}) => {
  const { t } = useTranslation("layouts");
  const { user } = useAuth();
  const scopePrompt = useScopePrompt();
  const ofTypeParams = useMemo(
    () => ({
      ...buildTaskListParams(
        { ...EMPTY_TASK_FILTERS, type_ids: [type.id] },
        { projectId: project.id }
      ),
      page_size: 1,
    }),
    [project.id, type.id]
  );
  const anyParams = useMemo(
    () => ({ ...buildTaskListParams(EMPTY_TASK_FILTERS, { projectId: project.id }), page_size: 1 }),
    [project.id]
  );
  const ofType = useTasks(ofTypeParams);
  const any = useTasks(anyParams, {
    enabled: ofType.isSuccess && ofType.data.items.length === 0,
  });
  const listed = ofType.data?.items.length ? ofType : any;
  const first = listed.data?.items[0]?.id ?? null;
  const read = useTask(first).data;
  const item = useMemo(
    () => (read ? { ...read, task_type_id: type.id, task_type: type } : undefined),
    [read, type]
  );
  return (
    <ItemPreview
      detail={TASK_DETAIL}
      tree={tree}
      item={item}
      none={listed.isSuccess && first === null}
      empty="noTasks"
      context={() => ({
        readOnly: false,
        // Drawn here so it can be placed; a reader sees it only when they
        // cannot change the task.
        readOnlyMessage: t("noticePreview"),
        statuses: project.statuses,
        types: project.types,
        initiativeId: project.initiativeId,
        currentUserId: user?.id,
        askScope: scopePrompt.ask,
        actions: <ActionsPreview />,
        leaving: LEFT,
        preview: true,
      })}
    />
  );
};

const YEAR = 365 * 24 * 60 * 60 * 1000;

/** The event's detail drawn with the first of the initiative's events within
 *  a year either side of today. */
const EventPreview = ({ initiativeId, tree }: { initiativeId: number; tree: LayoutNode }) => {
  const params = useMemo(() => {
    const now = Date.now();
    return {
      initiative_id: initiativeId,
      include_tasks: false,
      start_after: new Date(now - YEAR).toISOString(),
      start_before: new Date(now + YEAR).toISOString(),
    };
  }, [initiativeId]);
  const listed = useCalendarEntries(params);
  const first = listed.data?.events[0]?.id ?? null;
  return (
    <ItemPreview
      detail={EVENT_DETAIL}
      tree={tree}
      item={useCalendarEvent(first).data}
      none={listed.isSuccess && first === null}
      empty="noEvents"
      context={(event) => ({
        readOnly: false,
        initiativeId,
        occurrence: undefined,
        occurrenceStart: event.start_at,
        shownStart: event.start_at,
        shownEnd: event.end_at,
        askScope: async () => null,
        onMoved: noop,
        onShifted: noop,
        leaving: LEFT,
        actions: <ActionsPreview />,
        preview: true,
      })}
    />
  );
};

/** The notice detail drawn with the initiative's first notice. */
const PostPreview = ({ initiativeId, tree }: { initiativeId: number; tree: LayoutNode }) => {
  const feed = usePostsFeed({ initiative_id: initiativeId });
  const listed = feed.data?.pages[0]?.items[0];
  // Its own read carries the plug-ins' values, which the board's list does not.
  const read = usePost(listed?.id ?? null, { placeholderData: listed });
  return (
    <ItemPreview
      detail={POST_DETAIL}
      tree={tree}
      item={read.data ?? listed}
      none={feed.isSuccess}
      empty="postDetail.noItems"
      context={() => ({ canEdit: true, canPin: false, preview: true })}
    />
  );
};

/** A project's task pages, one per task type, in the types' order, each
 *  drawn as its type's shape until it is changed, given the `forms` a page
 *  could ask. */
export const taskDetails = (project: LayoutProject, forms: PickerForm[]): EditableDetail[] =>
  project.types.map((type) => ({
    spec: taskLayoutFor(type.layout_preset),
    taskTypeId: type.id,
    typeName: type.name,
    words: {
      name: "layouts:typedTaskLayout",
      help: "layouts:detailHelp",
      shipped: "layouts:shipped",
      titleHelp: "layouts:detailTitleHelp",
      hiddenHelp: "layouts:hiddenHelp",
      parts: "layouts:",
    },
    fields: (definitions, plugins) =>
      TASK_DETAIL.fields([...project.properties, ...definitions], plugins),
    preview: (tree) => <TaskPreview project={project} type={type} tree={tree} />,
    forms: formsOn(TASK_DETAIL.spec.kind, forms),
    properties: true,
  }));

/** The initiative calendar's event detail, which every event in it shares,
 *  given the `forms` its page could ask. */
export const eventDetail = (initiativeId: number, forms: PickerForm[]): EditableDetail => ({
  spec: EVENT_DETAIL.spec,
  words: wordsOf("eventDetail"),
  fields: EVENT_DETAIL.fields,
  preview: (tree) => <EventPreview initiativeId={initiativeId} tree={tree} />,
  forms: formsOn(EVENT_DETAIL.spec.kind, forms),
  properties: true,
});

/** A file's page in a collection drawn where the collection opens it: a
 *  picture's in the panel beside it, as the lightbox has it, and any other
 *  file's in the sheet beside the wall. */
const FilePreview = ({
  collection,
  file,
  loaded,
  tree,
}: {
  collection: CollectionRead;
  file: CollectionFileSummary | undefined;
  loaded: boolean;
  tree: LayoutNode;
}) => {
  const page = (
    <div className="@container">
      <ItemPreview
        detail={FILE_DETAIL}
        tree={tree}
        item={file}
        none={loaded}
        empty="fileDetail.noItems"
        context={() => ({ collection })}
      />
    </div>
  );
  const picture = file?.kind === FileKind.image ? resolveUploadUrl(file.file_url) : null;
  if (!picture) return <div className="max-w-md">{page}</div>;
  return (
    <div className="flex canvas-md:flex-row flex-col overflow-hidden rounded-md">
      <div className="flex min-h-64 flex-1 items-center justify-center bg-black p-4">
        <img src={picture} alt={file?.name} className="max-h-96 max-w-full object-contain" />
      </div>
      <div className="canvas-md:w-80 shrink-0 border bg-background p-4">{page}</div>
    </div>
  );
};

/** A file opened from a collection, drawn with `first`, the first of its
 *  files, once they are `loaded`, given the `forms` its page could ask. Its
 *  fields are the collection's lists'. */
export const fileDetail = (
  collection: CollectionRead,
  first: CollectionFileSummary | undefined,
  loaded: boolean,
  forms: PickerForm[]
): EditableDetail => ({
  spec: FILE_DETAIL.spec,
  words: wordsOf("fileDetail"),
  fields: (definitions) => collectionFileFields(collection.file_properties, definitions),
  preview: (tree) => (
    <FilePreview collection={collection} file={first} loaded={loaded} tree={tree} />
  ),
  forms: formsOn(FILE_DETAIL.spec.kind, forms),
});

/** The initiative's notice detail, which every notice in it shares, given
 *  the `forms` its page could ask. */
export const postDetail = (initiativeId: number, forms: PickerForm[]): EditableDetail => ({
  spec: POST_DETAIL.spec,
  words: wordsOf("postDetail"),
  fields: POST_DETAIL.fields,
  preview: (tree) => <PostPreview initiativeId={initiativeId} tree={tree} />,
  forms: formsOn(POST_DETAIL.spec.kind, forms),
});

/** A project's lists' presets: its tasks' filters, and a table's sort. */
export const taskPresets = (project: LayoutProject) =>
  editablePresets({
    kind: TASK_PRESETS,
    empty: EMPTY_TASK_FILTERS,
    controls: (value, onChange) => (
      <TaskFilters
        scope={{
          kind: "project",
          memberScope: { type: "canOpen", tool: Tool.project, id: project.id },
          statuses: project.statuses,
          types: project.types,
          initiativeId: project.initiativeId,
          projectId: project.id,
        }}
        value={value}
        onChange={onChange}
      />
    ),
    sortControls: (list, value, onChange, fields) =>
      list === "table" ? (
        <TaskSortPicker value={value} onChange={onChange} fields={fields} />
      ) : null,
  });

/** The initiative calendar's presets: what its tasks are, and the properties
 *  its events and tasks carry (the initiative's `definitions`), as its page
 *  filters them. */
export const calendarPresets = (
  definitions: PropertyDefinition[],
  input: Pick<PropertyInputProps, "appendOption" | "searchMembers">
) =>
  editablePresets<CalendarFilters>({
    kind: CALENDAR_PRESETS,
    empty: EMPTY_CALENDAR_FILTERS,
    controls: (value, onChange) => (
      <div className="space-y-4">
        <TaskStatusPriorityFilters
          statusFilters={value.status_categories}
          onStatusChange={(status_categories) => onChange({ ...value, status_categories })}
          priorityFilters={value.priorities}
          onPriorityChange={(priorities) => onChange({ ...value, priorities })}
        />
        <PropertyFilter
          value={value.properties}
          onChange={(properties) => onChange({ ...value, properties })}
          definitions={definitions}
          appendOption={input.appendOption}
          searchMembers={input.searchMembers}
        />
      </div>
    ),
  });

/** What each tool the whole initiative shares lays out: its item's detail,
 *  given the forms its page could ask, and the presets its list offers where
 *  it has one. */
export const SHARED_LAYOUTS: Partial<
  Record<
    Tool,
    {
      detail: (initiativeId: number, forms: PickerForm[]) => EditableDetail;
      presets?: typeof calendarPresets;
    }
  >
> = {
  [Tool.calendar]: { detail: eventDetail, presets: calendarPresets },
  [Tool.post]: { detail: postDetail },
};
