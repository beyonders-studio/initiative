import { Link } from "@tanstack/react-router";
import { ListPlus, X } from "lucide-react";
import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import type {
  CollectionRead,
  FileRead,
  PropertySummary,
} from "@/api/generated/initiativeAPI.schemas";
import { AddToCollectionButton } from "@/components/tools/files/collections/AddToCollectionButton";
import {
  collectionPropertySaves,
  useCollections,
  useRemoveCollectionFiles,
} from "@/hooks/useCollections";
import { itemSaves } from "@/hooks/useFieldSave";
import { usePropertyEnv } from "@/hooks/usePropertyEnv";
import { useCommunityPath } from "@/lib/communityUrl";
import { toast } from "@/lib/mascotToast";
import { collectionRoute } from "@/lib/tools";
import { badgeVariants } from "@/ui/badge";
import { Button } from "@/ui/button";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import { PlacedPropertyField } from "@/ui/layouts/fieldEditors";
import { cn } from "@/ui/lib/utils";
import { Popover, PopoverContent, PopoverTrigger } from "@/ui/popover";
import { isEmptyPropertyValue } from "@/ui/properties/propertyHelpers";

/**
 * The collections a file is in, each a way to it and, for whoever may change
 * it, the way to take the file out, and the way to put it in another. Only the
 * collections the reader can see are named. Beside each with properties of its
 * own, the file's values of it, which whoever may change the collection edits.
 */
export const FileCollections = ({
  file,
}: {
  file: Pick<FileRead, "id" | "initiative_id" | "collection_ids" | "properties">;
}) => {
  const { t } = useTranslation("common");
  const collections = useCollections(file.collection_ids.length > 0 ? file.initiative_id : null);
  const named = (collections.data?.items ?? []).filter((collection) =>
    file.collection_ids.includes(collection.id)
  );

  return (
    <>
      {named.length > 0 ? (
        <span className="flex gap-1">
          {named.map((collection) => (
            <InCollection key={collection.id} collection={collection} file={file} />
          ))}
        </span>
      ) : (
        <span className="text-muted-foreground">{t("toolChest.none")}</span>
      )}
      <AddToCollectionButton initiativeId={file.initiative_id} fileIds={[file.id]} />
    </>
  );
};

/** One collection the file is in: its name, the button that takes the file out
 *  of it, and the file's values of its properties. The button is beside the name
 *  on a touch screen, and over its end under the pointer or the focus
 *  elsewhere. Taking the file out deletes those values, so a file that holds
 *  any is asked about first. */
const InCollection = ({
  collection,
  file,
}: {
  collection: CollectionRead;
  file: Pick<FileRead, "id" | "properties">;
}) => {
  const { t } = useTranslation("files");
  const gp = useCommunityPath();
  const [confirming, setConfirming] = useState(false);
  const remove = useRemoveCollectionFiles(collection.id, {
    onSuccess: () =>
      toast.success(
        collection.file_count <= 1
          ? t("collections.emptied")
          : t("collections.removed", { count: 1 })
      ),
  });
  // One copy per read of the file, which a save's answer is held over.
  const values = useMemo(
    () =>
      file.properties.filter(
        (each) => each.owner === "collection" && each.owner_id === collection.id
      ),
    [file.properties, collection.id]
  );
  // With what was saved since that read, which would be deleted too.
  const shown = itemSaves(collectionPropertySaves(collection.id), file.id).useShown(values);
  const holdsValues = shown.some((each) => !isEmptyPropertyValue(each.value));

  return (
    <span className="inline-flex items-center">
      <span
        className={cn(
          badgeVariants({ variant: "secondary" }),
          collection.can.edit && "group/collection relative gap-1 pointer-fine:pr-2.5 pr-1"
        )}
      >
        <Link to={gp(collectionRoute(collection.initiative_id, collection.id))}>
          {collection.name}
        </Link>
        {collection.can.edit ? (
          <button
            type="button"
            disabled={remove.isPending}
            onClick={() => (holdsValues ? setConfirming(true) : remove.mutate([file.id]))}
            aria-label={t("collections.removeFromNamed", { name: collection.name })}
            title={t("collections.removeFrom")}
            className="pointer-fine:absolute pointer-fine:right-0.5 rounded-sm pointer-fine:bg-secondary p-0.5 text-muted-foreground pointer-fine:opacity-0 transition-opacity hover:text-foreground focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring pointer-fine:group-hover/collection:opacity-100"
          >
            <X className="h-3 w-3" />
          </button>
        ) : null}
        <ConfirmDialog
          open={confirming}
          onOpenChange={setConfirming}
          title={t("collections.removeTitle", { name: collection.name })}
          description={t("collections.removeDescription")}
          confirmLabel={t("collections.removeFrom")}
          onConfirm={() => remove.mutate([file.id])}
          destructive
        />
      </span>
      {collection.file_properties.length > 0 ? (
        <PropertiesInCollection collection={collection} fileId={file.id} values={values} />
      ) : null}
    </span>
  );
};

interface ValuesProps {
  collection: CollectionRead;
  fileId: number;
  /** The file's values of the collection's properties, as its read has them. */
  values: PropertySummary[];
}

/** The file's values of one collection's properties, opened from beside its
 *  name. */
const PropertiesInCollection = (props: ValuesProps) => {
  const { t } = useTranslation("files");
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button
          variant="ghost"
          size="icon-sm"
          aria-label={t("collections.properties.of", { name: props.collection.name })}
        >
          <ListPlus className="h-4 w-4" />
        </Button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-80">
        <Values {...props} />
      </PopoverContent>
    </Popover>
  );
};

/** Each saved on its own, from the values the file's read carries. Whoever may
 *  change the collection edits them; anyone else reads those that hold a
 *  value. */
const Values = ({ collection, fileId, values }: ValuesProps) => {
  const { t } = useTranslation("files");
  // The collection's own properties are its definitions: none are read.
  const env = usePropertyEnv({ initiativeId: collection.initiative_id, enabled: false });
  return (
    <section aria-label={t("collections.properties.heading")} className="space-y-3">
      <h2 className="font-medium text-sm">{t("collections.properties.heading")}</h2>
      {collection.file_properties.map((definition) => (
        <PlacedPropertyField
          key={definition.id}
          saves={itemSaves(collectionPropertySaves(collection.id), fileId)}
          env={env}
          id={fileId}
          properties={values}
          readOnly={!collection.can.edit}
          initiativeId={collection.initiative_id}
          propertyId={definition.id}
          definitions={collection.file_properties}
        />
      ))}
    </section>
  );
};
