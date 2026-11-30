/**
 * An uploaded file's versions in its history: uploading a new one, and
 * deleting one for good, by whoever may.
 */

import { Upload } from "lucide-react";
import { type ChangeEvent, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { useDeleteFileVersion, useUploadFileVersion } from "@/hooks/useFiles";
import { Button } from "@/ui/button";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import { numberFormat } from "@/ui/lib/intl";

import type { Upload as Uploaded } from "./versions";

/** What an uploaded file's history offers beside its versions. */
export interface UploadHistory {
  /** Whether a version may be deleted: the file's owner's to do. */
  canDelete: boolean;
}

/** "Upload new version": the file picked becomes the file, and the version it
 *  had stays in its history. */
export const UploadNewVersion = ({
  fileId,
  onUploaded,
}: {
  fileId: number;
  onUploaded: () => void;
}) => {
  const { t, i18n } = useTranslation(["history", "files"]);
  const upload = useUploadFileVersion();
  const input = useRef<HTMLInputElement>(null);
  // How much has arrived, and how to stop it on leaving.
  const [sent, setSent] = useState(0);
  const sending = useRef<AbortController | null>(null);
  useEffect(() => () => sending.current?.abort(), []);
  const percent = numberFormat(i18n.resolvedLanguage ?? i18n.language, {
    style: "percent",
    maximumFractionDigits: 0,
  });

  const picked = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    sending.current = new AbortController();
    setSent(0);
    upload.mutate(
      {
        fileId,
        file,
        signal: sending.current.signal,
        onProgress: (arrived, total) => setSent(total ? arrived / total : 1),
      },
      { onSuccess: onUploaded }
    );
  };

  return (
    <>
      <Button
        type="button"
        variant="outline"
        size="sm"
        className="self-start"
        onClick={() => input.current?.click()}
        pending={upload.isPending}
      >
        <Upload className="h-4 w-4" />
        {upload.isPending
          ? t("files:create.uploadingProgress", { percent: percent.format(sent) })
          : t("upload.new")}
      </Button>
      <input ref={input} type="file" className="hidden" onChange={picked} />
    </>
  );
};

/** Asks before deleting an uploaded version for good. */
export const DeleteUploadDialog = ({
  fileId,
  upload,
  onClose,
  onDeleted,
}: {
  fileId: number;
  upload: Uploaded | null;
  onClose: () => void;
  onDeleted: () => void;
}) => {
  const { t } = useTranslation("history");
  const remove = useDeleteFileVersion();
  return (
    <ConfirmDialog
      open={upload !== null}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      title={t("upload.deleteTitle", { number: upload?.number ?? "" })}
      description={t("upload.deleteHelp")}
      confirmLabel={t("upload.deleteConfirm")}
      isLoading={remove.isPending}
      destructive
      onConfirm={(event) => {
        event.preventDefault();
        if (upload?.id == null) return;
        remove.mutate(
          { fileId, versionId: upload.id },
          {
            onSuccess: () => {
              onDeleted();
              onClose();
            },
          }
        );
      }}
    />
  );
};
