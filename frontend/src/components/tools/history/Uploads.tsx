/**
 * An uploaded file's versions, at the top of its history: uploading a new
 * one, and every version it keeps, read from the file itself, so one older
 * than its history (or whose revision has gone) is still there to view, put
 * back and delete.
 */

import { MoreHorizontal, RotateCcw, Trash2, Upload } from "lucide-react";
import { type ChangeEvent, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import type { FileVersionRead } from "@/api/generated/initiativeAPI.schemas";
import { useDeleteFileVersion, useFileVersions, useUploadFileVersion } from "@/hooks/useFiles";
import { toast } from "@/lib/mascotToast";
import { Button } from "@/ui/button";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import { ContextMenuArea, ContextMenuContent } from "@/ui/context-menu";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/ui/dropdown-menu";
import { formatDateTime } from "@/ui/lib/formatDate";
import { numberFormat } from "@/ui/lib/intl";

/** What an uploaded file's history offers beside its versions. */
export interface UploadHistory {
  /** Whether a version may be deleted: the file's owner's to do. */
  canDelete: boolean;
}

/** "Upload new version": the file picked becomes the file, and the version it
 *  had stays. */
const UploadNewVersion = ({ fileId, onUploaded }: { fileId: number; onUploaded: () => void }) => {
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

/**
 * Upload new version, then each version the file keeps, newest first:
 * choosing one shows it on the page, and its menu puts it back as the file
 * or, for whoever may, deletes it. The last one left is the file, and stays.
 */
export const UploadedVersions = ({
  fileId,
  canDelete,
  viewing,
  onView,
  onRestore,
  onChanged,
}: {
  fileId: number;
  canDelete: boolean;
  /** The version the page shows, null for the current one. */
  viewing: number | null;
  onView: (versionId: number | null) => void;
  /** Makes a version the file's current one again, through the file's own
   *  update: rejects where it is refused, which that update says. */
  onRestore: (versionId: number) => Promise<unknown>;
  /** Its history moved: a version came, went or came back. */
  onChanged: () => void;
}) => {
  const { t } = useTranslation("history");
  const versions = useFileVersions(fileId).data ?? [];
  const remove = useDeleteFileVersion();
  const [restoring, setRestoring] = useState<FileVersionRead | null>(null);
  const [busy, setBusy] = useState(false);
  const [deleting, setDeleting] = useState<FileVersionRead | null>(null);

  const restore = async () => {
    if (!restoring) return;
    setBusy(true);
    try {
      await onRestore(restoring.id);
      toast.success(t("restore.done"));
      // It is the file now.
      onView(null);
      onChanged();
    } catch {
      // The file's own update says why.
    } finally {
      setBusy(false);
      setRestoring(null);
    }
  };

  /** A version's ⋯, and its right click. */
  const versionMenu = (version: FileVersionRead) => (
    <>
      {version.is_current ? null : (
        <DropdownMenuItem onSelect={() => setRestoring(version)}>
          <RotateCcw />
          {t("restore.action")}
        </DropdownMenuItem>
      )}
      {canDelete ? (
        <DropdownMenuItem
          disabled={versions.length < 2}
          className="text-destructive focus:text-destructive"
          onSelect={() => setDeleting(version)}
        >
          <Trash2 />
          {t("upload.delete", { number: version.version_number })}
        </DropdownMenuItem>
      ) : null}
    </>
  );

  return (
    <div className="flex flex-col gap-2 border-b px-5 py-3">
      <UploadNewVersion
        fileId={fileId}
        onUploaded={() => {
          onView(null);
          onChanged();
        }}
      />
      {versions.length ? (
        <ContextMenuArea
          menu={(id) => {
            const version = versions.find((each) => String(each.id) === id);
            return version ? <ContextMenuContent>{versionMenu(version)}</ContextMenuContent> : null;
          }}
        >
          <ul
            className="flex max-h-48 flex-col gap-1 overflow-y-auto"
            aria-label={t("upload.list")}
          >
            {versions.map((version) => {
              const shown = viewing === null ? version.is_current : viewing === version.id;
              const menu = version.is_current && !canDelete ? null : versionMenu(version);
              return (
                <li
                  key={version.id}
                  data-menu-item={menu ? version.id : undefined}
                  className="flex items-start gap-1"
                >
                  <Button
                    type="button"
                    variant="ghost"
                    aria-pressed={shown}
                    onClick={() => onView(version.is_current || shown ? null : version.id)}
                    className="h-auto min-w-0 flex-1 flex-col items-start gap-0.5 whitespace-normal px-2 py-1.5 text-left font-normal aria-pressed:bg-accent"
                  >
                    <span className="font-medium text-sm">
                      {t("value.fileVersion", { number: version.version_number })}
                    </span>
                    <span className="text-muted-foreground text-xs">
                      {version.is_current ? `${t("current")} · ` : null}
                      {formatDateTime(version.created_at)}
                      {version.original_filename ? ` · ${version.original_filename}` : null}
                    </span>
                  </Button>
                  {menu && (
                    <DropdownMenu>
                      <DropdownMenuTrigger asChild>
                        <Button
                          type="button"
                          variant="ghost"
                          size="icon"
                          className="shrink-0"
                          aria-label={t("upload.menu", { number: version.version_number })}
                        >
                          <MoreHorizontal className="size-4" />
                        </Button>
                      </DropdownMenuTrigger>
                      <DropdownMenuContent align="end">{menu}</DropdownMenuContent>
                    </DropdownMenu>
                  )}
                </li>
              );
            })}
          </ul>
        </ContextMenuArea>
      ) : null}
      <ConfirmDialog
        open={restoring !== null}
        onOpenChange={(open) => {
          if (!open && !busy) setRestoring(null);
        }}
        title={t("restore.title")}
        description={
          restoring ? t("restore.upload", { number: restoring.version_number }) : undefined
        }
        confirmLabel={t("restore.confirm")}
        loadingLabel={t("restore.restoring")}
        isLoading={busy}
        onConfirm={(event) => {
          event.preventDefault();
          void restore();
        }}
      />
      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(open) => {
          if (!open) setDeleting(null);
        }}
        title={t("upload.deleteTitle", { number: deleting?.version_number ?? "" })}
        description={t("upload.deleteHelp")}
        confirmLabel={t("upload.deleteConfirm")}
        isLoading={remove.isPending}
        destructive
        onConfirm={(event) => {
          event.preventDefault();
          if (!deleting) return;
          const gone = deleting.id;
          remove.mutate(
            { fileId, versionId: gone },
            {
              onSuccess: () => {
                // The page shows the current one where it showed this one.
                if (viewing === gone) onView(null);
                setDeleting(null);
                onChanged();
              },
            }
          );
        }}
      />
    </div>
  );
};
