import { useLocation, useNavigate } from "@tanstack/react-router";
import type { SerializedEditorState } from "lexical";
import { Sparkles, Tag } from "lucide-react";
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  ContentKind,
  ItemMode,
  SearchEntityType,
  Tool,
  WikiPageKind,
  type WikiPageUpdate,
  WikiReadingWidth,
} from "@/api/generated/initiativeAPI.schemas";
import { summarizeWikiPage } from "@/api/generated/wikis/wikis";
import { NeedAccessOr } from "@/components/access/RequestAccess";
import { type AISummary, SummarySheet } from "@/components/ai/SummarySheet";
import { ToolCommentsPanel } from "@/components/comments/ToolCommentsPanel";
import { useExportAsMenu } from "@/components/exports/ItemExportButton";
import { ModerationMenu } from "@/components/moderation/ModerationMenu";
import { ReportButton } from "@/components/moderation/ReportButton";
import { useRegisterPrimaryCreateAction } from "@/components/navigation/CreateActionContext";
import { TagsField } from "@/components/tags/TagsField";
import { CollaborationStatusBadge } from "@/components/tools/CollaborationStatusBadge";
import { useVersionHistoryMenu } from "@/components/tools/history/VersionHistory";
import { useThemeMenu } from "@/components/tools/ThemeMenu";
import { WikiPageMenu } from "@/components/tools/wikis/WikiPageActions";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useAIEnabled } from "@/hooks/useAIEnabled";
import { useCollaboration } from "@/hooks/useCollaboration";
import { itemSaves, useHeldItem } from "@/hooks/useFieldSave";
import { useInitiative } from "@/hooks/useInitiatives";
import { useNetworkStatus } from "@/hooks/useNetworkStatus";
import { useReadOnOpen } from "@/hooks/useNotifications";
import { useItemMode, useRecordOpen } from "@/hooks/usePersonalItems";
import { propertySaves } from "@/hooks/useProperties";
import { usePropertyEnv } from "@/hooks/usePropertyEnv";
import { useRouteId } from "@/hooks/useRouteId";
import { tagSaves } from "@/hooks/useToolTags";
import {
  useAddWikiPage,
  useCopyWikiPage,
  useUpdateWikiPage,
  useWiki,
  useWikiPage,
} from "@/hooks/useWikis";
import { useCommunityPath } from "@/lib/communityUrl";
import { normalizeEditorState } from "@/lib/editorState";
import { toast } from "@/lib/mascotToast";
import { toolDetailRoute, toolRouteSegment, wikiPageRoute } from "@/lib/tools";
import { Button } from "@/ui/button";
import { Card, CardHeader, CardTitle } from "@/ui/card";
import { ModeSwitch } from "@/ui/editor/suggestions/mode-switch";
import { PropertiesField } from "@/ui/layouts/fieldEditors";
import { useDebouncedValue } from "@/ui/lib/useDebouncedValue";
import { atLeast, useRegionWidthClass } from "@/ui/lib/useWidthClass";
import { cn } from "@/ui/lib/utils";
import { EditorSkeleton, SkeletonRegion } from "@/ui/page-skeletons";
import { RibbonButton } from "@/ui/ribbon";
import { RibbonIcon } from "@/ui/ribbon-icons";
import { Sheet, SheetContent, SheetHeader, SheetTitle } from "@/ui/sheet";
import { Skeleton } from "@/ui/skeleton";
import { FileThemeProvider } from "@/ui/theme";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/ui/tooltip";

import { WikiChrome } from "./WikiChrome";
import { WikiConnectionsSheet, WikiPageConnections } from "./WikiPageConnections";
import { WikiPageNav } from "./WikiPageNav";

// The editor is the largest thing in the bundle; every other surface that
// draws one loads it on demand, and a static import here would pull it back
// into the shared chunk for all of them.
const Editor = lazy(() =>
  import("@/components/editor/editor").then((m) => ({ default: m.Editor }))
);

/** The widest a line runs at each reading width, in px: the column the page is
 *  read in, less its gutters. Written, it keeps to the same. */
const MEASURE: Readonly<Record<WikiReadingWidth, number>> = {
  [WikiReadingWidth.comfortable]: 688,
  [WikiReadingWidth.wide]: 1072,
};

const PageBodySkeleton = () => (
  <div className="space-y-4">
    <Skeleton className="h-10 w-2/3" />
    <Skeleton className="h-4 w-full" />
    <Skeleton className="h-4 w-11/12" />
    <Skeleton className="h-4 w-4/5" />
  </div>
);

/**
 * One page of a wiki: its title, its body, and what connects to it.
 *
 * The page tree is NOT here — it has taken the sidebar (see
 * `WikiSidebarContent`), which is the whole navigation model of this tool. What
 * is here is the reading column and, beneath it, the connections: what this
 * page names, and what names it.
 *
 * The body is the same Lexical editor a native document uses, so `[[ ]]` links
 * and smart chips work exactly as they do everywhere else — and the backlinks
 * below are the edges the server reads back out of them on save.
 */
export const PageView = () => {
  const { t } = useTranslation(["wikis", "common", "properties", "editor", "files"]);
  const communityId = useActiveCommunityId();
  const gp = useCommunityPath();
  const wikiId = useRouteId("wikiId");
  const pageId = useRouteId("pageId");
  const initiativeId = useRouteId("initiativeId");

  const validIds = wikiId !== null && pageId !== null && initiativeId !== null;

  // The newest body regardless of whether it has been sent, which is what the
  // reading view is shown the moment somebody stops writing. The server hears
  // about a body on a pause and, in a live room, writes it on a sweep of its
  // own — both of which finish long after the eye does.
  const latestBody = useRef<{ pageId: number; state: SerializedEditorState } | null>(null);
  const wikiQuery = useWiki(validIds ? wikiId : null);
  const pageQuery = useWikiPage(validIds ? pageId : null);
  // `mutateAsync` is referentially stable, so effects can depend on it without
  // re-running every render the way the mutation object would make them.
  const { mutateAsync: sendPage } = useUpdateWikiPage(wikiId ?? 0, pageId ?? 0);
  // Settles once every save sent so far has: what an export waits for.
  const savesInFlight = useRef<Promise<unknown>>(Promise.resolve());
  const savePage = useCallback(
    (changes: WikiPageUpdate) => {
      const sent = sendPage(changes);
      savesInFlight.current = Promise.allSettled([savesInFlight.current, sent]);
      return sent;
    },
    [sendPage]
  );
  // A version put back, which its history's sheet says it was.
  const restorePage = useUpdateWikiPage(wikiId ?? 0, pageId ?? 0);

  const canWrite = Boolean(wikiQuery.data?.can.edit);
  const initiativeQuery = useInitiative(wikiQuery.data?.initiative_id ?? null);
  const canModerate = Boolean(initiativeQuery.data?.can.moderate);
  // Viewing, Editing or Suggesting, as the reader left this page. Viewing is
  // where everyone starts, writers included, whatever their account says: a
  // wiki is read far more often than it is written.
  const itemMode = useItemMode(ContentKind.wiki_page, pageId ?? 0, canWrite, {
    suggestable: true,
    opensIn: ItemMode.viewing,
  });
  const isEditing = canWrite && itemMode.mode !== ItemMode.viewing;

  // Live co-editing, over the same room files use — a page is just
  // another body the server keeps a Yjs document for.
  const collaboration = useCollaboration({
    socketPath: validIds
      ? `${toolRouteSegment(SearchEntityType.wiki_page)}/${pageId}/collaborate`
      : null,
    // Only while somebody is writing. A wiki is read far more than it is
    // written, so a reader opens no room and costs the server nothing.
    enabled: validIds && isEditing,
    onError: (error) => {
      toast.error(t("error"), { description: error.message });
    },
  });

  const { isOnline } = useNetworkStatus();

  // The title is edited in place, and saved on a pause rather than on every
  // keystroke — renaming a page rewrites its slug, which is an address.
  //
  // What is being typed carries the page it is being typed INTO. Following a
  // link swaps the page under this component without remounting it, so a name
  // still waiting out its pause would otherwise be saved against whichever
  // page is open when the pause ends — the page you arrive at taking the name
  // of the page you came from.
  const [draft, setDraft] = useState<{ pageId: number; title: string } | null>(null);
  // What the server has already been told, so a pause and the blur behind it
  // do not both send the same rename. Cleared when the page changes.
  const sentTitle = useRef<string | null>(null);
  const loadedPageId = pageQuery.data?.id;
  useReadOnOpen(SearchEntityType.wiki_page, loadedPageId);
  // A wiki is read through its pages, so a page that opens opens the wiki,
  // which is the tab.
  const loadedWikiId = pageQuery.data?.wiki_id;
  useRecordOpen(Tool.wiki, loadedWikiId, { each: loadedPageId });
  useRecordOpen(ContentKind.wiki_page, loadedPageId);
  const loadedTitle = pageQuery.data?.title;
  useEffect(() => {
    sentTitle.current = null;
  }, [pageId]);
  useEffect(() => {
    if (loadedPageId === undefined) return;
    // Our own rename coming back from the server is not news, and the field
    // may have moved on since it was sent — so it is left as it is.
    if (sentTitle.current !== null && sentTitle.current === (loadedTitle ?? "")) return;
    sentTitle.current = null;
    setDraft({ pageId: loadedPageId, title: loadedTitle ?? "" });
  }, [loadedPageId, loadedTitle]);

  const debouncedDraft = useDebouncedValue(draft, 600);

  // One rename, however it is asked for — by the pause, or by leaving the
  // field, which is what a click straight into the tree does.
  const rename = useCallback(
    (pending: { pageId: number; title: string } | null) => {
      // `current` is compared, not required: a page starts with no name, and
      // naming one is the first thing anybody does to it.
      const current = pageQuery.data?.title ?? "";
      const next = pending?.title.trim() ?? "";
      if (!canWrite || !pending || pending.pageId !== pageId) return;
      if (!next || next === current || next === sentTitle.current) return;
      sentTitle.current = next;
      savePage({ title: next }).catch(() => {});
    },
    [canWrite, pageId, pageQuery.data?.title, savePage]
  );

  useEffect(() => {
    rename(debouncedDraft);
  }, [debouncedDraft, rename]);

  // What the field shows: what is being typed, or — in the moment between
  // following a link and that page arriving — the name of the page we are on.
  const draftTitle = draft?.pageId === pageId ? draft.title : (pageQuery.data?.title ?? "");

  // The editor reports every keystroke; the server hears about them 2s after
  // somebody stops, the same window a file autosaves on. Saving per change
  // would be a request per character — and each one re-reads the body for the
  // links it names.
  // The newest body, and a counter that says one arrived. The body itself is a
  // ref so a keystroke does not re-render the editor around the person typing.
  // It names its page for the same reason the title draft does: the words are
  // only ever meant for the page they were typed into.
  const pendingBody = useRef<{ pageId: number; state: SerializedEditorState } | null>(null);
  const [bodyRevision, setBodyRevision] = useState(0);
  const [writtenBody, setWrittenBody] = useState<{
    pageId: number;
    state: SerializedEditorState;
    at: number;
  } | null>(null);

  const onBodyChange = useCallback(
    (state: SerializedEditorState) => {
      if (!canWrite || pageId === null) return;
      pendingBody.current = { pageId, state };
      latestBody.current = { pageId, state };
      setBodyRevision((revision) => revision + 1);
    },
    [canWrite, pageId]
  );

  // A page's words never travel to another page, not even in a ref. Which
  // page they belong to is read from the address, and an address being
  // followed names no page for a moment — so this waits for the next real one
  // rather than treating that moment as a page of its own.
  const bodyOwner = useRef(pageId);
  useEffect(() => {
    if (pageId === null || bodyOwner.current === pageId) return;
    bodyOwner.current = pageId;
    pendingBody.current = null;
    latestBody.current = null;
    setWrittenBody(null);
  }, [pageId]);

  // While a room is live it owns the page's content column — it renders the
  // JSON from its Yjs state and writes both together, so the two always
  // describe the same moment. This tab stops writing over REST; with no
  // room, this is the only writer.
  const isCollaborating = collaboration.isCollaborating;
  useEffect(() => {
    if (bodyRevision === 0 || pendingBody.current === null) return;
    const timer = setTimeout(() => {
      const body = pendingBody.current;
      if (body === null) return;
      pendingBody.current = null;
      // Words left over from the page before are not this page's words, and
      // the page they were written into has been rebuilt behind us.
      if (body.pageId !== pageId || isCollaborating) return;
      savePage({ content: { ...body.state } }).catch(() => {});
    }, 2000);
    return () => clearTimeout(timer);
  }, [bodyRevision, pageId, savePage, isCollaborating]);

  // A page nobody has typed in yet is stored as `{}` — the column's default —
  // and a root with no children is the same thing said differently. Lexical
  // refuses either as a starting state, so both are handed over as "no state"
  // and it builds its own empty document.
  const servedBody = useMemo(() => {
    const stored = pageQuery.data?.content as SerializedEditorState | undefined;
    const children = stored?.root?.children;
    return Array.isArray(children) && children.length > 0 ? stored : null;
  }, [pageQuery.data?.content]);

  const wiki = wikiQuery.data;
  const page = pageQuery.data;
  // What was saved shows until the page is read again.
  const tagHolder = useMemo(() => ({ tags: page?.tags ?? [] }), [page?.tags]);
  const pageTags =
    useHeldItem(tagSaves[ContentKind.wiki_page], page?.id ?? 0, tagHolder).tags ?? [];
  const theme = useThemeMenu(Tool.wiki, wiki);
  // Stores the name and body as they are here now, before the server exports
  // its own copy: neither pause is waited out, and a room stores its own body.
  const saveForExport = async () => {
    if (!canWrite) return;
    await savesInFlight.current;
    const inRoom = isEditing && collaboration.hasSynced;
    const changes: WikiPageUpdate = {};
    const name = draftTitle.trim();
    if (name && name !== (page?.title ?? "") && name !== sentTitle.current) {
      sentTitle.current = name;
      changes.title = name;
    }
    const unsent = pendingBody.current;
    if (unsent?.pageId === pageId && !inRoom) {
      pendingBody.current = null;
      changes.content = { ...unsent.state };
    }
    if (Object.keys(changes).length > 0) {
      try {
        await savePage(changes);
      } catch (error) {
        // Still to be sent, unless something newer has been written.
        if (changes.content) pendingBody.current ??= unsent;
        if (changes.title) sentTitle.current = null;
        throw error;
      }
    }
    if (inRoom) await collaboration.save();
  };
  // A report draws the widgets on screen, which in a live room are ahead of
  // the cached page; each change renders, so the newest body is read here.
  const written = latestBody.current;
  const exportAs = useExportAsMenu(Tool.wiki, wiki, {
    page: page && {
      ...page,
      content: written?.pageId === page.id ? written.state : page.content,
    },
    save: saveForExport,
  });
  const copyPage = useCopyWikiPage(wikiId ?? 0);
  const history = useVersionHistoryMenu({
    kind: ContentKind.wiki_page,
    item: page ?? { id: pageId ?? 0 },
    canEdit: canWrite,
    initiativeId: wikiQuery.data?.initiative_id ?? null,
    save: (patch) => restorePage.mutateAsync(patch),
    body: page
      ? {
          kind: "document",
          current: page.content,
          // Read as the page is read: the reading view's editor, read-only.
          draw: (content) => (
            <Editor
              editorSerializedState={normalizeEditorState(content)}
              readOnly
              showToolbar={false}
              className="rounded-none border-0 bg-transparent shadow-none"
              initiativeId={initiativeId}
              subject={`wiki_page:${page.id}`}
              supportsEntityMentions
              compact
            />
          ),
          // Over the body it holds now; an open room takes it as an edit.
          save: async (content) => {
            // Whole, the suggestions it held with it.
            await restorePage.mutateAsync({
              content,
              content_version: page.content_version,
              replaces_suggestions: true,
            });
            // What was typed here before is not the page any more.
            pendingBody.current = null;
            latestBody.current = null;
            setWrittenBody(null);
          },
          copy: async (content) => {
            const copy = await copyPage.mutateAsync({ pageId: page.id, content });
            void navigate({ to: gp(wikiPageRoute(initiativeId, copy.wiki_id, copy.id)) });
          },
        }
      : undefined,
  });

  // Putting the eye back on. What was just typed is kept for the reading view,
  // and what has not been sent is sent now rather than waiting out a pause
  // nobody is going to finish — otherwise the page is read back as it was
  // before the edit, or as nothing at all if it had never been written to.
  const wasEditing = useRef(false);
  useEffect(() => {
    if (!validIds) return;
    if (isEditing) {
      wasEditing.current = true;
      return;
    }
    if (!wasEditing.current) return;
    wasEditing.current = false;

    const written = latestBody.current;
    if (!written || written.pageId !== pageId) return;
    setWrittenBody({ ...written, at: Date.now() });

    const unsent = pendingBody.current;
    if (!unsent || unsent.pageId !== pageId) return;
    pendingBody.current = null;
    if (isCollaborating) return;
    savePage({ content: { ...unsent.state } }).catch(() => {});
  }, [isEditing, validIds, pageId, isCollaborating, savePage]);

  // What the editor is handed, and a token that changes with it.
  //
  // Lexical reads its starting state ONCE, at mount, so a body that arrives
  // later — the save that just landed, the page you clicked — only reaches the
  // screen if the editor is rebuilt for it. The token is part of the reading
  // key alone: rebuilding the editor somebody is typing in would take their
  // cursor with it.
  const ownBody = writtenBody?.pageId === pageId ? writtenBody : null;
  const body = ownBody?.state ?? servedBody;
  const bodyToken = ownBody ? `own:${ownBody.at}` : `served:${page?.updated_at ?? "none"}`;

  // Arriving at a heading. The editor stamps each heading's anchor on the
  // element as it renders, so this waits for the body to be on screen rather
  // than firing on navigation — a page opened from a heading in the sidebar is
  // usually being fetched at the moment the link is followed.
  const hash = useLocation({ select: (location) => location.hash });
  useEffect(() => {
    if (!hash || !page) return;
    let cancelled = false;
    const find = () => {
      if (cancelled) return;
      const heading = document.getElementById(hash);
      if (heading) heading.scrollIntoView({ behavior: "smooth", block: "start" });
      else requestAnimationFrame(find);
    };
    requestAnimationFrame(find);
    return () => {
      cancelled = true;
    };
  }, [hash, page]);

  // The conversation is a drawer: a wiki is browsed, and talking about a page
  // is a different activity from reading it.
  const [commentsOpen, setCommentsOpen] = useState(false);
  const { isEnabled: aiEnabled } = useAIEnabled(wikiQuery.data?.initiative_id ?? null);
  const [summaryOpen, setSummaryOpen] = useState(false);
  // One page's summary; reading another page starts afresh.
  const [summary, setSummary] = useState<{ pageId: number; written: AISummary } | null>(null);
  // A page's tags are about the page rather than part of reading it, so they
  // wait in a drawer of their own too. Its wiki's properties are facts about
  // it, which sit under its title, as a document's do.
  const [tagsOpen, setTagsOpen] = useState(false);
  const owner = wikiId === null ? undefined : { kind: Tool.wiki, id: wikiId };
  const propertyEnv = usePropertyEnv({
    initiativeId: wikiQuery.data?.initiative_id ?? null,
    owner,
    enabled: isEditing,
  });
  // Reading or writing. Kept in the address, because the bar over the page and
  // the page's row in the tree both offer it from different React trees, and
  // because a page being edited is then a thing you can link to or reload into.
  // Reading is where everyone starts, writers included.

  // Whether there is gutter to put the rail in: the row the words and the
  // rail share, which opening the rail does not resize.
  const [row, setRow] = useState<HTMLDivElement | null>(null);
  const railFitsBeside = atLeast(useRegionWidthClass(row), "md");
  // Whether the connections rail is showing. A per-visit choice: it is
  // reading furniture, not a setting.
  const [showConnections, setShowConnections] = useState(true);
  // Whether the rail was asked for out loud. Beside the words it is furniture
  // and can simply be there; over them it is an interruption, so a narrow
  // screen waits to be asked rather than opening a drawer on arrival.
  const [railAsked, setRailAsked] = useState(false);

  const createPage = useAddWikiPage(wikiId ?? 0, initiativeId ?? 0);
  const navigate = useNavigate();
  const addPage = () => createPage.mutate({});

  // The screen's primary create action is a page, not another wiki — this is
  // the inside of one.
  useRegisterPrimaryCreateAction(canWrite ? { run: addPage, label: t("pages.newPage") } : null);

  if (wikiId === null || pageId === null || initiativeId === null || pageQuery.isError) {
    return (
      <NeedAccessOr
        error={pageQuery.error}
        entity={pageId === null ? undefined : { kind: "wiki_page", id: pageId }}
      >
        <Card className="mx-auto mt-10 max-w-md">
          <CardHeader>
            <CardTitle>{t("pages.notFound")}</CardTitle>
          </CardHeader>
        </Card>
      </NeedAccessOr>
    );
  }

  // The wiki is what the chrome is made of, and it is cached across every page
  // in it — so only the first arrival waits. After that the chrome stays put
  // and the column beneath it is what changes, which is what stops a click on
  // a page from blanking the screen and the sidebar with it.
  if (!wiki) {
    return (
      <SkeletonRegion className="p-6">
        <EditorSkeleton />
      </SkeletonRegion>
    );
  }

  const pageRef = { type: SearchEntityType.wiki_page, id: pageId };
  const isComfortable = wiki.reading_width === WikiReadingWidth.comfortable;
  // Asked for, allowed by the wiki, and there is a page to have connections.
  const railOpen = showConnections && wiki.show_connections && Boolean(page);
  const sheetOpen = railOpen && !railFitsBeside && railAsked;
  // What the toggle shows is what is on screen: beside the words the rail is
  // there from the start, while a drawer is shut until it is asked for.
  const connectionsShown = railFitsBeside ? showConnections : sheetOpen;
  // A reader has nothing to open on a page that carries none.
  const offersTags = Boolean(page) && (canWrite || Boolean(page?.tags.length));

  return (
    <>
      <div className="flex h-full min-h-0 flex-col">
        <WikiChrome
          wiki={wiki}
          pageTitle={isEditing ? draftTitle : page?.title || t("common:untitled")}
          pageId={page?.id}
          onRename={isEditing ? (value) => setDraft({ pageId, title: value }) : undefined}
          // Leaving the field sends the name now. Clicking a page in the tree
          // blurs before it navigates, so a rename typed and immediately
          // walked away from lands on the page it was typed into.
          onRenameCommit={isEditing ? () => rename(draft) : undefined}
          pageUpdatedAt={page?.updated_at}
          canWrite={canWrite}
          modeSwitch={
            canWrite && !isEditing ? (
              <ModeSwitch mode={itemMode.mode} onChange={itemMode.set} />
            ) : undefined
          }
          isDraft={page?.is_draft ?? false}
          onPublish={() =>
            savePage({ is_draft: false }).then(
              () => toast.success(t("page.published")),
              () => {}
            )
          }
          onOpenComments={() => setCommentsOpen(true)}
          onToggleConnections={() => {
            setRailAsked(true);
            setShowConnections(!connectionsShown);
          }}
          connectionsOpen={connectionsShown}
          trailing={
            <>
              {offersTags ? (
                <Tooltip>
                  <TooltipTrigger asChild>
                    <Button
                      variant="ghost"
                      size="icon"
                      className="size-8"
                      onClick={() => setTagsOpen(true)}
                      aria-label={t("common:toolSettings.tags")}
                    >
                      <Tag className="size-4" aria-hidden />
                    </Button>
                  </TooltipTrigger>
                  <TooltipContent>{t("common:toolSettings.tags")}</TooltipContent>
                </Tooltip>
              ) : null}
              {page && page.id === pageId && page.kind === WikiPageKind.page ? (
                <>
                  {/* Being written, its ribbon has the mode, the summary and
                      the history, where a document's does. */}
                  {aiEnabled && !isEditing ? (
                    <Tooltip>
                      <TooltipTrigger asChild>
                        <Button
                          variant="ghost"
                          size="icon"
                          className="size-8"
                          onClick={() => setSummaryOpen(true)}
                          aria-label={t("editor:summary.title")}
                        >
                          <Sparkles className="size-4" aria-hidden />
                        </Button>
                      </TooltipTrigger>
                      <TooltipContent>{t("editor:summary.title")}</TooltipContent>
                    </Tooltip>
                  ) : null}
                  <ReportButton
                    targetType={SearchEntityType.wiki_page}
                    targetId={page.id}
                    authorId={page.created_by}
                    className="size-8"
                  />
                  {isEditing ? null : (
                    <WikiPageMenu
                      wiki={wiki}
                      page={page}
                      canWrite={canWrite}
                      initiativeId={initiativeId}
                      history={history.item}
                      exportAs={exportAs}
                    />
                  )}
                  {/* Taken down or held, the page is gone, so the reader is
                      put back at the wiki's front page. */}
                  <ModerationMenu
                    targetType={SearchEntityType.wiki_page}
                    targetId={page.id}
                    canModerate={canModerate}
                    communityId={page.community_id}
                    className="size-8"
                    onGone={() =>
                      void navigate({
                        to: gp(toolDetailRoute(Tool.wiki, wiki.initiative_id, wikiId)),
                      })
                    }
                  />
                </>
              ) : null}
            </>
          }
        />

        <div ref={setRow} className="flex min-h-0 flex-1">
          {/* Read, the page scrolls here. Written, the editor is the height
              of what is left and scrolls itself, the way a document's does, so
              its toolbar stays in reach however long the page runs. */}
          <div
            className={cn(
              "min-w-0 flex-1",
              isEditing ? "flex flex-col overflow-hidden" : "overflow-y-auto"
            )}
          >
            {/* The measure. The surface is the window; the words are not, so
                the column is centred in whatever space is left and capped at a
                line length somebody can actually read. Capping it is also what
                keeps the rail from moving the text: on a wide screen the rail
                takes gutter, and the column does not shift at all. Written,
                the editor has all the room, which its ribbon needs, and caps
                its own text. */}
            <div
              className={
                isEditing
                  ? "flex min-h-0 w-full flex-1 flex-col p-3 sm:p-6"
                  : cn(
                      "mx-auto w-full px-6 py-8 md:px-10",
                      isComfortable ? "max-w-3xl" : "max-w-6xl"
                    )
              }
            >
              {/* The row has to BE this page: a body from the page before it
                  is not this page's body, however briefly it is held. */}
              {page && page.id === pageId && itemMode.ready ? (
                <>
                  <FileThemeProvider
                    theme={theme.shown}
                    brandName={t("files:theme.brand")}
                    className="contents"
                  >
                    <Suspense fallback={<PageBodySkeleton />}>
                      {/* What others changed since the reader last opened it,
                          and a version chosen in its history, while it is. The
                          page stays, hidden, so nothing being written is lost. */}
                      {history.notice}
                      {history.view}
                      <div hidden={Boolean(history.view)} className="contents">
                        <div className={cn("shrink-0 empty:hidden", isEditing ? "mb-3" : "mb-6")}>
                          <PropertiesField
                            saves={itemSaves(propertySaves[ContentKind.wiki_page], page.id)}
                            env={propertyEnv}
                            id={page.id}
                            properties={page.properties ?? []}
                            readOnly={!isEditing}
                            initiativeId={wiki.initiative_id}
                            owner={owner}
                            canOpen={{ tool: Tool.wiki, id: wikiId }}
                            updatedAt={page.updated_at}
                          />
                        </div>
                        <Editor
                          // Rebuilt rather than switched: the editor captures
                          // whether it is collaborative at first mount and never
                          // re-reads it, so flipping that on a live instance is
                          // outside its contract. Changing the key hands it a fresh
                          // one for the mode being entered.
                          key={`${pageId}:${isEditing ? "edit" : `read:${bodyToken}`}`}
                          editorSerializedState={body ?? undefined}
                          onSerializedChange={onBodyChange}
                          readOnly={!isEditing}
                          showToolbar={isEditing}
                          // Reading a wiki is reading a web page, so the sheet a
                          // document draws itself comes off. Wiki-local: the class
                          // overrides the variant here and changes nothing about how
                          // a document renders.
                          className={cn(
                            isEditing
                              ? "min-h-0 flex-1"
                              : "rounded-none border-0 bg-transparent shadow-none"
                          )}
                          collaborative={collaboration.isReady}
                          providerFactory={collaboration.providerFactory}
                          // Always on, so the body the room is handed stays current
                          // between sweeps for anyone reading it over REST.
                          trackChanges
                          hasSynced={collaboration.hasSynced}
                          initiativeId={initiativeId}
                          subject={`wiki_page:${pageId}`}
                          supportsEntityMentions
                          suggestable={{
                            subjectType: "wiki_page",
                            subjectId: pageId,
                            mode: itemMode.mode,
                            onModeChange: itemMode.set,
                          }}
                          // Being read, the body has no sheet of its own and the
                          // reading column is its gutter. Being written, it is back
                          // inside a bordered editor, and words against that border
                          // are words with no margin — so it takes the same gutter a
                          // document's editor does.
                          compact={!isEditing}
                          fileName={isEditing ? draftTitle : page?.title}
                          menus={
                            isEditing
                              ? {
                                  file: [exportAs, history.item],
                                  design: theme.design,
                                  ai: aiEnabled ? (
                                    <RibbonButton
                                      icon={<RibbonIcon name="summary" />}
                                      label={t("editor:summary.title")}
                                      title={t("editor:summary.generateDescription")}
                                      pressed={summaryOpen}
                                      onClick={() => setSummaryOpen(true)}
                                    />
                                  ) : null,
                                  end: (
                                    <CollaborationStatusBadge
                                      connectionStatus={collaboration.connectionStatus}
                                      collaborators={collaboration.collaborators}
                                      isCollaborating={collaboration.isCollaborating}
                                      isSynced={collaboration.isSynced}
                                      isOnline={isOnline}
                                    />
                                  ),
                                  measure: MEASURE[wiki.reading_width],
                                }
                              : undefined
                          }
                        />
                      </div>
                    </Suspense>
                  </FileThemeProvider>
                  {/* Where to go from here. Reading furniture: somebody who is
                      writing is not looking for the way out of the page. */}
                  {isEditing ? null : (
                    <WikiPageNav wikiId={wikiId} initiativeId={initiativeId} currentId={pageId} />
                  )}
                </>
              ) : (
                <PageBodySkeleton />
              )}
            </div>
          </div>

          {/* The rail: where this page leads. The contents of the page itself
              are in the sidebar, under the page — one outline, in the column
              that already carries the navigation.

              Beside the words when there is gutter for it, which is the width
              at which opening it moves nothing. */}
          {railOpen && railFitsBeside ? (
            <div className="flex w-72 shrink-0 flex-col overflow-y-auto py-6 pr-6">
              <WikiPageConnections entity={pageRef} initiativeId={wiki.initiative_id} />
            </div>
          ) : null}
        </div>
      </div>

      {/* Too narrow to sit beside the words, so it opens over them instead —
          the control means the same thing at every width. */}
      <WikiConnectionsSheet
        entity={pageRef}
        initiativeId={wiki.initiative_id}
        open={sheetOpen}
        onOpenChange={(open) => !open && setShowConnections(false)}
      />

      <Sheet open={tagsOpen && offersTags} onOpenChange={setTagsOpen}>
        <SheetContent side="right" className="flex w-full flex-col gap-0 p-0 sm:max-w-md">
          <SheetHeader className="border-b px-5 py-4">
            <SheetTitle>{t("common:toolSettings.tags")}</SheetTitle>
          </SheetHeader>
          <div className="min-h-0 flex-1 space-y-6 overflow-y-auto px-5 py-4">
            {page ? (
              <TagsField
                id={page.id}
                label={t("common:toolSettings.tags")}
                tags={pageTags}
                saves={itemSaves(tagSaves[ContentKind.wiki_page], page.id)}
                readOnly={!canWrite}
                initiativeId={wiki.initiative_id}
                canOpen={{ tool: Tool.wiki, id: wikiId }}
                updatedAt={page.updated_at}
                hideLabel
              />
            ) : null}
          </div>
        </SheetContent>
      </Sheet>

      {history.sheet}
      {theme.dialog}
      <SummarySheet
        open={summaryOpen}
        onOpenChange={setSummaryOpen}
        request={(options, signal) => summarizeWikiPage(communityId, pageId, options, signal)}
        summary={summary?.pageId === pageId ? summary.written : null}
        onSummaryChange={(written) => setSummary(written ? { pageId, written } : null)}
      />

      {/* Hidden until asked for: browsing a wiki is reading it, and the
          conversation about it is a different activity. */}
      <Sheet open={commentsOpen} onOpenChange={setCommentsOpen}>
        <SheetContent side="right" className="flex w-full flex-col gap-0 p-0 sm:max-w-lg">
          <SheetHeader className="border-b px-5 py-4">
            <SheetTitle className="sr-only">{t("comments")}</SheetTitle>
          </SheetHeader>
          <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">
            {/* The page's thread, not the wiki's: a note about the rota
                belongs on the rota. The wiki still answers for whether there
                is one at all, and for who may read it. */}
            <ToolCommentsPanel
              tool={Tool.wiki}
              entity={wiki}
              target={{ type: SearchEntityType.wiki_page, id: pageId }}
            />
          </div>
        </SheetContent>
      </Sheet>
    </>
  );
};
