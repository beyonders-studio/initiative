import { useState } from "react";
import { useTranslation } from "react-i18next";

import type { CollectionRead, PropertyValueInput } from "@/api/generated/initiativeAPI.schemas";
import {
  EMPTY_REQUIRED,
  missingIn,
  RequiredValues,
  valuesOf,
} from "@/components/layouts/RequiredValues";
import type { DialogProps } from "@/types/dialog";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/ui/dialog";
import { formOfKey } from "@/ui/layouts/detailLayout";

/** What of a file page's required keys is asked as files go in: its
 *  properties. A form is answered about each file on its page, since files go
 *  in many at once. */
export const propertyKeys = (keys: readonly string[]) =>
  keys.filter((key) => formOfKey(key) === null);

/** Whether files going into the collection need values from whoever puts
 *  them there: its file page requires properties it still has. */
export const asksForProperties = (
  collection: Pick<CollectionRead, "file_properties">,
  keys: readonly string[]
): boolean => missingIn(propertyKeys(keys), EMPTY_REQUIRED, collection.file_properties).length > 0;

/**
 * What a collection's file page requires of the files going in, asked once
 * for all of them: each of its properties it requires, by the order the page
 * places them. Every file put in starts with these values.
 */
export const RequiredPropertiesDialog = ({
  collection,
  keys,
  open,
  onOpenChange,
  onConfirm,
  pending = false,
}: DialogProps & {
  collection: Pick<CollectionRead, "name" | "initiative_id" | "file_properties">;
  /** What the collection's file page requires (`requiredKeys`). */
  keys: readonly string[];
  onConfirm: (values: PropertyValueInput[]) => void;
  pending?: boolean;
}) => {
  const { t } = useTranslation(["files", "common"]);
  const [draft, setDraft] = useState(EMPTY_REQUIRED);
  const [wasOpen, setWasOpen] = useState(open);
  if (wasOpen !== open) {
    setWasOpen(open);
    if (!open) setDraft(EMPTY_REQUIRED);
  }
  const asked = propertyKeys(keys);
  const missing = missingIn(asked, draft, collection.file_properties);
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{t("collections.required.title", { name: collection.name })}</DialogTitle>
          <DialogDescription>{t("collections.required.description")}</DialogDescription>
        </DialogHeader>
        <div className="space-y-4">
          <RequiredValues
            keys={asked}
            definitions={collection.file_properties}
            draft={draft}
            onChange={setDraft}
            initiativeId={collection.initiative_id}
            idPrefix="collection-required"
          />
        </div>
        <DialogFooter
          submitLabel={t("collections.required.confirm")}
          onSubmit={() => onConfirm(valuesOf(draft))}
          pending={pending}
          disabled={missing.length > 0}
        />
      </DialogContent>
    </Dialog>
  );
};
