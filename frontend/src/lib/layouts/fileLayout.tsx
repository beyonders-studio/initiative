import { type ReactNode, useContext } from "react";
import { useTranslation } from "react-i18next";

import {
  type CollectionFileSummary,
  type CollectionRead,
  ContentKind,
  Tool,
} from "@/api/generated/initiativeAPI.schemas";
import { collectionPropertySaves } from "@/hooks/useCollections";
import { itemSaves } from "@/hooks/useFieldSave";
import { propertySaves } from "@/hooks/useProperties";
import type { TranslateFn } from "@/types/i18n";
import { useItemContext } from "@/ui/layouts/DetailLayoutView";
import { filledBy, PlacedProperties } from "@/ui/layouts/detailLayout";
import { ReadField } from "@/ui/layouts/editing";
import { PlacedPropertyField } from "@/ui/layouts/fieldEditors";
import {
  fieldRenderer,
  isEmptyValue,
  type LayoutEnv,
  PROPERTY_FIELD_PREFIX,
} from "@/ui/layouts/fields";
import type { LayoutContext } from "@/ui/layouts/tree";
import { PropertyValueCell } from "@/ui/properties/PropertyValueCell";
import {
  drawnWithValue,
  nonEmptyPropertySummaries,
  tagAsProperty,
} from "@/ui/properties/propertyHelpers";

import { collectionFileFields, FILE_LAYOUT } from "./files";
import { type InitiativeDetail, useInitiativeExtension } from "./initiativeExtension";

/** What a file's detail shares with its parts, beside the file itself. */
export interface FileLayoutContext {
  /** The collection it is opened from: its properties, and whether the reader
   *  may change it. */
  collection: CollectionRead;
  /** Whoever may change its properties has it in Viewing, which draws it as
   *  values. */
  viewing?: boolean;
  /** Beside its values: the switch between Editing and Viewing. */
  actions?: ReactNode;
}

const useFileLayout = useItemContext<FileLayoutContext>;

/** One of the collection's properties, saved as the collection's by whoever may
 *  change it; or another property the file holds, which its own page
 *  changes. */
const FileProperty = ({
  file,
  propertyId,
  env,
}: {
  file: CollectionFileSummary;
  propertyId: number;
  env: LayoutEnv;
}) => {
  const { collection, viewing } = useFileLayout();
  const own = collection.file_properties.some((each) => each.id === propertyId);
  return own ? (
    <PlacedPropertyField
      saves={itemSaves(collectionPropertySaves(collection.id), file.id)}
      env={env.properties}
      id={file.id}
      properties={file.collection_properties}
      readOnly={!collection.can.edit || Boolean(viewing)}
      initiativeId={collection.initiative_id}
      propertyId={propertyId}
      definitions={collection.file_properties}
    />
  ) : (
    <PlacedPropertyField
      saves={itemSaves(propertySaves[ContentKind.file], file.id)}
      id={file.id}
      properties={file.properties}
      readOnly
      initiativeId={collection.initiative_id}
      canOpen={{ tool: Tool.file, id: file.id }}
      propertyId={propertyId}
    />
  );
};

/** A field by its id: a property, or one of the file's own, which reads as
 *  its lists draw it. */
const FileField = ({
  id,
  file,
  view,
}: {
  id: string;
  file: CollectionFileSummary;
  view: LayoutContext<CollectionFileSummary>;
}) => {
  const t = useTranslation(["files", "common"]).t as TranslateFn;
  if (id.startsWith(PROPERTY_FIELD_PREFIX)) {
    return (
      <FileProperty
        file={file}
        propertyId={Number(id.slice(PROPERTY_FIELD_PREFIX.length))}
        env={view.env}
      />
    );
  }
  const field = view.fields.get(id);
  const value = field?.value(file);
  if (!field || isEmptyValue(value)) return null;
  if (id === "name") {
    return <h2 className="min-w-0 break-words font-semibold text-lg">{file.name}</h2>;
  }
  const Renderer = fieldRenderer(field);
  return (
    <ReadField label={t(field.label)}>
      <Renderer value={value} item={file} field={field} variant="cell" env={view.env} />
    </ReadField>
  );
};

/** The collection's properties, then the properties the file holds, but for
 *  those the layout places on their own, then its tags holding a value, which
 *  its own page changes. A reader sees only those that hold a value. */
const FileProperties = ({ file, env }: { file: CollectionFileSummary; env: LayoutEnv }) => {
  const { collection } = useFileLayout();
  const placed = useContext(PlacedProperties);
  const ids = [
    ...collection.file_properties.map((each) => each.id),
    ...nonEmptyPropertySummaries(file.properties).map((each) => each.property_id),
  ].filter((id) => !placed.has(id));
  const tags = nonEmptyPropertySummaries(file.tags.filter(drawnWithValue).map(tagAsProperty));
  return [
    ...ids.map((id) => (
      // Keyed by the file too: moving to the next file starts afresh.
      <FileProperty key={`${file.id}:${id}`} file={file} propertyId={id} env={env} />
    )),
    ...tags.map((tag) => (
      <ReadField key={`${file.id}:tag:${tag.property_id}`} label={tag.name}>
        <PropertyValueCell summary={tag} variant="cell" />
      </ReadField>
    )),
  ];
};

/** A file opened from a collection: its own fields, the collection's properties
 *  and its tags. */
export const FILE_DETAIL: InitiativeDetail<CollectionFileSummary, FileLayoutContext, never> = {
  spec: FILE_LAYOUT,
  fields: (definitions) => collectionFileFields([], definitions),
  namespaces: ["files", "common"],
  // Its own fields are not edited here; the parts draw every field.
  editors: {},
  parts: {
    field: (node, file, view) => (
      <FileField id={String(node.props?.field)} file={file} view={view} />
    ),
    properties: (_node, file, view) => <FileProperties file={file} env={view.env} />,
  },
  home: (file, { collection, viewing, actions }) => ({
    saves: itemSaves(collectionPropertySaves(collection.id), file.id),
    readOnly: !collection.can.edit || Boolean(viewing),
    actions,
    initiativeId: collection.initiative_id,
    canOpen: { tool: Tool.file, id: file.id },
    links: { entity: file },
  }),
  useExtension: useInitiativeExtension,
  // A collection requires its own properties, which the file holds there.
  filled: filledBy<CollectionFileSummary, never>({}, (file) => ({
    properties: file.collection_properties,
    tags: file.tags,
  })),
};
