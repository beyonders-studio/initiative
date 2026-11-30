/**
 * An item's version history: a sheet beside the page listing its versions by
 * day, newest first, each named by who made it. Choosing one shows what it
 * changed; its menu names it or puts the item back as it was then. Only
 * whoever can change the item reads it, so only they are offered it.
 */

import { Copy, History, MoreHorizontal, RotateCcw, Tag, Trash2 } from "lucide-react";
import { type FormEvent, type ReactNode, useEffect, useId, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import type { RevisionBodyContent } from "@/api/generated/initiativeAPI.schemas";
import { useFileVersions } from "@/hooks/useFiles";
import {
  type HistoryItem,
  type SaveFields,
  UnkeptBodyError,
  useItemHistory,
  useNameVersion,
  useReadVersionBody,
  useRefreshHistory,
  useVersionRestore,
} from "@/hooks/useHistory";
import { getErrorMessage } from "@/lib/errorMessage";
import { toast } from "@/lib/mascotToast";
import { Button } from "@/ui/button";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/ui/dropdown-menu";
import { Empty, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from "@/ui/empty";
import { Field } from "@/ui/field";
import { Input } from "@/ui/input";
import { Label } from "@/ui/label";
import { formatDateTime, formatDayHeading, localDayKey } from "@/ui/lib/formatDate";
import { dateTimeFormat } from "@/ui/lib/intl";
import { hour12Option } from "@/ui/lib/timeFormat";
import { LoadMore } from "@/ui/load-more";
import type { MetadataOwner } from "@/ui/properties/propertyHelpers";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/ui/sheet";
import { Skeleton } from "@/ui/skeleton";
import { StatusMessage } from "@/ui/status-message";
import { Switch } from "@/ui/switch";

import { bodyAt, bodySavedSince } from "./bodies";
import { DeleteUploadDialog, type UploadHistory, UploadNewVersion } from "./Uploads";
import { type BodyHistory, type ShownBody, VersionBodyView } from "./VersionBody";
import { type ColumnLabel, useColumnLabel, VersionChanges, Who } from "./VersionChanges";
import {
  changesIn,
  groupVersions,
  heldAt,
  namedVersions,
  type Upload,
  type Version,
  versionOf,
} from "./versions";

/** The longest name a version takes, as the server takes it. */
const VERSION_NAME_MAX_LENGTH = 120;

export interface VersionHistoryProps {
  /** What the item's history is kept as: its kind (a task, a file), or a
   *  tool plug-in table's. */
  kind: string;
  /** The item as its page holds it. */
  item: HistoryItem;
  /** Sends the item's own update, as its page does, for a restore. */
  save: SaveFields;
  /** Its initiative, whose properties its property values are of. */
  initiativeId?: number | null;
  /** The project or collection whose metadata it holds beside them. */
  owner?: MetadataOwner;
  /** What its own columns are called, where its kind names them itself. */
  label?: ColumnLabel;
  /** Its body, for an item that has one: a version's is drawn on the page,
   *  put back and copied. */
  body?: BodyHistory;
  /** Its uploaded versions, for an uploaded file: a new one is uploaded at
   *  the sheet's top, the one a version had is shown on the page, and one is
   *  deleted from the version that added it. */
  uploads?: UploadHistory;
}

/** What the page shows of the version chosen: its body, and for an uploaded
 *  file the upload that was the file then. */
type Shown = { body: ShownBody | null; upload: number | null };

/**
 * "Version history" for an item's own overflow menu, and the sheet it opens:
 * for whoever can change the item, nothing for anyone else. The page puts
 * `item` in its menu and `sheet` anywhere on itself, as it does a plug-in's
 * entries and the dialog they open. With a `body`, `view` is the body of the
 * version chosen in the sheet, which the page draws in place of its live body
 * while it is not null.
 */
export const useVersionHistoryMenu = ({
  canEdit,
  ...props
}: VersionHistoryProps & {
  /** Whether the reader can change the item, which reading its history asks. */
  canEdit: boolean;
}): { item: ReactNode; sheet: ReactNode; view: ReactNode; upload: number | null } => {
  const { t } = useTranslation("history");
  const [open, setOpen] = useState(false);
  const [shown, setShown] = useState<Shown | null>(null);
  if (!canEdit) return { item: null, sheet: null, view: null, upload: null };
  const { body } = props;
  // The page shows what the version shows beside the sheet, so the sheet is
  // docked rather than over it.
  const docked = Boolean(body || props.uploads);
  return {
    upload: shown?.upload ?? null,
    item: (
      <DropdownMenuItem onSelect={() => setOpen(true)}>
        <History className="h-4 w-4" />
        {t("open")}
      </DropdownMenuItem>
    ),
    view:
      shown?.body && body ? (
        <VersionBodyView
          key={shown.body.id}
          shown={shown.body}
          kind={props.kind}
          itemId={props.item.id}
          body={body}
        />
      ) : null,
    sheet: (
      // Docked, the page stays usable beside it while it shows the version.
      <Sheet open={open} onOpenChange={setOpen} modal={!docked}>
        <SheetContent
          side="right"
          className="flex w-full flex-col gap-0 p-0 sm:max-w-md"
          onInteractOutside={docked ? (event) => event.preventDefault() : undefined}
        >
          <SheetHeader
            className="border-b px-5"
            style={{
              paddingTop: "calc(var(--safe-area-inset-top) + 1rem)",
              paddingBottom: "1rem",
            }}
          >
            <SheetTitle>{t("title")}</SheetTitle>
            <SheetDescription>{t("description")}</SheetDescription>
          </SheetHeader>
          <HistoryBody {...props} onShow={setShown} />
        </SheetContent>
      </Sheet>
    ),
  };
};

/** The time of day a version was made. */
const timeOf = (at: string, language: string) =>
  dateTimeFormat(language, { timeStyle: "short", hour12: hour12Option() }).format(new Date(at));

const HistoryBody = ({
  kind,
  item,
  save,
  initiativeId,
  owner,
  label: own,
  body,
  uploads,
  onShow,
}: VersionHistoryProps & {
  /** Says what the page shows of the version chosen, null for the item as it
   *  is now. */
  onShow: (shown: Shown | null) => void;
}) => {
  const { t, i18n } = useTranslation(["history", "ui", "common"]);
  const switchId = useId();
  const history = useItemHistory(kind, item.id);
  const label = useColumnLabel(own);
  const restore = useVersionRestore({
    kind,
    item,
    save,
    shown: (column) => label(column) !== undefined,
  });
  const naming = useNameVersion(kind, item.id);
  const readBody = useReadVersionBody(kind, item.id);
  const refresh = useRefreshHistory(kind, item.id);
  // An uploaded file's versions, which say what may still be deleted.
  const kept = useFileVersions(uploads ? item.id : null).data;
  const [deleting, setDeleting] = useState<Upload | null>(null);
  const [namedOnly, setNamedOnly] = useState(false);
  const [chosen, setChosen] = useState<number | null>(null);
  const [restoring, setRestoring] = useState<Version | null>(null);
  const [busy, setBusy] = useState(false);
  const [named, setNamed] = useState<Version | null>(null);

  const revisions = useMemo(
    () => history.data?.pages.flatMap((page) => page.items) ?? [],
    [history.data]
  );
  const versions = useMemo(() => groupVersions(revisions), [revisions]);
  const newest = versions[0]?.id;
  const days = useMemo(() => {
    const byDay = new Map<string, Version[]>();
    for (const version of namedOnly ? namedVersions(versions) : versions) {
      const day = localDayKey(version.at);
      byDay.set(day, [...(byDay.get(day) ?? []), version]);
    }
    return [...byDay];
  }, [versions, namedOnly]);
  const more = Boolean(history.hasNextPage);

  // The body the chosen version shows, and the one before it: the page draws
  // it in place of its own, but for the current version, which it is.
  const chosenAt = chosen === null ? -1 : versions.findIndex((version) => version.id === chosen);
  const shown = useMemo((): Shown | null => {
    const version = versions[chosenAt];
    if (!version || version.id === newest) return null;
    const before = versions[chosenAt + 1];
    // The upload that was the file then, where the file has had another since.
    const then = uploads
      ? heldAt(revisions, version, { kind, id: item.id }).fields.current_version_id
      : undefined;
    const upload = typeof then === "number" ? then : null;
    const shownBody: ShownBody | null = body
      ? {
          id: version.id,
          at: version.at,
          name: version.name,
          body: bodyAt(revisions, version.id, more),
          previous: before ? bodyAt(revisions, before.id, more) : more ? "load" : null,
        }
      : null;
    return shownBody || upload !== null ? { body: shownBody, upload } : null;
  }, [body, uploads, versions, chosenAt, newest, revisions, more, kind, item.id]);
  const shownKey = JSON.stringify(shown);
  // biome-ignore lint/correctness/useExhaustiveDependencies: said again only when what it says changes
  useEffect(() => onShow(shown), [shownKey, onShow]);
  useEffect(() => () => onShow(null), [onShow]);
  // What the chosen version shows may be on a page not read yet.
  const { fetchNextPage, isFetchingNextPage } = history;
  const loading = shown?.body?.body === "load" || shown?.body?.previous === "load";
  useEffect(() => {
    if (loading && more && !isFetchingNextPage) void fetchNextPage();
  }, [loading, more, isFetchingNextPage, fetchNextPage]);

  /** The body as it was at a version, reading older history until it can be
   *  told. */
  const contentAt = async (versionId: number): Promise<RevisionBodyContent> => {
    let read = history;
    let at = bodyAt(revisions, versionId, more);
    while (at === "load") {
      read = await read.fetchNextPage();
      at = bodyAt(
        read.data?.pages.flatMap((page) => page.items) ?? [],
        versionId,
        Boolean(read.hasNextPage)
      );
    }
    if (at === "unkept") throw new UnkeptBodyError();
    return at === "current" ? (body?.current ?? {}) : readBody(at.revision);
  };

  const confirmRestore = async () => {
    if (!restoring) return;
    setBusy(true);
    try {
      // The body goes back too where it was saved since.
      const putBack =
        body && bodySavedSince(revisions, restoring.id)
          ? async () => body.save(await contentAt(restoring.id))
          : undefined;
      await restore(heldAt(revisions, restoring, { kind, id: item.id }), putBack);
    } finally {
      setBusy(false);
      setRestoring(null);
    }
  };

  const [copying, setCopying] = useState(false);
  const copy = async (version: Version) => {
    if (!body?.copy) return;
    setCopying(true);
    try {
      await body.copy(await contentAt(version.id));
      toast.success(t("copy.done"));
    } catch (error) {
      toast.error(
        error instanceof UnkeptBodyError
          ? t("body.unkept")
          : getErrorMessage(error, "history:copy.failed")
      );
    } finally {
      setCopying(false);
    }
  };

  let list: ReactNode;
  if (history.isPending) {
    list = (
      <div className="flex flex-col gap-3" aria-busy>
        {[0, 1, 2].map((each) => (
          <Skeleton key={each} className="h-12 w-full" />
        ))}
      </div>
    );
  } else if (history.isError) {
    list = <StatusMessage title={t("loadError")} onRetry={() => void history.refetch()} />;
  } else if (!days.length) {
    list = (
      <Empty>
        <EmptyHeader>
          <EmptyMedia variant="icon">
            <History />
          </EmptyMedia>
          <EmptyTitle>{t(namedOnly ? "namedEmpty" : "empty")}</EmptyTitle>
          <EmptyDescription>{t(namedOnly ? "namedEmptyHelp" : "emptyHelp")}</EmptyDescription>
        </EmptyHeader>
      </Empty>
    );
  } else {
    list = (
      <div className="flex flex-col gap-5">
        {days.map(([day, dayVersions]) => (
          <section key={day} className="flex flex-col gap-1">
            <h3 className="font-medium text-muted-foreground text-xs">
              {formatDayHeading(day, t as (key: string) => string)}
            </h3>
            <ul className="flex flex-col gap-1">
              {dayVersions.map((version) => (
                <VersionRow
                  key={version.id}
                  version={version}
                  current={version.id === newest}
                  open={chosen === version.id}
                  onToggle={() => setChosen(chosen === version.id ? null : version.id)}
                  onName={() => setNamed(version)}
                  onRestore={() => setRestoring(version)}
                  onCopy={body?.copy && !copying ? () => void copy(version) : undefined}
                  deletable={
                    uploads?.canDelete
                      ? changesIn(version.revisions, { kind, id: item.id }).uploads.filter(
                          (upload) => upload.added && kept?.some((each) => each.id === upload.id)
                        )
                      : []
                  }
                  // The last version left is the file, and stays.
                  onDelete={(kept?.length ?? 0) > 1 ? setDeleting : undefined}
                >
                  <VersionDetail
                    version={version}
                    kind={kind}
                    item={item}
                    label={label}
                    initiativeId={initiativeId}
                    owner={owner}
                    language={i18n.language}
                  />
                </VersionRow>
              ))}
            </ul>
          </section>
        ))}
      </div>
    );
  }

  return (
    <>
      {uploads ? (
        <div className="flex border-b px-5 py-3">
          <UploadNewVersion fileId={item.id} onUploaded={() => void refresh()} />
        </div>
      ) : null}
      <div className="flex items-center justify-between gap-3 border-b px-5 py-3">
        <Label htmlFor={switchId} className="text-sm">
          {t("namedOnly")}
        </Label>
        <Switch id={switchId} checked={namedOnly} onCheckedChange={setNamedOnly} />
      </div>
      <div className="flex min-h-0 flex-1 flex-col gap-5 overflow-y-auto px-5 py-4">
        {list}
        {/* Older versions, named ones among them, are a page further back. */}
        <LoadMore
          hasMore={Boolean(history.hasNextPage)}
          loading={history.isFetchingNextPage}
          onLoadMore={() => void history.fetchNextPage()}
        />
      </div>
      <ConfirmDialog
        open={restoring !== null}
        onOpenChange={(open) => {
          if (!open && !busy) setRestoring(null);
        }}
        title={t("restore.title")}
        description={
          restoring ? t("restore.description", { time: formatDateTime(restoring.at) }) : undefined
        }
        confirmLabel={t("restore.confirm")}
        loadingLabel={t("restore.restoring")}
        isLoading={busy}
        onConfirm={(event) => {
          event.preventDefault();
          void confirmRestore();
        }}
      />
      {uploads ? (
        <DeleteUploadDialog
          fileId={item.id}
          upload={deleting}
          onClose={() => setDeleting(null)}
          onDeleted={() => void refresh()}
        />
      ) : null}
      <NameDialog
        // Each version opens with its own name in the field.
        key={named?.id ?? "none"}
        version={named}
        pending={naming.pending}
        onClose={() => setNamed(null)}
        onSave={async (name) => {
          if (!named) return;
          await naming.name(named.id, name);
          setNamed(null);
        }}
      />
    </>
  );
};

/** One version in the list: when it was made (or its name) and who made it,
 *  and what can be done with it. Chosen, what it changed shows under it. */
const VersionRow = ({
  version,
  current,
  open,
  onToggle,
  onName,
  onRestore,
  onCopy,
  deletable = [],
  onDelete,
  children,
}: {
  version: Version;
  current: boolean;
  open: boolean;
  onToggle: () => void;
  onName: () => void;
  onRestore: () => void;
  /** Makes a copy of the item as it was then: for an item with a body. */
  onCopy?: () => void;
  /** The uploaded versions it added that its reader may delete. */
  deletable?: Upload[];
  /** Asks to delete one of them, where one may go. */
  onDelete?: (upload: Upload) => void;
  children: ReactNode;
}) => {
  const { t, i18n } = useTranslation("history");
  const time = timeOf(version.at, i18n.language);
  return (
    <li className="flex flex-col gap-2">
      <div className="flex items-start gap-1">
        <Button
          type="button"
          variant="ghost"
          aria-expanded={open}
          onClick={onToggle}
          className="h-auto min-w-0 flex-1 flex-col items-start gap-0.5 whitespace-normal px-2 py-1.5 text-left font-normal"
        >
          <span className="font-medium text-sm">{version.name ?? time}</span>
          <span className="text-muted-foreground text-xs">
            {version.name ? `${time} · ` : null}
            {current ? `${t("current")} · ` : null}
            <Who editors={version.editors} installs={version.installs} swept={version.swept} />
          </span>
        </Button>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button
              type="button"
              variant="ghost"
              size="icon"
              className="shrink-0"
              aria-label={t("versionMenu", { time })}
            >
              <MoreHorizontal className="size-4" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem onSelect={onName}>
              <Tag className="size-4" />
              {t(version.name ? "name.rename" : "name.action")}
            </DropdownMenuItem>
            {/* The newest version is what the item holds now. */}
            {current ? null : (
              <DropdownMenuItem onSelect={onRestore}>
                <RotateCcw className="size-4" />
                {t("restore.action")}
              </DropdownMenuItem>
            )}
            {current || !onCopy ? null : (
              <DropdownMenuItem onSelect={onCopy}>
                <Copy className="size-4" />
                {t("copy.action")}
              </DropdownMenuItem>
            )}
            {deletable.map((upload) => (
              <DropdownMenuItem
                key={upload.id}
                disabled={!onDelete}
                className="text-destructive focus:text-destructive"
                onSelect={() => onDelete?.(upload)}
              >
                <Trash2 className="size-4" />
                {t("upload.delete", { number: upload.number ?? "" })}
              </DropdownMenuItem>
            ))}
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
      {open ? children : null}
    </li>
  );
};

/** What a version changed, and on Expand each revision in it. */
const VersionDetail = ({
  version,
  kind,
  item,
  label,
  initiativeId,
  owner,
  language,
}: {
  version: Version;
  kind: string;
  item: HistoryItem;
  label: ColumnLabel;
  initiativeId?: number | null;
  owner?: MetadataOwner;
  language: string;
}) => {
  const { t } = useTranslation("history");
  const [expanded, setExpanded] = useState(false);
  const shared = { kind, item, label, initiativeId, owner };
  return (
    <div className="flex flex-col gap-3 border-l-2 pl-3">
      <VersionChanges revisions={version.revisions} {...shared} />
      {version.revisions.length > 1 ? (
        <>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="self-start"
            aria-expanded={expanded}
            onClick={() => setExpanded((was) => !was)}
          >
            {t(expanded ? "collapse" : "expand", { count: version.revisions.length })}
          </Button>
          {expanded ? (
            <ol className="flex flex-col gap-3">
              {version.revisions.map((revision) => (
                <li key={revision.id} className="flex flex-col gap-1">
                  <p className="text-muted-foreground text-xs">
                    {timeOf(revision.occurred_at, language)}
                    {" · "}
                    <Who {...versionOf([revision])} />
                  </p>
                  <VersionChanges revisions={[revision]} {...shared} />
                </li>
              ))}
            </ol>
          ) : null}
        </>
      ) : null}
    </div>
  );
};

/** Names a version, or takes its name off when left empty. */
const NameDialog = ({
  version,
  pending,
  onClose,
  onSave,
}: {
  version: Version | null;
  pending: boolean;
  onClose: () => void;
  onSave: (name: string) => Promise<void>;
}) => {
  const { t } = useTranslation(["history", "common"]);
  const formId = useId();
  const [name, setName] = useState(version?.name ?? "");
  const submit = (event: FormEvent) => {
    event.preventDefault();
    void onSave(name).catch(() => {});
  };
  return (
    <Dialog
      open={version !== null}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t(version?.name ? "name.rename" : "name.action")}</DialogTitle>
          <DialogDescription>{t("name.help")}</DialogDescription>
        </DialogHeader>
        <DialogBody>
          <form id={formId} onSubmit={submit}>
            <Field label={t("name.label")}>
              <Input
                value={name}
                onChange={(event) => setName(event.target.value)}
                maxLength={VERSION_NAME_MAX_LENGTH}
                autoFocus
              />
            </Field>
          </form>
        </DialogBody>
        <DialogFooter>
          <Button type="button" variant="outline" onClick={onClose}>
            {t("common:cancel")}
          </Button>
          <Button type="submit" form={formId} pending={pending}>
            {t("common:save")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
};
