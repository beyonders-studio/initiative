/**
 * What a collection's lists show of each file: the file's own fields, the
 * collection's properties and the initiative's tags, drawn through the
 * same fields, cards and columns a project's lists draw tasks with.
 */

import { memo } from "react";

import {
  type CollectionFileSummary,
  type FileSummary,
  Tool,
} from "@/api/generated/initiativeAPI.schemas";
import { FileTypeBadge } from "@/components/tools/files/fileColumns";
import { RowFolderPath } from "@/components/tools/folders/FolderPath";
import { at, detailLayoutSpec, type Region } from "@/ui/layouts/detailLayout";
import type { ListShape } from "@/ui/layouts/draft";
import {
  type FieldDef,
  type FieldRendererProps,
  isEmptyValue,
  propertyFields,
} from "@/ui/layouts/fields";
import type { LayoutNode } from "@/ui/layouts/tree";
import { formatBytes } from "@/ui/lib/fileUtils";
import { cn } from "@/ui/lib/utils";
import {
  listedValue,
  nonEmptyPropertySummaries,
  type PropertyDefinition,
} from "@/ui/properties/propertyHelpers";

// A file's own fields hold the file, or its size, as their value.
const NameField = memo(function NameField({ value, variant }: FieldRendererProps) {
  const file = value as CollectionFileSummary;
  return variant === "card" ? (
    <div className="min-w-0">
      <p className="truncate font-medium text-sm">{file.name}</p>
      <RowFolderPath tool={Tool.file} initiativeId={file.initiative_id} folderId={file.folder_id} />
    </div>
  ) : (
    <p className="min-w-0 truncate text-sm">{file.name}</p>
  );
});

const TypeField = memo(function TypeField({ value }: FieldRendererProps) {
  return <FileTypeBadge file={value as FileSummary} />;
});

// A file of the app's own has no size; a cell says so.
const SizeField = memo(function SizeField({ value, variant }: FieldRendererProps) {
  return typeof value === "number" ? (
    <span
      className={cn(
        "tabular-nums",
        variant === "card" ? "text-muted-foreground text-xs" : "text-sm"
      )}
    >
      {formatBytes(value)}
    </span>
  ) : variant === "cell" ? (
    <span className="text-muted-foreground text-sm">&mdash;</span>
  ) : null;
});

/** A file's own fields, by the id a layout names each by (`FileFieldId`). */
const FILE_FIELDS: Record<
  string,
  Pick<FieldDef, "kind" | "render" | "label" | "phrase"> & {
    read: (file: CollectionFileSummary) => unknown;
  }
> = {
  name: { render: NameField, label: "common:name", read: (file) => file },
  type: { render: TypeField, label: "files:columns.type", read: (file) => file },
  size: { render: SizeField, label: "files:columns.size", read: (file) => file.file_size },
  added: {
    kind: "date",
    label: "files:columns.added",
    phrase: "files:collections.addedOn",
    read: (file) => file.added_at,
  },
  created: {
    kind: "date",
    label: "files:columns.created",
    phrase: "files:collections.createdOn",
    read: (file) => file.created_at,
  },
};

/** The table column each of a file's own fields is, where its id is not the
 *  field's: what the server sorts the list by. */
export const FILE_COLUMN_OF: Readonly<Record<string, string>> = {
  added: "added_at",
  created: "created_at",
};

/** A collection's lists until they are changed: a card of the picture alone,
 *  and a table of each file's name, type, size and when it was added. */
export const FILE_LIST_SHAPE: ListShape = {
  card: { type: "card", children: [] } satisfies LayoutNode,
  columns: ["name", "type", "size", "added"],
  columnFields: new Set(Object.keys(FILE_FIELDS)),
};

const field = (id: string): LayoutNode => ({ type: "field", props: { field: id } });

/** A file opened from a collection as shipped: its name, then the
 *  collection's properties and the properties it holds. */
const FILE_DETAIL_REGIONS: Record<Region, LayoutNode[]> = {
  header: [field("name")],
  main: [at(1, { type: "section", children: [{ type: "properties" }] })],
  side: [],
};

/** A file opened from a collection: its own fields, which it does not edit,
 *  can be placed beside the collection's properties and the initiative's
 *  tags. */
export const FILE_LAYOUT = detailLayoutSpec({
  kind: "file",
  shipped: FILE_DETAIL_REGIONS,
  fieldParts: ["field", "properties"],
  // A form is answered about the file.
  requiredParts: ["form"],
  knows: {
    ...FILE_DETAIL_REGIONS,
    side: Object.keys(FILE_FIELDS)
      .filter((id) => id !== "name")
      .map(field),
  },
});

/**
 * Everything a collection's list can show of a file: its own fields, then the
 * collection's properties (its values in the collection's list), then the
 * initiative's tags (its own values). Two that share a name are told
 * apart in their labels, as properties are.
 */
export const collectionFileFields = (
  collectionProperties: PropertyDefinition[],
  properties: PropertyDefinition[]
): Map<string, FieldDef<CollectionFileSummary>> => {
  const own = new Set(collectionProperties.map((definition) => definition.id));
  const fields: FieldDef<CollectionFileSummary>[] = [
    ...Object.entries(FILE_FIELDS).map(
      ([id, { read, ...field }]): FieldDef<CollectionFileSummary> => ({
        id,
        source: "builtin",
        hideable: true,
        // A file's own fields are its, and nobody fills them in here.
        requireable: false,
        value: read,
        ...field,
      })
    ),
    ...propertyFields<CollectionFileSummary>(
      [...collectionProperties, ...properties],
      (file, definition) =>
        listedValue(
          !definition.tag && own.has(definition.id)
            ? { properties: file.collection_properties }
            : file,
          definition
        )
    ).map((field) => ({
      ...field,
      plain: true,
      // A collection requires its own properties, not what the file holds.
      requireable: field.requireable && own.has(Number(field.property?.id)),
    })),
  ];
  return new Map(fields.map((field) => [field.id, field]));
};

/**
 * How many lines a card draws under a file's picture, which draws each field
 * and row on one line: one for each field it shows a value of, and one more
 * for the folders under the name of a file in one; one for each property
 * where it shows them all; and a row as many as its tallest part (properties
 * in a row share its line). What a wall that places files without measuring
 * them reserves for the card.
 */
export const cardLines = (
  node: LayoutNode,
  item: CollectionFileSummary,
  fields: ReadonlyMap<string, FieldDef<CollectionFileSummary>>,
  inRow = false
): number => {
  switch (node.type) {
    case "field": {
      const id = String(node.props?.field);
      const field = fields.get(id);
      if (!field || isEmptyValue(field.value(item))) return 0;
      return id === "name" && item.folder_id !== null ? 2 : 1;
    }
    case "properties": {
      const count = nonEmptyPropertySummaries(item.properties).length;
      return inRow ? Math.min(1, count) : count;
    }
    default: {
      const row = node.type === "stack" && node.props?.direction === "row";
      const lines = (node.children ?? []).map((child) => cardLines(child, item, fields, row));
      return row ? Math.max(0, ...lines) : lines.reduce((sum, each) => sum + each, 0);
    }
  }
};
