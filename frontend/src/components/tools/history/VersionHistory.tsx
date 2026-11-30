/**
 * An item's version history: a sheet beside the page listing its versions by
 * day, newest first, each named by who made it. Choosing one shows what it
 * changed; its menu names it or puts the item back as it was then. Only
 * whoever can change the item reads it, so only they are offered it.
 */

import { History, MoreHorizontal, RotateCcw, Tag } from "lucide-react";
import { type FormEvent, type ReactNode, useId, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  type HistoryItem,
  type SaveFields,
  useItemHistory,
  useNameVersion,
  useVersionRestore,
} from "@/hooks/useHistory";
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

import { type ColumnLabel, useColumnLabel, VersionChanges, Who } from "./VersionChanges";
import { groupVersions, heldAt, namedVersions, type Version, versionOf } from "./versions";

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
}

/**
 * "Version history" for an item's own overflow menu, and the sheet it opens:
 * for whoever can change the item, nothing for anyone else. The page puts
 * `item` in its menu and `sheet` anywhere on itself, as it does a plug-in's
 * entries and the dialog they open.
 */
export const useVersionHistoryMenu = ({
  canEdit,
  ...props
}: VersionHistoryProps & {
  /** Whether the reader can change the item, which reading its history asks. */
  canEdit: boolean;
}): { item: ReactNode; sheet: ReactNode } => {
  const { t } = useTranslation("history");
  const [open, setOpen] = useState(false);
  if (!canEdit) return { item: null, sheet: null };
  return {
    item: (
      <DropdownMenuItem onSelect={() => setOpen(true)}>
        <History className="h-4 w-4" />
        {t("open")}
      </DropdownMenuItem>
    ),
    sheet: (
      <Sheet open={open} onOpenChange={setOpen}>
        <SheetContent side="right" className="flex w-full flex-col gap-0 p-0 sm:max-w-md">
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
          <HistoryBody {...props} />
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
}: VersionHistoryProps) => {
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
  const confirmRestore = async () => {
    if (!restoring) return;
    setBusy(true);
    try {
      await restore(heldAt(revisions, restoring, { kind, id: item.id }));
    } finally {
      setBusy(false);
      setRestoring(null);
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
  children,
}: {
  version: Version;
  current: boolean;
  open: boolean;
  onToggle: () => void;
  onName: () => void;
  onRestore: () => void;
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
