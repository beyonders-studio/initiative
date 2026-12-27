/**
 * An item's history as people read it: its revisions run into versions, what
 * a version changed, and what the item held at one.
 *
 * Nothing here is stored. The server keeps revisions, newest first, a page at
 * a time; versions, and what the item held at one, are worked out from the
 * pages read so far, so a page read later only adds to them.
 */

import type { RevisionRead } from "@/api/generated/initiativeAPI.schemas";
import type { SignatureValue } from "@/ui/properties/propertyHelpers";

import { isBodySave } from "./bodies";

/** Revisions no further apart than this run into one version. */
export const VERSION_GAP_MS = 30 * 60_000;

type Row = Readonly<Record<string, unknown>>;

/** The item a history is of: what it is kept as, and its id. */
export type ItemRef = { kind: string; id: number };

/** Back-to-back revisions of the item, shown as one. */
export interface Version {
  /** Its newest revision's: what it is named on, and restored to. */
  id: number;
  /** Its revisions, newest first. */
  revisions: RevisionRead[];
  /** When its newest revision was made. */
  at: string;
  /** Everyone who made one of them, newest first. */
  editors: number[];
  /** The plug-ins that made one. */
  installs: number[];
  /** Whether one was made by nobody: the community's own sweep. */
  swept: boolean;
  name: string | null;
}

/** Revisions (newest first) as one version. */
export const versionOf = (revisions: RevisionRead[]): Version => {
  const editors = new Set<number>();
  const installs = new Set<number>();
  let swept = false;
  for (const revision of revisions) {
    if (revision.install_id !== null) installs.add(revision.install_id);
    else if (revision.editors.length === 0) swept = true;
    else for (const editor of revision.editors) editors.add(editor);
  }
  const [newest] = revisions;
  return {
    id: newest.id,
    revisions,
    at: newest.occurred_at,
    editors: [...editors],
    installs: [...installs],
    swept,
    name: newest.name,
  };
};

/**
 * `revisions` (newest first) as versions: back-to-back revisions with no gap
 * over {@link VERSION_GAP_MS} are one. A named revision ends its version, so
 * a name stays on the version it was given to as more edits follow it.
 */
export const groupVersions = (revisions: readonly RevisionRead[]): Version[] => {
  const versions: Version[] = [];
  let run: RevisionRead[] = [];
  for (const revision of revisions) {
    const after = run.at(-1);
    if (
      after &&
      (revision.name !== null ||
        Date.parse(after.occurred_at) - Date.parse(revision.occurred_at) > VERSION_GAP_MS)
    ) {
      versions.push(versionOf(run));
      run = [];
    }
    run.push(revision);
  }
  if (run.length) versions.push(versionOf(run));
  return versions;
};

/** One step of a comparison between two points of a body's history: a
 *  version's saves of the body between them, the body after them, and who
 *  made them. */
export interface Step {
  /** The newest of its saves, whose body is the body after it. */
  revision: number;
  who: Pick<Version, "editors" | "installs" | "swept">;
}

/**
 * The steps from revision `from` (left out) up to revision `to`, oldest
 * first: one for each version (`versions`, newest first) with saves of the
 * body between them. A version several people saved is one step, theirs
 * together.
 */
export const stepsBetween = (versions: readonly Version[], from: number, to: number): Step[] =>
  versions
    .flatMap((version) => {
      const saves = version.revisions.filter(
        (revision) => isBodySave(revision) && revision.id > from && revision.id <= to
      );
      if (!saves.length) return [];
      const { editors, installs, swept } = versionOf(saves);
      return [{ revision: saves[0].id, who: { editors, installs, swept } }];
    })
    .reverse();

/** The versions someone named. */
export const namedVersions = (versions: readonly Version[]): Version[] =>
  versions.filter((version) => version.name !== null);

/** The table the item is kept in, as its own revisions name it; undefined
 *  until one of them is read. */
export const itemTableIn = (revisions: readonly RevisionRead[]): string | undefined =>
  revisions.find((revision) => revision.source_row === null)?.source;

/** Something filed on the item that came or went: a tag or a link's other
 *  end, a person on it, a file in a collection or the collection it is in. */
export interface Filed {
  /** The table the row is in. */
  source: string;
  /** What it names: its kind (`tag`, `task`, `user`, …) and id. */
  kind: string;
  id: number;
  /** How a link links them (`relationship_type`). */
  relation?: string;
  /** Whether it was there before the first of the revisions, and after the last. */
  was: boolean;
  is: boolean;
}

/** One uploaded version of a file, added or deleted. */
export interface Upload {
  /** The version's own id, which opens it while it is kept. */
  id: number | null;
  number: number | null;
  filename: string | null;
  added: boolean;
}

/** What the server records the item going into the trash or the archive,
 *  or out of draft, and coming back, as: actions rather than columns that
 *  moved. */
export const LIFECYCLE_ACTIONS = [
  "trashed",
  "restored",
  "archived",
  "unarchived",
  "published",
  "unpublished",
] as const;
export type LifecycleAction = (typeof LIFECYCLE_ACTIONS)[number];

const isLifecycle = (action: string): action is LifecycleAction =>
  (LIFECYCLE_ACTIONS as readonly string[]).includes(action);

/** What some revisions changed, taken together: each thing's first state and
 *  its last, so a change made and then taken back is no change. */
export interface Changes {
  /** The item was made in them. */
  created: boolean;
  /** Its body (a document's words, a spreadsheet's cells, a drawing) was
   *  saved in them. */
  edited: boolean;
  /** It went into the trash or the archive, or out of draft, or came back, in
   *  the order it did. */
  lifecycle: LifecycleAction[];
  /** Each of the item's own columns that moved, before and after. */
  fields: Map<string, { from: unknown; to: unknown }>;
  /** Each thing filed on it that came or went, by what it names. */
  filed: Map<string, Filed>;
  /** Each property value that changed, by its property's id: what it held
   *  before and after, null for none. */
  properties: Map<number, { from: unknown; to: unknown }>;
  /** Each tag's value that changed, by the tag's id, as `properties`: null
   *  where it held none or the tag was not on it, which `filed` tells. */
  tags: Map<number, { from: unknown; to: unknown }>;
  uploads: Upload[];
  /** Whether a row of it drawn nowhere here changed. */
  other: boolean;
}

/** The rows people are filed on an item in, and what its read holds them
 *  as and its update calls them. */
export const PEOPLE_ON: Readonly<Record<string, { read: string; patch: string }>> = {
  task_assignees: { read: "assignees", patch: "assignee_ids" },
  calendar_event_attendees: { read: "attendees", patch: "attendee_ids" },
};

/** The columns a property value is kept in, one for each type of value. */
const VALUE_COLUMNS = [
  "value_text",
  "value_number",
  "value_boolean",
  "value_date",
  "value_datetime",
  "value_user_id",
  "value_file_id",
  "value_json",
] as const;

const same = (a: unknown, b: unknown): boolean => JSON.stringify(a) === JSON.stringify(b);

/** A value row's value: the one value column it fills, null for none. A
 *  signing alone keeps a name and a time together, and reads back as the
 *  server reads a signature. */
const heldValue = (row: Row): unknown =>
  typeof row.value_text === "string" && typeof row.value_datetime === "string"
    ? ({
        user: typeof row.value_user_id === "number" ? { id: row.value_user_id } : null,
        name: row.value_text,
        signed_at: row.value_datetime,
      } satisfies SignatureValue)
    : (VALUE_COLUMNS.map((column) => row[column]).find((value) => value != null) ?? null);

/** An update's moves, `[column, old, new]`. */
const movesOf = (revision: RevisionRead): [string, unknown, unknown][] =>
  Object.entries(revision.changes ?? {}).flatMap(([column, pair]) =>
    Array.isArray(pair) ? [[column, pair[0], pair[1]] as [string, unknown, unknown]] : []
  );

/** A row as it stood before an update moved it. */
const before = (revision: RevisionRead, row: Row): Row => ({
  ...row,
  ...Object.fromEntries(movesOf(revision).map(([column, old]) => [column, old])),
});

const numberIn = (row: Row, column: string): number | null => {
  const value = row[column];
  return typeof value === "number" ? value : null;
};

/** What a revision of a row filed on `item` says came or went, or null for a
 *  row that names nothing here: whether it was there before, and is after. */
const filedBy = (revision: RevisionRead, row: Row, item: ItemRef): Filed | null => {
  const { source, action } = revision;
  const there = { was: action === "deleted", is: action === "created" };
  if (source === "relationships") {
    // The end that is not this item.
    const side = row.source_type === item.kind && row.source_id === item.id ? "target" : "source";
    const kind = row[`${side}_type`];
    const id = numberIn(row, `${side}_id`);
    if (typeof kind !== "string" || id === null) return null;
    return {
      source,
      kind,
      id,
      relation: typeof row.relationship_type === "string" ? row.relationship_type : undefined,
      ...there,
      // A link a person takes back stays, marked as taken back, and one made
      // another kind was there all along.
      ...(action === "updated" && {
        was: before(revision, row).removed_at == null,
        is: row.removed_at == null,
      }),
    };
  }
  if (source === "tag_values") {
    const id = numberIn(row, "tag_id");
    return id === null ? null : { source, kind: "tag", id, ...there };
  }
  if (Object.hasOwn(PEOPLE_ON, source)) {
    const id = numberIn(row, "user_id");
    return id === null ? null : { source, kind: "user", id, ...there };
  }
  if (source === "collection_files") {
    const kind = item.kind === "collection" ? "file" : "collection";
    const id = numberIn(row, `${kind}_id`);
    return id === null ? null : { source, kind, id, ...there };
  }
  return null;
};

/** What `revisions` (newest first, as they are read) changed on `item`,
 *  taken together oldest first. */
export const changesIn = (revisions: readonly RevisionRead[], item: ItemRef): Changes => {
  const changes: Changes = {
    created: false,
    edited: false,
    lifecycle: [],
    fields: new Map(),
    filed: new Map(),
    properties: new Map(),
    tags: new Map(),
    uploads: [],
    other: false,
  };
  for (const revision of [...revisions].reverse()) {
    const { source, action, source_row: row } = revision;
    if (row === null) {
      if (action === "created") changes.created = true;
      if (isBodySave(revision)) changes.edited = true;
      if (isLifecycle(action)) changes.lifecycle.push(action);
      for (const [column, from, to] of movesOf(revision)) {
        const first = changes.fields.get(column);
        changes.fields.set(column, { from: first ? first.from : from, to });
      }
      continue;
    }
    if (source === "property_values" || source === "tag_values") {
      const tag = source === "tag_values";
      const id = numberIn(row, tag ? "tag_id" : "property_id");
      if (id === null) continue;
      const [from, to] =
        action === "created"
          ? [null, heldValue(row)]
          : action === "deleted"
            ? [heldValue(row), null]
            : [heldValue(before(revision, row)), heldValue(row)];
      const values = tag ? changes.tags : changes.properties;
      const first = values.get(id);
      values.set(id, { from: first ? first.from : from, to });
      // A tag that came or went is filed on it too; one whose value moved
      // stayed.
      if (!tag || action === "updated") continue;
    }
    if (source === "file_versions") {
      if (action !== "updated") {
        changes.uploads.push({
          id: numberIn(row, "id"),
          number: numberIn(row, "version_number"),
          filename: typeof row.original_filename === "string" ? row.original_filename : null,
          added: action === "created",
        });
      }
      continue;
    }
    const filed = filedBy(revision, row, item);
    if (!filed) {
      changes.other = true;
      continue;
    }
    const key = `${filed.source}:${filed.kind}:${filed.id}`;
    const first = changes.filed.get(key);
    if (!first && filed.was && filed.is) changes.other = true;
    changes.filed.set(key, { ...filed, was: first?.was ?? filed.was });
  }
  // What came back as it was is no change.
  for (const [column, { from, to }] of changes.fields) {
    if (same(from, to)) changes.fields.delete(column);
  }
  for (const [key, end] of changes.filed) if (end.was === end.is) changes.filed.delete(key);
  for (const values of [changes.properties, changes.tags]) {
    for (const [id, { from, to }] of values) if (same(from, to)) values.delete(id);
  }
  return changes;
};

/** What the item held at a version: what each change made after it moved. */
export interface Held {
  /** Each of the item's own columns moved since, at what it held. */
  fields: Record<string, unknown>;
  /** What was filed on it then and is not now, and what is now and was not. */
  filed: Filed[];
  /** Each property value changed since, at what it held: null for none. */
  properties: Map<number, unknown>;
  /** Each tag's value changed since, at what it held: null where it held
   *  none or the tag was not on it, which `filed` tells. */
  tags: Map<number, unknown>;
}

/** What `item` held at `version`, from its revisions read so far (newest
 *  first): every one after it is among them. */
export const heldAt = (
  revisions: readonly RevisionRead[],
  version: Pick<Version, "id">,
  item: ItemRef
): Held => {
  const since = changesIn(
    revisions.filter((revision) => revision.id > version.id),
    item
  );
  return {
    fields: Object.fromEntries([...since.fields].map(([column, { from }]) => [column, from])),
    filed: [...since.filed.values()],
    properties: new Map([...since.properties].map(([property, { from }]) => [property, from])),
    tags: new Map([...since.tags].map(([tag, { from }]) => [tag, from])),
  };
};

/** A set of ids (tags, people) as it was, from what it is now and what came
 *  and went since; null where none of what `matches` names moved. */
export const setAt = (
  current: readonly number[],
  filed: readonly Filed[],
  matches: (end: Filed) => boolean
): number[] | null => {
  const moved = filed.filter(matches);
  if (!moved.length) return null;
  const ids = new Set(current);
  for (const end of moved) {
    if (end.was) ids.add(end.id);
    else ids.delete(end.id);
  }
  return [...ids];
};

/** Whether a filed end is a tag on the item. */
export const isTag = (end: Filed): boolean => end.source === "tag_values";
