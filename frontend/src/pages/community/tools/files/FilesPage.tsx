import { Plus } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { Tool } from "@/api/generated/initiativeAPI.schemas";
import { AddToCollectionDialog } from "@/components/tools/files/collections/AddToCollectionDialog";
import { FileChooserDialog } from "@/components/tools/files/FileChooserDialog";
import { useCollections } from "@/hooks/useCollections";
import { ToolIndexPage } from "@/pages/community/tools/ToolIndexPage";
import { Button } from "@/ui/button";
import {
  Carousel,
  CarouselContent,
  CarouselItem,
  CarouselNext,
  CarouselPrevious,
} from "@/ui/carousel";
import { ContextMenuArea } from "@/ui/context-menu";

import { CollectionCard, CollectionContextMenu } from "./CollectionCard";

const NO_FILES: ReadonlySet<number> = new Set();

/**
 * "New collection": a collection is never empty, so it asks which file the
 * collection starts with, then for its name and how it starts. More files go
 * in from the collection's own page.
 */
const NewCollectionButton = ({ initiativeId }: { initiativeId: number }) => {
  const { t } = useTranslation("files");
  const [choosing, setChoosing] = useState(false);
  const [first, setFirst] = useState<number | null>(null);
  const [naming, setNaming] = useState(false);

  return (
    <>
      <Button variant="outline" size="sm" onClick={() => setChoosing(true)}>
        <Plus className="h-4 w-4" />
        {t("collections.new")}
      </Button>
      <FileChooserDialog
        initiativeId={initiativeId}
        exclude={NO_FILES}
        open={choosing}
        onOpenChange={setChoosing}
        onPick={(fileId) => {
          setFirst(fileId);
          setChoosing(false);
          setNaming(true);
        }}
        pending={false}
        text={{
          title: t("collections.new"),
          description: t("collections.startWith"),
          none: t("collections.noFilesToAdd"),
        }}
      />
      {first !== null ? (
        // Keyed by the file, so each pick opens on naming a new collection.
        <AddToCollectionDialog
          key={first}
          initiativeId={initiativeId}
          fileIds={[first]}
          open={naming}
          onOpenChange={setNaming}
          startNew
        />
      ) : null}
    </>
  );
};

/**
 * The initiative's collections, a strip of cards above its files, under a
 * heading that offers a new one to whoever may make it. Nothing at all for
 * anyone else until there is one.
 */
const CollectionsStrip = ({
  initiativeId,
  canCreate,
}: {
  initiativeId: number;
  canCreate: boolean;
}) => {
  const { t } = useTranslation("files");
  const collections = useCollections(initiativeId).data?.items;
  if (!collections || (collections.length === 0 && !canCreate)) return null;

  return (
    <section aria-labelledby="files-collections-heading" className="space-y-3">
      <div className="flex items-center justify-between gap-2">
        <h2 id="files-collections-heading" className="font-semibold text-lg">
          {t("collections.heading")}
        </h2>
        {canCreate ? <NewCollectionButton initiativeId={initiativeId} /> : null}
      </div>
      {collections.length === 0 ? (
        <p className="text-muted-foreground text-sm">{t("collections.startHint")}</p>
      ) : (
        // A shelf rather than a grid that wraps: the files are what the page
        // is for, and one row of cards keeps them close. The space under the
        // cards is for their shadows, which the shelf's edge would cut off.
        <ContextMenuArea
          menu={(key) => {
            const collection = collections.find((each) => String(each.id) === key);
            return collection ? <CollectionContextMenu collection={collection} /> : null;
          }}
        >
          <Carousel>
            <CarouselContent className="pb-2">
              {collections.map((collection) => (
                <CarouselItem
                  key={collection.id}
                  className="basis-60"
                  data-menu-item={collection.id}
                >
                  <CollectionCard collection={collection} />
                </CarouselItem>
              ))}
            </CarouselContent>
            <CarouselPrevious />
            <CarouselNext />
          </Carousel>
        </ContextMenuArea>
      )}
    </section>
  );
};

type FilesViewProps = {
  /** The initiative this list belongs to. Required: files are only ever
   *  browsed inside one, and the URL says which. */
  fixedInitiativeId: number;
  canCreate?: boolean;
};

/** An initiative's files: its collections, then the files themselves as
 *  cards, a table, or browsed by tag. */
export const FilesView = (props: FilesViewProps) => (
  <div className="space-y-6">
    <CollectionsStrip initiativeId={props.fixedInitiativeId} canCreate={props.canCreate ?? false} />
    <ToolIndexPage tool={Tool.file} {...props} />
  </div>
);
