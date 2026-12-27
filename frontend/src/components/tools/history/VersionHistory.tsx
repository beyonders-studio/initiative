/**
 * An item's version history: a sheet beside the page listing its versions by
 * day, newest first, each named by who made it. Choosing one shows what it
 * changed; its menu names it or puts the item back as it was then. Only
 * whoever can change the item reads it, so only they are offered it.
 */

import { useRouter } from "@tanstack/react-router";
import { Copy, History, MoreHorizontal, RotateCcw, Tag } from "lucide-react";
import {
  type FormEvent,
  type ReactNode,
  useCallback,
  useEffect,
  useId,
  useMemo,
  useState,
} from "react";
import { Trans, useTranslation } from "react-i18next";

import type { RevisionBodyContent, RevisionRead } from "@/api/generated/initiativeAPI.schemas";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useAuth } from "@/hooks/useAuth";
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
import { useLastVisit } from "@/hooks/useLastVisit";
import { activityLastVisitKey } from "@/lib/activityLastVisit";
import { getErrorMessage } from "@/lib/errorMessage";
import { toast } from "@/lib/mascotToast";
import { Badge } from "@/ui/badge";
import { Button } from "@/ui/button";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import { ContextMenu, ContextMenuContent, ContextMenuTrigger } from "@/ui/context-menu";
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
  DropdownMenuSeparator,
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
import type { PropertyOwner } from "@/ui/properties/propertyHelpers";
import { RibbonChoices, RibbonSubmenu } from "@/ui/ribbon";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/ui/sheet";
import { Skeleton } from "@/ui/skeleton";
import { StatusMessage } from "@/ui/status-message";
import { Switch } from "@/ui/switch";

import { bodyAt, bodySavedSince, isBodySave } from "./bodies";
import { type ColumnLabel, useColumnLabel } from "./columnLabel";
import { UploadedVersions, type UploadHistory } from "./Uploads";
import {
  type Against,
  type BodyHistory,
  LAST_OPEN,
  type ShownBody,
  VersionBodyView,
} from "./VersionBody";
import { VersionChanges, Who } from "./VersionChanges";
import {
  groupVersions,
  heldAt,
  namedVersions,
  stepsBetween,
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
  /** The project or collection whose properties it holds beside them. */
  owner?: PropertyOwner;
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

/** What the reader is looking at in the history: the version chosen, whether
 *  Show changes is on, and what it compares with (a version's id, when they
 *  last opened the item, or null for the version before). */
interface Looking {
  chosen: number | null;
  changes: boolean;
  against: string | null;
}

const NOTHING_CHOSEN: Looking = { chosen: null, changes: false, against: null };

/** Whether a version holds a change someone other than the reader made: a
 *  person, a plug-in, or the community's own sweep. */
const byOthers = (version: Pick<Version, "editors" | "installs" | "swept">, me?: number) =>
  version.swept || version.installs.length > 0 || version.editors.some((id) => id !== me);

/** The newest revision at or before a moment, among those read (newest
 *  first): the item as it stood then. */
const revisionAt = (revisions: readonly RevisionRead[], at: number) =>
  revisions.find((revision) => Date.parse(revision.occurred_at) <= at);

/**
 * "Version history" for an item's own overflow menu, which lists its latest
 * versions, and the sheet it opens: for whoever can change the item, nothing
 * for anyone else. The page puts
 * `item` in its menu and `sheet` anywhere on itself, as it does a plug-in's
 * entries and the dialog they open. With a `body`, `view` is the body of the
 * version chosen in the sheet, which the page draws in place of its live body
 * while it is not null, and `notice` offers what others changed in the body
 * since the reader last opened the item, which the page draws above it.
 *
 * When the reader last opened the item is kept on the device, as the activity
 * feed keeps their last visit. Versions since then that someone else made are
 * marked new in the sheet.
 */
export const useVersionHistoryMenu = ({
  canEdit,
  ...props
}: VersionHistoryProps & {
  /** Whether the reader can change the item, which reading its history asks. */
  canEdit: boolean;
}): {
  item: ReactNode;
  sheet: ReactNode;
  view: ReactNode;
  notice: ReactNode;
  upload: number | null;
} => {
  const { t } = useTranslation("history");
  const { user } = useAuth();
  const communityId = useActiveCommunityId();
  // Opened from an activity entry's See changes: as the page opens, and on
  // any later navigation that asks again, such as one to this same page. A
  // page drawn outside the app's router has no such entry.
  const router = useRouter({ warn: false }) as ReturnType<typeof useRouter> | undefined;
  const [asked] = useState(() => router?.state.location.state.openHistory === true);
  const [open, setOpen] = useState(asked);
  const [arrived, setArrived] = useState(asked);
  useEffect(
    () =>
      router?.subscribe("onResolved", ({ toLocation }) => {
        if (toLocation.state.openHistory !== true) return;
        setOpen(true);
        setArrived(true);
      }),
    [router]
  );
  const [shown, setShown] = useState<Shown | null>(null);
  const [looking, setLooking] = useState<Looking>(NOTHING_CHOSEN);
  const lastOpen = useLastVisit(
    canEdit && user
      ? activityLastVisitKey(user.id, communityId, `${props.kind}:${props.item.id}`)
      : null
  );
  const { body } = props;

  // What others saved of the body since the reader last opened the item.
  const since = lastOpen === null ? null : Date.parse(lastOpen);
  const history = useItemHistory(props.kind, props.item.id, Boolean(canEdit && body && since));
  const fresh = useMemo(() => {
    const revisions = history.data?.pages.flatMap((page) => page.items) ?? [];
    const saves = revisions.filter(
      (revision) =>
        since !== null && isBodySave(revision) && Date.parse(revision.occurred_at) > since
    );
    if (!saves.length) return null;
    const made = versionOf(saves);
    return byOthers(made, user?.id) ? { made, newest: revisions[0].id } : null;
  }, [history.data, since, user?.id]);
  // Read back as far as the last open: what others saved may be further back
  // than a page.
  const { hasNextPage, isFetchingNextPage, fetchNextPage } = history;
  const oldest = history.data?.pages.at(-1)?.items.at(-1)?.occurred_at;
  useEffect(() => {
    if (fresh || since === null || !oldest || Date.parse(oldest) <= since) return;
    if (hasNextPage && !isFetchingNextPage) void fetchNextPage();
  }, [fresh, since, oldest, hasNextPage, isFetchingNextPage, fetchNextPage]);

  const seeNew = useCallback(() => {
    if (!fresh) return;
    setOpen(true);
    setLooking({ chosen: fresh.newest, changes: true, against: LAST_OPEN });
  }, [fresh]);
  // Opened from the feed, the body's new changes are what was asked for.
  useEffect(() => {
    if (arrived && fresh) {
      setArrived(false);
      seeNew();
    }
  }, [arrived, fresh, seeNew]);

  if (!canEdit) return { item: null, sheet: null, view: null, notice: null, upload: null };
  // The page shows what the version shows beside the sheet, so the sheet is
  // docked rather than over it.
  const docked = Boolean(body || props.uploads);
  return {
    upload: shown?.upload ?? null,
    item: (
      <RibbonSubmenu key="history" icon={<History />} label={t("open")}>
        <RecentVersions
          kind={props.kind}
          itemId={props.item.id}
          onChoose={(chosen) => {
            setOpen(true);
            setLooking({ ...NOTHING_CHOSEN, chosen });
          }}
        />
        <DropdownMenuItem onSelect={() => setOpen(true)}>{t("all")}</DropdownMenuItem>
      </RibbonSubmenu>
    ),
    notice:
      fresh && !shown?.body ? (
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-md border bg-muted/50 px-3 py-2">
          <p className="text-sm">
            <Trans
              t={t}
              i18nKey="news.changed"
              components={{ who: <Who {...fresh.made} /> }}
              values={{ time: lastOpen ? formatDateTime(lastOpen) : "" }}
            />
          </p>
          <Button type="button" size="sm" variant="outline" onClick={seeNew}>
            {t("news.see")}
          </Button>
        </div>
      ) : null,
    view:
      shown?.body && body ? (
        <VersionBodyView
          key={shown.body.id}
          shown={shown.body}
          kind={props.kind}
          itemId={props.item.id}
          initiativeId={props.initiativeId ?? null}
          body={body}
          changes={looking.changes}
          onChanges={(changes) => setLooking((was) => ({ ...was, changes }))}
          onAgainst={(against) => setLooking((was) => ({ ...was, against }))}
        />
      ) : null,
    sheet: (
      // Docked, the page stays usable beside it while it shows the version.
      <Sheet
        open={open}
        onOpenChange={(isOpen) => {
          setOpen(isOpen);
          if (!isOpen) setLooking(NOTHING_CHOSEN);
        }}
        modal={!docked}
      >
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
          <HistoryBody
            {...props}
            looking={looking}
            onChoose={(chosen) => setLooking({ ...NOTHING_CHOSEN, chosen })}
            lastOpen={lastOpen}
            me={user?.id}
            onShow={setShown}
          />
        </SheetContent>
      </Sheet>
    ),
  };
};

/** How many versions the item's menu lists ahead of the whole history. */
const RECENT_VERSIONS = 5;

/** The item's latest versions, read as its menu lists them. */
const RecentVersions = ({
  kind,
  itemId,
  onChoose,
}: {
  kind: string;
  itemId: number;
  onChoose: (version: number) => void;
}) => {
  const { data, hasNextPage, isFetching, isError, fetchNextPage } = useItemHistory(kind, itemId);
  const read = groupVersions(data?.pages.flatMap((page) => page.items) ?? []);
  // A long sitting is one version over many pages, and the last one read may
  // go on over the next.
  const more = read.length <= RECENT_VERSIONS && hasNextPage && !isFetching && !isError;
  useEffect(() => {
    if (more) void fetchNextPage();
  }, [more, fetchNextPage]);
  const versions = read.slice(0, RECENT_VERSIONS);
  if (!versions.length) return null;
  return (
    <>
      <RibbonChoices
        choices={versions.map((version) => ({
          id: String(version.id),
          label: version.name ?? formatDateTime(version.at),
          note: <Who {...version} />,
          run: () => onChoose(version.id),
        }))}
      />
      <DropdownMenuSeparator />
    </>
  );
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
  looking,
  onChoose,
  lastOpen,
  me,
  onShow,
}: VersionHistoryProps & {
  looking: Looking;
  /** Chooses a version, or none. */
  onChoose: (version: number | null) => void;
  /** When the reader last opened the item, before this time. */
  lastOpen: string | null;
  me?: number;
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
  // The uploaded version the page shows, null for the current one.
  const [viewing, setViewing] = useState<number | null>(null);
  const [namedOnly, setNamedOnly] = useState(false);
  const [restoring, setRestoring] = useState<Version | null>(null);
  const [busy, setBusy] = useState(false);
  const [named, setNamed] = useState<Version | null>(null);
  const { chosen } = looking;
  const since = lastOpen === null ? null : Date.parse(lastOpen);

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

  // The body the chosen version shows, and what Show changes compares it
  // with: the page draws it in place of its own.
  const chosenAt = chosen === null ? -1 : versions.findIndex((version) => version.id === chosen);
  const shown = useMemo((): Shown | null => {
    const version = versions[chosenAt];
    let shownBody: ShownBody | null = null;
    if (body && version) {
      const time = Date.parse(version.at);
      // The points it may compare with, newest first: each version before it,
      // and when the reader last opened the item, where that is before it.
      const choices: Against[] = versions
        .slice(chosenAt + 1)
        .map((before) => ({ key: String(before.id), at: before.at, name: before.name }));
      if (lastOpen !== null && since !== null && since < time) {
        const at = choices.findIndex((choice) => Date.parse(choice.at) <= since);
        choices.splice(at < 0 ? choices.length : at, 0, {
          key: LAST_OPEN,
          at: lastOpen,
          name: null,
        });
      }
      const against = looking.against ?? choices.find((choice) => choice.key !== LAST_OPEN)?.key;
      // The revision compared with: undefined while it has still to be read.
      const from =
        against === undefined
          ? null
          : against === LAST_OPEN
            ? since === null
              ? null
              : (revisionAt(revisions, since)?.id ?? (more ? undefined : null))
            : Number(against);
      shownBody = {
        id: version.id,
        at: version.at,
        name: version.name,
        body: bodyAt(revisions, version.id, more),
        previous:
          from === undefined
            ? "load"
            : from === null
              ? more
                ? "load"
                : null
              : bodyAt(revisions, from, more),
        steps: typeof from === "number" ? stepsBetween(versions, from, version.id) : [],
        against: against ?? null,
        choices,
      };
    }
    // An uploaded file shows the upload chosen above its history.
    const upload = uploads ? viewing : null;
    return shownBody || upload !== null ? { body: shownBody, upload } : null;
  }, [
    body,
    uploads,
    viewing,
    versions,
    chosenAt,
    revisions,
    more,
    looking.against,
    lastOpen,
    since,
  ]);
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
                  isNew={since !== null && Date.parse(version.at) > since && byOthers(version, me)}
                  open={chosen === version.id}
                  onToggle={() => onChoose(chosen === version.id ? null : version.id)}
                  onName={() => setNamed(version)}
                  onRestore={() => setRestoring(version)}
                  onCopy={body?.copy && !copying ? () => void copy(version) : undefined}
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
        <UploadedVersions
          fileId={item.id}
          canDelete={uploads.canDelete}
          viewing={viewing}
          onView={setViewing}
          onRestore={(versionId) => save({ current_version_id: versionId })}
          onChanged={() => void refresh()}
        />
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
  isNew,
  open,
  onToggle,
  onName,
  onRestore,
  onCopy,
  children,
}: {
  version: Version;
  current: boolean;
  /** Someone else made it since the reader last opened the item. */
  isNew: boolean;
  open: boolean;
  onToggle: () => void;
  onName: () => void;
  onRestore: () => void;
  /** Makes a copy of the item as it was then: for an item with a body. */
  onCopy?: () => void;
  children: ReactNode;
}) => {
  const { t, i18n } = useTranslation("history");
  const time = timeOf(version.at, i18n.language);
  // Its ⋯, and a right click on it.
  const menu = (
    <>
      <DropdownMenuItem onSelect={onName}>
        <Tag />
        {t(version.name ? "name.rename" : "name.action")}
      </DropdownMenuItem>
      {/* The newest version is what the item holds now. */}
      {current ? null : (
        <DropdownMenuItem onSelect={onRestore}>
          <RotateCcw />
          {t("restore.action")}
        </DropdownMenuItem>
      )}
      {current || !onCopy ? null : (
        <DropdownMenuItem onSelect={onCopy}>
          <Copy />
          {t("copy.action")}
        </DropdownMenuItem>
      )}
    </>
  );
  return (
    <li className="flex flex-col gap-2">
      <ContextMenu>
        <ContextMenuTrigger asChild>
          <div className="flex items-start gap-1">
            <Button
              type="button"
              variant="ghost"
              aria-expanded={open}
              onClick={onToggle}
              className="h-auto min-w-0 flex-1 flex-col items-start gap-0.5 whitespace-normal px-2 py-1.5 text-left font-normal"
            >
              <span className="flex items-center gap-2 font-medium text-sm">
                {version.name ?? time}
                {isNew ? <Badge variant="secondary">{t("new")}</Badge> : null}
              </span>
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
              <DropdownMenuContent align="end">{menu}</DropdownMenuContent>
            </DropdownMenu>
          </div>
        </ContextMenuTrigger>
        <ContextMenuContent>{menu}</ContextMenuContent>
      </ContextMenu>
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
  owner?: PropertyOwner;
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
