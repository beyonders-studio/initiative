/**
 * What a version changed, drawn as content: each of the item's fields that
 * moved under its name, what it held before and after, and each thing filed
 * on it that came or went as a short sentence. Nothing here is a control.
 */

import { ArrowRight } from "lucide-react";
import { Fragment, type ReactNode, useCallback, useMemo } from "react";
import { Trans, useTranslation } from "react-i18next";

import {
  ActorKind,
  MetadataType,
  type PropertySummary,
  type RevisionRead,
} from "@/api/generated/initiativeAPI.schemas";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useActorName } from "@/hooks/useActorName";
import { useCommunities } from "@/hooks/useCommunities";
import { useFieldCatalog } from "@/hooks/useFieldCatalog";
import { useFileVersions } from "@/hooks/useFiles";
import { type HistoryItem, itemField } from "@/hooks/useHistory";
import { useListedInitiative } from "@/hooks/useInitiatives";
import { useMentionedPerson } from "@/hooks/useMentionedPeople";
import { useProjectTaskStatuses, useProjectTaskTypes } from "@/hooks/useProjects";
import { useOwnedDefinitions } from "@/hooks/useProperties";
import { useReferenceTitle } from "@/hooks/useSmartChips";
import { useTags } from "@/hooks/useTags";
import { resolveFileVersionDownloadUrl, resolveUploadUrl } from "@/lib/uploadUrl";
import { getUserDisplayName } from "@/lib/userDisplay";
import { type FilterFieldSpec, optionLabelKey } from "@/lib/widgets/conditions";
import type { TranslateFn } from "@/types/i18n";
import { formatDate, formatDateTime } from "@/ui/lib/formatDate";
import { listFormat, numberFormat } from "@/ui/lib/intl";
import { PropertyValueCell } from "@/ui/properties/PropertyValueCell";
import type { MetadataOwner } from "@/ui/properties/propertyHelpers";
import { fromStored, summarizeRecurrence } from "@/ui/recurrence/recurrence";

import { textOf } from "./bodies";
import { changesIn, type Filed, itemTableIn, type Upload, type Version } from "./versions";

/** What one of the item's own columns is called, or nothing for one the
 *  history leaves out: bookkeeping nobody edits. */
export type ColumnLabel = (column: string) => string | undefined;

/**
 * What the item's columns are called: by `own` where its kind names them
 * itself (a plug-in's declared fields), else as the app already words the
 * field (its groupings, its filters), else as the history does. A column
 * none of them names is left out.
 */
export const useColumnLabel = (own?: ColumnLabel): ColumnLabel => {
  const { t } = useTranslation(["history", "layouts", "dashboards"]);
  return useCallback(
    (column: string) => {
      const named = own?.(column);
      if (named !== undefined) return named || undefined;
      const keys = [
        `layouts:groupings.fields.${column}`,
        `dashboards:filterField.${column}`,
        `history:fields.${column}`,
      ];
      return (
        (t as unknown as (keys: string[], options: object) => string)(keys, {
          defaultValue: "",
        }) || undefined
      );
    },
    [own, t]
  );
};

/** The pieces of a list, joined as the reader's language joins them ("A, B
 *  and C"), where a piece may be drawn rather than written. */
const Joined = ({ items }: { items: ReactNode[] }) => {
  const { i18n } = useTranslation();
  const parts = listFormat(i18n.language, { type: "conjunction" }).formatToParts(
    items.map((_, index) => String(index))
  );
  return (
    <>
      {parts.map((part, index) =>
        part.type === "element" ? (
          // biome-ignore lint/suspicious/noArrayIndexKey: the parts are the list's own order
          <Fragment key={index}>{items[Number(part.value)]}</Fragment>
        ) : (
          part.value
        )
      )}
    </>
  );
};

/** Somebody a history names: by their name in this community, or as a
 *  former member once it says it has nobody by that id. */
export const PersonName = ({ id }: { id: number }) => {
  const { t } = useTranslation("common");
  const { person, ready } = useMentionedPerson(id);
  if (person) return <>{getUserDisplayName(person)}</>;
  return ready ? <>{t("formerMember")}</> : <span className="animate-pulse">…</span>;
};

/** Who made a version or a revision: its people, its plug-ins by name, and
 *  the community for what its own sweep did. */
export const Who = ({
  editors,
  installs,
  swept,
}: Pick<Version, "editors" | "installs" | "swept">) => {
  const { t } = useTranslation("history");
  const actorName = useActorName();
  const { activeCommunity } = useCommunities();
  return (
    <Joined
      items={[
        ...editors.map((id) => <PersonName key={`person:${id}`} id={id} />),
        ...installs.map((id) => actorName(ActorKind.plugin, id)),
        ...(swept ? [activeCommunity?.name ?? t("who.community")] : []),
      ]}
    />
  );
};

/** A thing a change names, by its name now, or by its kind where it cannot
 *  be read. */
const ThingName = ({ kind, id }: { kind: string; id: number }) => {
  const { t } = useTranslation(["trash", "history"]);
  const title = useReferenceTitle(kind, id);
  return <>{title ?? t(`trash:entityType.${kind}` as never, { defaultValue: kind })}</>;
};

const TagName = ({ id }: { id: number }) => {
  const { t } = useTranslation("history");
  const tags = useTags();
  return <>{tags.data?.find((tag) => tag.id === id)?.name ?? t("value.unknown")}</>;
};

const InitiativeName = ({ id }: { id: number }) => {
  const { t } = useTranslation("history");
  return <>{useListedInitiative(id)?.name ?? t("value.unknown")}</>;
};

/** A task's status or type, from its project's. */
const ProjectListName = ({
  list,
  projectId,
  id,
}: {
  list: "statuses" | "types";
  projectId: number | null;
  id: number;
}) => {
  const { t } = useTranslation("history");
  const statuses = useProjectTaskStatuses(list === "statuses" ? projectId : null);
  const types = useProjectTaskTypes(list === "types" ? projectId : null);
  const found = (list === "statuses" ? statuses.data : types.data)?.find((each) => each.id === id);
  return <>{found?.name ?? t("value.unknown")}</>;
};

const FileVersionName = ({ fileId, id }: { fileId: number; id: number }) => {
  const { t } = useTranslation("history");
  const version = useFileVersions(fileId).data?.find((each) => each.id === id);
  return (
    <>{version ? t("value.fileVersion", { number: version.version_number }) : t("value.unknown")}</>
  );
};

/** Columns that hold the id of something the catalog does not describe. */
/** Closed vocabularies the catalog does not describe, by the column that
 *  holds one: where the app already words each value. */
const VOCABULARIES: Readonly<Record<string, Readonly<Record<string, string>>>> = {
  recurrence_strategy: {
    fixed: "ui:recurrence.strategyOnSchedule",
    rolling: "ui:recurrence.strategyAfterCompletion",
  },
  view_mode: {
    individual: "dashboards:viewMode.individual",
    initiative: "dashboards:viewMode.initiative",
  },
};

const REFERENCE_COLUMNS: Readonly<Record<string, string>> = {
  cover_file_id: "file",
  parent_page_id: "wiki_page",
  home_page_id: "wiki_page",
  template_page_id: "wiki_page",
};

const ISO_DATE = /^\d{4}-\d{2}-\d{2}(T|$)/;

/** What a value says as words, where it is words: text, a rich text body,
 *  or a list of what its entries say. `null` for anything else. */
const wordsOf = (value: unknown, language: string): string | null => {
  if (typeof value === "string") return value;
  if (Array.isArray(value)) {
    const entries = value.flatMap((entry) => {
      if (typeof entry === "string" || typeof entry === "number") return [String(entry)];
      if (typeof entry !== "object" || entry === null) return [];
      const { value: said, text, name, label } = entry as Record<string, unknown>;
      const words = [said, text, name, label].find((each) => typeof each === "string");
      return typeof words === "string" ? [words] : [];
    });
    return entries.length === value.length
      ? listFormat(language, { type: "unit" }).format(entries)
      : null;
  }
  if (typeof value === "object" && value !== null && "root" in value) {
    return textOf((value as { root: unknown }).root);
  }
  return null;
};

const isEmpty = (value: unknown): boolean =>
  value == null || value === "" || (Array.isArray(value) && value.length === 0);

/** Whether a value reads better on lines of its own than beside another. */
const isLong = (value: unknown, language: string): boolean => {
  const words = wordsOf(value, language);
  return words !== null && (words.length > 60 || words.includes("\n"));
};

type ValueProps = {
  column: string;
  value: unknown;
  spec?: FilterFieldSpec;
  item: HistoryItem;
};

/** One value of one of the item's own columns, drawn as its type reads. */
const FieldValue = ({ column, value, spec, item }: ValueProps) => {
  const { t, i18n } = useTranslation(["history", "common", "tasks", "ui", "dashboards"]);
  if (isEmpty(value)) return <span className="text-muted-foreground">{t("value.none")}</span>;
  const id = Number(value);
  const project = itemField(item, "project_id");
  const projectId = typeof project === "number" ? project : null;
  switch (spec?.kind) {
    case "member":
      return <PersonName id={id} />;
    case "select":
      return (
        <>{t(optionLabelKey(column, String(value)) as never, { defaultValue: String(value) })}</>
      );
    case "task_status":
      return <ProjectListName list="statuses" projectId={projectId} id={id} />;
    case "task_type":
      return <ProjectListName list="types" projectId={projectId} id={id} />;
    case "tag":
      return <TagName id={id} />;
    case "initiative":
      return <InitiativeName id={id} />;
    case "project":
    case "calendar":
    case "task":
      return <ThingName kind={spec.kind} id={id} />;
    default:
      break;
  }
  if (column === "recurrence" && typeof value === "string") {
    const start = ["due_date", "start_date", "start_at"]
      .map((field) => itemField(item, field))
      .find((each): each is string => typeof each === "string");
    const rule = fromStored(value, start, 0, itemField(item, "all_day") === true, true);
    return (
      <>
        {rule === "custom"
          ? t("ui:recurrence.summary.custom")
          : summarizeRecurrence(rule, undefined, t as unknown as TranslateFn)}
      </>
    );
  }
  const worded = VOCABULARIES[column]?.[String(value)];
  if (worded) return <>{t(worded as never)}</>;
  if (Object.hasOwn(REFERENCE_COLUMNS, column)) {
    return <ThingName kind={REFERENCE_COLUMNS[column]} id={id} />;
  }
  if (column === "current_version_id") return <FileVersionName fileId={item.id} id={id} />;
  if (column.endsWith("_url") && typeof value === "string") {
    const src = resolveUploadUrl(value);
    return src ? (
      <img src={src} alt={t("value.picture")} className="h-12 w-auto rounded border" />
    ) : null;
  }
  if (typeof value === "boolean") return <>{t(value ? "common:yes" : "common:no")}</>;
  if (typeof value === "number") return <>{numberFormat(i18n.language).format(value)}</>;
  if (typeof value === "string" && (spec?.kind === "date" || ISO_DATE.test(value))) {
    return <>{value.includes("T") ? formatDateTime(value) : formatDate(value)}</>;
  }
  const words = wordsOf(value, i18n.language);
  return words === null ? (
    <span className="text-muted-foreground">{t("value.changed")}</span>
  ) : (
    <span className="whitespace-pre-wrap break-words">{words}</span>
  );
};

/** A change from one value to another: side by side, or one above the other
 *  where either reads better on lines of its own. */
const FromTo = ({ from, to, long }: { from: ReactNode; to: ReactNode; long: boolean }) => {
  const { t } = useTranslation("history");
  if (long) {
    return (
      <div className="flex flex-col gap-2">
        <div>
          <p className="text-muted-foreground text-xs">{t("value.before")}</p>
          <div className="text-muted-foreground">{from}</div>
        </div>
        <div>
          <p className="text-muted-foreground text-xs">{t("value.after")}</p>
          <div>{to}</div>
        </div>
      </div>
    );
  }
  return (
    <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
      <span className="text-muted-foreground">{from}</span>
      <ArrowRight
        className="size-3.5 shrink-0 text-muted-foreground"
        aria-label={t("value.became")}
      />
      <span>{to}</span>
    </div>
  );
};

/** One labelled change. */
const Row = ({ label, children }: { label: ReactNode; children: ReactNode }) => (
  <div className="flex min-w-0 flex-col gap-0.5">
    <dt className="font-medium text-muted-foreground text-xs">{label}</dt>
    <dd className="min-w-0 text-sm">{children}</dd>
  </div>
);

/** An upload, which opens the version it added in a tab of its own. */
const UploadLine = ({ upload, item }: { upload: Upload; item: HistoryItem }) => {
  const { t } = useTranslation("history");
  const communityId = useActiveCommunityId();
  const said = t(upload.added ? "upload.added" : "upload.removed", {
    number: upload.number ?? "",
  });
  const href =
    upload.added && upload.id !== null
      ? resolveFileVersionDownloadUrl(item.id, upload.id, communityId, true)
      : null;
  return href ? (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      className="underline underline-offset-2 hover:text-primary"
    >
      {said}
    </a>
  ) : (
    said
  );
};

/** The sentence a thing filed on the item reads as, by what it is. */
const filedKey = (end: Filed, kind: string): string => {
  const way = end.is ? "added" : "removed";
  if (end.source === "relationships") return `filed.${end.kind === "tag" ? "tag" : "link"}.${way}`;
  if (end.source === "collection_files") {
    return `filed.${kind === "collection" ? "collectionFile" : "inCollection"}.${way}`;
  }
  return `filed.${end.source}.${way}`;
};

const FiledName = ({ end }: { end: Filed }) => {
  if (end.kind === "user") return <PersonName id={end.id} />;
  if (end.kind === "tag") return <TagName id={end.id} />;
  return <ThingName kind={end.kind} id={end.id} />;
};

/** A property's value as its field draws one, from what its value column
 *  held: a person and a file by name, anything else by the kit's own cell. */
const PropertyValue = ({ summary, value }: { summary?: PropertySummary; value: unknown }) => {
  const { t } = useTranslation("history");
  if (isEmpty(value)) return <span className="text-muted-foreground">{t("value.none")}</span>;
  if (summary?.type === MetadataType.user_reference) return <PersonName id={Number(value)} />;
  if (summary?.type === MetadataType.file) return <ThingName kind="file" id={Number(value)} />;
  if (!summary) return <>{String(value)}</>;
  return <PropertyValueCell summary={{ ...summary, value }} variant="chip" />;
};

/** The item's own fields that moved, each drawn as its type in the catalog
 *  of the table it is kept in says. */
const OwnFields = ({
  table,
  fields,
  item,
}: {
  table: string;
  fields: { column: string; name: string; from: unknown; to: unknown }[];
  item: HistoryItem;
}) => {
  const { i18n } = useTranslation();
  const catalog = useFieldCatalog(table);
  const specs = useMemo(
    () => new Map(catalog.fields.map((spec) => [spec.field, spec])),
    [catalog.fields]
  );
  return fields.map(({ column, name, from, to }) => {
    const spec = specs.get(column);
    return (
      <Row key={column} label={name}>
        <FromTo
          long={isLong(from, i18n.language) || isLong(to, i18n.language)}
          from={<FieldValue column={column} value={from} spec={spec} item={item} />}
          to={<FieldValue column={column} value={to} spec={spec} item={item} />}
        />
      </Row>
    );
  });
};

/** The property values that changed, each under its property's name. */
const PropertyRows = ({
  properties,
  item,
  initiativeId,
  owner,
}: {
  properties: [number, { from: unknown; to: unknown }][];
  item: HistoryItem;
  initiativeId?: number | null;
  owner?: MetadataOwner;
}) => {
  const { t } = useTranslation("history");
  const definitions = useOwnedDefinitions({
    initiativeId: initiativeId ?? undefined,
    owner,
    enabled: initiativeId != null,
  });
  const summaries = useMemo(() => {
    const known = new Map<number, PropertySummary>();
    for (const definition of definitions.data ?? []) {
      known.set(definition.id, {
        property_id: definition.id,
        name: definition.name,
        type: definition.type,
        project_id: definition.project_id,
        collection_id: definition.collection_id,
        install_id: null,
        key: null,
        options: definition.options,
        currency: definition.currency,
        counter: definition.counter,
        value: null,
      });
    }
    const current = itemField(item, "properties");
    for (const summary of Array.isArray(current) ? (current as PropertySummary[]) : []) {
      known.set(summary.property_id, summary);
    }
    return known;
  }, [definitions.data, item]);
  return properties.map(([property, { from, to }]) => {
    const summary = summaries.get(property);
    return (
      <Row key={property} label={summary?.name ?? t("value.aProperty")}>
        <FromTo
          long={false}
          from={<PropertyValue summary={summary} value={from} />}
          to={<PropertyValue summary={summary} value={to} />}
        />
      </Row>
    );
  });
};

/** What some revisions of the item (a version, or one of its revisions)
 *  changed, as content: fields under their names, then what came and went. */
export const VersionChanges = ({
  revisions,
  kind,
  item,
  label,
  initiativeId,
  owner,
}: {
  revisions: readonly RevisionRead[];
  kind: string;
  item: HistoryItem;
  label: ColumnLabel;
  initiativeId?: number | null;
  owner?: MetadataOwner;
}) => {
  const { t } = useTranslation("history");
  const changes = useMemo(
    () => changesIn(revisions, { kind, id: item.id }),
    [revisions, kind, item.id]
  );
  const table = itemTableIn(revisions);
  const fields = [...changes.fields].flatMap(([column, change]) => {
    const name = label(column);
    return name ? [{ column, name, ...change }] : [];
  });
  const filed = [...changes.filed.values()];
  const properties = [...changes.properties];
  const lines = [
    ...(changes.created ? [t("change.created")] : []),
    ...changes.lifecycle.map((action) => t(`change.${action}`)),
    ...filed.map((end) => (
      <Trans
        key={`${end.source}:${end.kind}:${end.id}`}
        ns="history"
        i18nKey={filedKey(end, kind) as never}
        components={{ thing: <FiledName end={end} /> }}
      />
    )),
    ...(changes.edited ? [t("change.edited")] : []),
    ...changes.uploads.map((upload) => <UploadLine key={upload.id} upload={upload} item={item} />),
    ...(changes.other ? [t("change.other")] : []),
  ];
  if (!fields.length && !properties.length && !lines.length) {
    return <p className="text-muted-foreground text-sm">{t("change.none")}</p>;
  }
  return (
    <div className="flex flex-col gap-3">
      {fields.length || properties.length ? (
        <dl className="flex flex-col gap-3">
          {table && fields.length ? <OwnFields table={table} fields={fields} item={item} /> : null}
          {properties.length ? (
            <PropertyRows
              properties={properties}
              item={item}
              initiativeId={initiativeId}
              owner={owner}
            />
          ) : null}
        </dl>
      ) : null}
      {lines.length ? (
        <ul className="flex flex-col gap-1 text-sm">
          {lines.map((line, index) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: the lines are in the order they happened
            <li key={index}>{line}</li>
          ))}
        </ul>
      ) : null}
    </div>
  );
};
