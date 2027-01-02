import { partialMatchKey } from "@tanstack/react-query";
import { useNavigate, useParams } from "@tanstack/react-router";
import type { SerializedEditorState } from "lexical";
import { ListTree, Loader2, Maximize2, Minimize2, Save } from "lucide-react";
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { API_BASE_URL } from "@/api/client";
import { generateSummary, notifyMentions, readFile } from "@/api/generated/files/files";
import {
  ContentKind,
  FileKind,
  type FileRead,
  FileType,
  ItemMode,
  Tool,
} from "@/api/generated/initiativeAPI.schemas";
import { invalidate, q } from "@/api/query-keys";
import { type AISummary, SummarySheet, useSummarySheet } from "@/components/ai/SummarySheet";
import { ToolCommentsPanel } from "@/components/comments/ToolCommentsPanel";
import { ToolRelationsPanel } from "@/components/entities/ToolRelationsPanel";
import { useExportAsMenu } from "@/components/exports/ItemExportButton";
import { CollaborationStatusBadge } from "@/components/tools/CollaborationStatusBadge";
import { fileBody } from "@/components/tools/files/detail/fileBodies";
import { ReadOnlyFileBody } from "@/components/tools/files/detail/ReadOnlyFileBody";
import { clearWhiteboardSceneCache } from "@/components/tools/files/whiteboardSceneCache";
import { useVersionHistoryMenu } from "@/components/tools/history/VersionHistory";
import { useThemeMenu } from "@/components/tools/ThemeMenu";
import { ToolAccessStatus } from "@/components/tools/ToolAccessStatus";
import { ToolChest, ToolChestSegment } from "@/components/tools/ToolChest";
import { ToolItemPageMenu } from "@/components/tools/ToolItemMenu";
import { ToolPageHeader } from "@/components/tools/ToolPageHeader";
import { ToolProperties } from "@/components/tools/ToolProperties";
import { useAIEnabled } from "@/hooks/useAIEnabled";
import { useAuth } from "@/hooks/useAuth";
import { useCanonicalInitiativeId } from "@/hooks/useCanonicalInitiativeId";
import { useCollaboration } from "@/hooks/useCollaboration";
import { useCommunities } from "@/hooks/useCommunities";
import { useCopyFile, useFile, useSetFileCache, useUpdateFile } from "@/hooks/useFiles";
import { useNetworkStatus } from "@/hooks/useNetworkStatus";
import { useReadOnOpen } from "@/hooks/useNotifications";
import { useItemMode, useRecordOpen } from "@/hooks/usePersonalItems";
import { useRouteId } from "@/hooks/useRouteId";
import { useServerForm } from "@/hooks/useServerForm";
import { uploadAttachment } from "@/lib/attachmentUtils";
import { useCommunityPath } from "@/lib/communityUrl";
import { toast } from "@/lib/mascotToast";
import { findNewMentions } from "@/lib/mentionUtils";
import { toolDetailRoute, toolListRoute, toolRouteSegment, toolSettingsRoute } from "@/lib/tools";
import { CollaborationError } from "@/lib/yjs/CollaborationProvider";
import { Button } from "@/ui/button";
import { Checkbox } from "@/ui/checkbox";
import { DropdownMenuCheckboxItem } from "@/ui/dropdown-menu";
import { FeaturedImageProvider } from "@/ui/editor/context/featured-image-context";
import {
  DocumentOutlinePanel,
  DocumentOutlineScope,
  useDocumentOutline,
} from "@/ui/editor/DocumentOutline";
import { ModeSwitch } from "@/ui/editor/suggestions/mode-switch";
import { Input } from "@/ui/input";
import { Label } from "@/ui/label";
import { isStoredFileType } from "@/ui/lib/fileTypes";
import { useRelativeTime } from "@/ui/lib/useRelativeTime";
import { cn } from "@/ui/lib/utils";
import { FileDetailSkeleton } from "@/ui/page-skeletons";
import { RibbonButton } from "@/ui/ribbon";
import { RibbonIcon } from "@/ui/ribbon-icons";
import { FileThemeProvider } from "@/ui/theme";

import { FileCollections } from "./FileCollections";
import { FileFeaturedImage } from "./FileFeaturedImage";
import { useLightOrDark } from "./LightOrDark";
import { usePrintFile } from "./usePrintFile";

/** Whether two bodies hold the same values. Postgres keeps a body's keys in an
 *  order of its own, so its text never matches the editor's. Each way round
 *  stops at the first difference; both together are equality. */
const sameBody = (a: unknown, b: unknown) => partialMatchKey([a], [b]) && partialMatchKey([b], [a]);

export const FilePage = () => {
  const { t } = useTranslation(["files", "properties", "common", "editor"]);
  const { communityId: communityIdParam } = useParams({ strict: false }) as {
    communityId: string;
  };
  const fileId = useRouteId("fileId");
  const setFileCache = useSetFileCache();
  const { user, token } = useAuth();
  const { activeCommunityId } = useCommunities();
  const communityId = Number(communityIdParam);
  const gp = useCommunityPath();
  const sidePanel = useSummarySheet("file-side-panel-open");
  const outline = useDocumentOutline();
  const [aiSummary, setAiSummary] = useState<AISummary | null>(null);
  const [featuredImageUrl, setFeaturedImageUrl] = useState<string | null>(null);
  const [isUploadingFeaturedImage, setIsUploadingFeaturedImage] = useState(false);
  // What the body last reported, and for which file: the page's copy of
  // the edit, read by the dirty check and the saves. Nothing until the body
  // reports — the editor reads the saved body once, at mount, and this copy is
  // never replaced by a later answer, so the two cannot come to disagree.
  const [edited, setEdited] = useState<{ fileId: number; content: unknown } | null>(null);
  // How many times its body was put back from its history: the body is drawn
  // afresh after each, as an editor reads its content once, when it mounts.
  const [restored, setRestored] = useState(0);
  const [autosaveEnabled, setAutosaveEnabled] = useState(true);
  const [collaborationEnabled, setCollaborationEnabled] = useState(true);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const isAutosaveRef = useRef(false);
  // Called once the save in flight has settled.
  const saveWaitersRef = useRef<(() => void)[]>([]);

  // Network status for offline detection
  const { isOnline } = useNetworkStatus();
  const isOnlineRef = useRef(isOnline);
  isOnlineRef.current = isOnline;

  const fileQuery = useFile(fileId);
  const file = fileQuery.data;
  const { isEnabled: isAIEnabled } = useAIEnabled(file?.initiative_id ?? null);
  const bodyKind = file ? fileBody(file.file_type) : null;
  // Whether this file's room is in play: a body that joins none has no
  // work in a Yjs doc to hand over, and no connection to show.
  const joinsRoom = collaborationEnabled && (!bodyKind || bodyKind.roomSyncMs !== undefined);

  // Collaboration hook - only enable when we have a valid file ID and a
  // body that joins a room. The WebSocket opens lazily when something calls
  // `providerFactory`: Lexical's CollaborationPlugin (inside <Editor>) or a
  // body binding its own editor to the room's Y.Doc. Leaving `enabled` on
  // while the type is still loading matters: gating on the fetched type would
  // delay Lexical's CollaborationPlugin initial mount past the first render
  // where `<Editor>` appears, which regresses the collab bootstrap and leaves
  // Lexical stuck on "Syncing document…".
  const collaboration = useCollaboration({
    socketPath: fileId !== null ? `${toolRouteSegment(Tool.file)}/${fileId}/collaborate` : null,
    enabled: joinsRoom && fileId !== null,
    onError: (error) => {
      const lostConnection = error instanceof CollaborationError && error.recoverable;
      // Offline, the offline warning below already says the room is out of reach.
      if (!(lostConnection && !isOnlineRef.current)) {
        toast.error(t("detail.collaborationFailed"), {
          description: error.message || t("detail.collaborationFailedDescription"),
        });
      }
      // Only a refusal ends the session. A lost connection leaves the provider
      // trying, and turning collaboration off here would tear down the socket
      // that is going to carry this tab's work back — anything typed during an
      // outage lives in the local doc until the sync handshake hands it over.
      if (!(error instanceof CollaborationError) || !error.recoverable) {
        setCollaborationEnabled(false);
      }
    },
  });

  // The name follows the file until somebody starts renaming it: a
  // refetch — a comment on this file, a window coming back to the front —
  // must not take a half-typed name away, and a rename by somebody else must
  // still arrive while nobody here is typing one.
  const titleField = useServerForm(file, (loaded) => ({ title: loaded?.name ?? "" }), file?.id);
  const title = titleField.values.title;
  const setTitle = (next: string) => titleField.set({ title: next });
  // Whether the name field is being typed in right now. Autosave waits it out
  // so the Save button beside the field stays put for as long as it is wanted.
  const [titleHasFocus, setTitleHasFocus] = useState(false);
  // The path supplies the initiative while this loads, but the entity is the
  // authority once it arrives — a URL naming a different one is corrected
  // rather than left to build links into an initiative it isn't in.
  const initiativeId = useCanonicalInitiativeId(file?.initiative_id);
  const relativeUpdatedAt = useRelativeTime(file?.updated_at);

  // Track recently viewed files so the layout header tabs bar can surface
  // them. Mirrors the pattern in ProjectDetailPage.
  const viewedFileId = fileQuery.data?.id;
  useReadOnOpen(Tool.file, viewedFileId);
  useRecordOpen(Tool.file, viewedFileId);

  // Which file the featured image below was filled in from. Filled in
  // once per file, for the reason the body's copy is: a later answer
  // replacing it would leave the page believing it matches the server.
  const seededFileRef = useRef<number | null>(null);

  useEffect(() => {
    seededFileRef.current = null;
  }, [fileId]);

  // Lock body scroll while the editor is in fullscreen so wheel events
  // over the overlay don't bleed through to the page beneath.
  useEffect(() => {
    if (!isFullscreen) return;
    const body = window.document.body;
    const previousOverflow = body.style.overflow;
    body.style.overflow = "hidden";
    return () => {
      body.style.overflow = previousOverflow;
    };
  }, [isFullscreen]);

  useEffect(() => {
    if (!file) {
      return;
    }
    // Tags are written the moment they are picked, so they go on following the
    // server whether or not the rest has been filled in.
    if (seededFileRef.current === file.id) {
      return;
    }
    // Opening a file already in the React Query cache renders it from that
    // snapshot before this mount's fetch has been anywhere. It predates
    // whatever else has happened since, so it is filled in but not committed:
    // every answer up to and including this mount's own is taken, and only
    // that one closes the door.
    if (fileQuery.isFetchedAfterMount) {
      seededFileRef.current = file.id;
    }
    setFeaturedImageUrl(file.featured_image_url ?? null);
  }, [file, fileQuery.isFetchedAfterMount]);

  const saved = useMemo(() => (file ? fileBody(file.file_type).saved(file) : undefined), [file]);
  const editedBody = edited?.fileId === fileId ? edited.content : undefined;
  const bodyIsDirty = useMemo(
    () => editedBody !== undefined && !sameBody(editedBody, saved),
    [editedBody, saved]
  );
  // An edit the saved body holds is done with. Kept, it would read as unsaved
  // work once somebody else's edit moves the saved body on.
  useEffect(() => {
    if (editedBody !== undefined && !bodyIsDirty) setEdited(null);
  }, [editedBody, bodyIsDirty]);
  // What a save carries for the body: the edit, or the saved body echoed back.
  const contentForSave = (editedBody ?? saved) as Record<string, unknown>;
  // Server-computed: already capped at "read" when the community's content is
  // frozen (read_only lifecycle status) or access is via a read-level grant.
  // Write or owner may also moderate the file's comments.
  const canEditFile = Boolean(user) && Boolean(file?.can.edit);
  // A document is switched in its toolbar, where Suggesting is too.
  const isDocument = file?.file_type === FileType.lexical;
  const itemMode = useItemMode(ContentKind.file, fileId ?? 0, canEditFile, {
    suggestable: isDocument,
  });
  const editing = canEditFile && itemMode.mode !== ItemMode.viewing;
  // Split by what a save would carry: a rename and the rest of the file
  // are committed on different terms — see the autosave effect.
  const nameIsDirty = Boolean(file) && title?.trim() !== file?.name?.trim();
  const imageIsDirty = (file?.featured_image_url ?? null) !== featuredImageUrl;
  const isDirty = canEditFile && (nameIsDirty || bodyIsDirty || imageIsDirty);

  const titleIsDirty = canEditFile && nameIsDirty;

  const updateFileCommentCount = (delta: number) => {
    setFileCache(fileId ?? 0, (previous) => {
      if (!previous) return previous;
      const nextCount = Math.max(0, (previous.comment_count ?? 0) + delta);
      return { ...previous, comment_count: nextCount };
    });
  };

  // Only the template flag, from the tool chest's status: kept apart from the
  // save above, which settles the editor's draft when it lands.
  const setTemplate = useUpdateFile(fileId ?? 0);
  // A version put back, which the featured image is filled in from afresh;
  // it can name another of the file's uploads as its current one.
  const restoreFile = useUpdateFile(fileId ?? 0, {
    onSuccess: () => invalidate(q.fileVersions(fileId ?? 0)),
  });
  const copyFile = useCopyFile();
  const navigate = useNavigate();
  const history = useVersionHistoryMenu({
    kind: ContentKind.file,
    item: file ?? { id: fileId ?? 0 },
    canEdit: canEditFile,
    initiativeId: file?.initiative_id ?? null,
    save: (patch) => {
      seededFileRef.current = null;
      return restoreFile.mutateAsync(patch);
    },
    body:
      file && bodyKind?.history
        ? {
            kind: bodyKind.history,
            current: file.content,
            // Drawn as the file is drawn where it is only read.
            draw: (content, marks) => (
              <ReadOnlyFileBody
                file={{ ...file, content: content as FileRead["content"] }}
                marks={marks}
              />
            ),
            // Over the body it holds now; an open room takes it as an edit.
            save: async (content) => {
              // Whole, the suggestions it held with it.
              await restoreFile.mutateAsync({
                content,
                content_version: file.content_version,
                replaces_suggestions: true,
              });
              clearWhiteboardSceneCache(file.id);
              setEdited(null);
              setRestored((count) => count + 1);
            },
            copy: async (content) => {
              const copy = await copyFile.mutateAsync({ fileId: file.id, content });
              void navigate({ to: gp(toolDetailRoute(Tool.file, copy.initiative_id, copy.id)) });
            },
          }
        : undefined,
    uploads: file && isStoredFileType(file.file_type) ? { canDelete: file.can.delete } : undefined,
  });
  const theme = useThemeMenu(Tool.file, file);
  const lightOrDark = useLightOrDark(communityId, fileId ?? 0);
  // What follows the server having the edit, by a save or through the room.
  const bodyReachedServer = useCallback(() => {
    // Clear the write-ahead cache — the server's copy is now up-to-date.
    clearWhiteboardSceneCache(fileId ?? 0);
    // Fire-and-forget: notify users who were newly mentioned
    const newMentionIds = findNewMentions(
      saved as SerializedEditorState | undefined,
      editedBody as SerializedEditorState | undefined
    );
    if (newMentionIds.length > 0) {
      notifyMentions(communityId, fileId ?? 0, {
        mentioned_user_ids: newMentionIds,
      }).catch((err) => console.error("Failed to notify mentions:", err));
    }
  }, [communityId, fileId, saved, editedBody]);
  // The last edit read back from a live room, so each is read back once.
  const readBackRef = useRef<unknown>(undefined);
  const saveFile = useUpdateFile(fileId ?? 0, {
    onSuccess: (_updated, sent) => {
      // Only if the field still holds the name this save carried: an autosave
      // that started before the last keystroke must not mark it saved. A save
      // that carried no name at all (one made while the field was being typed
      // in) settles nothing.
      if (typeof sent.name === "string") {
        titleField.settle({ title: sent.name });
      }
      if (!isAutosaveRef.current) {
        toast.success(t("detail.saved"));
      }
      bodyReachedServer();
    },
    onSettled: () => {
      isAutosaveRef.current = false;
      for (const settled of saveWaitersRef.current.splice(0)) settled();
    },
  });

  // Updates the ref with the state, so the room's handover never reads an
  // older edit than the one on screen.
  const handleBodyChange = useCallback(
    (content: unknown) => {
      setEdited({ fileId: fileId ?? 0, content });
    },
    [fileId]
  );

  // Autosave with debounce
  useEffect(() => {
    if (!autosaveEnabled || !canEditFile || saveFile.isPending) {
      return;
    }
    // Skip all REST saves while offline — edits remain in local state and will
    // be flushed when the network returns (see reconnect effect below).
    if (!isOnline) {
      return;
    }
    // A rename in progress belongs to the person typing it: taking it retires
    // the Save button beside the field mid-reach. The name waits for the field
    // to be let go — leaving the page still flushes it (see the unmount/unload
    // flush below) — while the body carries on saving on its own schedule.
    const savesName = nameIsDirty && !titleHasFocus;
    // Nothing this pass would write.
    if (!savesName && !bodyIsDirty && !imageIsDirty) {
      return;
    }
    // When collaborating, the room is the writer of this file's content
    // column: it renders the content from its Yjs state, and saves the two
    // together. The PATCH carries the rest, at the body's own pace.
    if (collaboration.isCollaborating) {
      const hasRest = savesName || imageIsDirty;
      if (!hasRest && readBackRef.current === editedBody) return;
      const timer = setTimeout(() => {
        if (!hasRest) {
          // Only the body changed, and the room has it: read the file as the
          // room holds it, so the page's saved copy catches up.
          readBackRef.current = editedBody;
          readFile(communityId, fileId ?? 0)
            .then((current) => {
              setFileCache(current.id, current);
              bodyReachedServer();
            })
            .catch(() => {
              readBackRef.current = undefined;
            });
          return;
        }
        isAutosaveRef.current = true;
        saveFile.mutate({
          ...(savesName ? { name: title?.trim() } : null),
          featured_image_url: featuredImageUrl,
        });
      }, bodyKind?.roomSyncMs ?? 10_000);
      return () => clearTimeout(timer);
    } else {
      const timer = setTimeout(() => {
        isAutosaveRef.current = true;
        saveFile.mutate({
          ...(savesName ? { name: title?.trim() } : null),
          content: contentForSave,
          featured_image_url: featuredImageUrl,
        });
      }, 2000);
      return () => clearTimeout(timer);
    }
  }, [
    autosaveEnabled,
    nameIsDirty,
    bodyIsDirty,
    imageIsDirty,
    canEditFile,
    saveFile,
    communityId,
    fileId,
    title,
    editedBody,
    bodyReachedServer,
    setFileCache,
    contentForSave,
    featuredImageUrl,
    collaboration.isCollaborating,
    isOnline,
    bodyKind,
    titleHasFocus,
  ]);

  // When connectivity returns after being offline, flush any pending dirty
  // changes immediately. This handles the case where the user stopped typing
  // while offline (so the 2s debounce already cleared) and is necessary
  // because the autosave effect only fires on new edits.
  const prevOnlineRef = useRef(isOnline);
  useEffect(() => {
    const wasOffline = !prevOnlineRef.current;
    prevOnlineRef.current = isOnline;
    if (!wasOffline || !isOnline) return;
    if (!canEditFile || saveFile.isPending) return;
    if (joinsRoom) {
      // The work done while offline is in this tab's Yjs doc, and the sync
      // handshake is what carries it over — merged with whatever the rest of
      // the room did meanwhile, rather than written over it. The REST path
      // carries a rendering rather than the work itself, and the server keeps
      // the content column with the room for that reason.
      collaboration.resume();
      return;
    }
    if (!isDirty) return;
    // Do NOT set isAutosaveRef here — we want the success toast to fire so
    // users who edited while offline get explicit confirmation their work
    // was persisted after reconnecting.
    saveFile.mutate({
      name: title?.trim(),
      content: contentForSave,
      featured_image_url: featuredImageUrl,
    });
  }, [
    isOnline,
    canEditFile,
    isDirty,
    saveFile,
    fileId,
    joinsRoom,
    collaboration,
    title,
    contentForSave,
    featuredImageUrl,
  ]);

  // ── Unmount / unload flush ──────────────────────────────────────────
  // Mirrors the current save payload into a ref so the unmount flush has
  // the most recent data even if the autosave debounce was cancelled
  // mid-flight (e.g. user draws a shape and refreshes within 2 seconds).
  // Without this, the autosave timer is cleared on unmount and the edit
  // is lost. Especially important for whiteboards where a single drawing
  // action comfortably fits inside the debounce window.
  const pendingSavePayloadRef = useRef<{
    fileId: number;
    data: {
      name?: string;
      content: Record<string, unknown>;
      featured_image_url: string | null;
    };
  } | null>(null);
  useEffect(() => {
    if (!canEditFile || !isDirty) {
      pendingSavePayloadRef.current = null;
      return;
    }
    pendingSavePayloadRef.current = {
      fileId: fileId ?? 0,
      data: {
        name: title?.trim(),
        content: contentForSave,
        featured_image_url: featuredImageUrl,
      },
    };
  }, [canEditFile, isDirty, fileId, title, contentForSave, featuredImageUrl]);

  // Hold token and activeCommunityId in refs so the flush closure always sees
  // the latest values without the effect needing to re-run on JWT rotation.
  // Without this, a token refresh would trigger the cleanup → flush() →
  // null the pending ref, and the ref-populating effect wouldn't re-run
  // (its deps didn't change), silently dropping the next pending save.
  const tokenRef = useRef(token);
  const activeCommunityIdRef = useRef(activeCommunityId);
  useEffect(() => {
    tokenRef.current = token;
  }, [token]);
  useEffect(() => {
    activeCommunityIdRef.current = activeCommunityId;
  }, [activeCommunityId]);

  useEffect(() => {
    const flush = () => {
      const pending = pendingSavePayloadRef.current;
      if (!pending || !tokenRef.current || !activeCommunityIdRef.current) return;
      const isAbsolute = API_BASE_URL.startsWith("http://") || API_BASE_URL.startsWith("https://");
      const baseUrl = isAbsolute ? API_BASE_URL : `${window.location.origin}${API_BASE_URL}`;
      // The community rides in the path (`/c/{communityId}/`) — community context is per-tab
      // from the URL; the page required entering this file's community.
      const url = `${baseUrl}/c/${activeCommunityIdRef.current}/${toolRouteSegment(Tool.file)}/${pending.fileId}`;
      fetch(url, {
        method: "PATCH",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${tokenRef.current}`,
        },
        body: JSON.stringify(pending.data),
        keepalive: true,
      }).catch(() => {});
      pendingSavePayloadRef.current = null;
    };

    const handleBeforeUnload = () => flush();
    window.addEventListener("beforeunload", handleBeforeUnload);
    return () => {
      flush();
      window.removeEventListener("beforeunload", handleBeforeUnload);
    };
  }, []);

  // Persistent offline toast with mode-aware copy
  useEffect(() => {
    const TOAST_ID = "editor-offline";
    if (isOnline) {
      toast.dismiss(TOAST_ID);
      return;
    }
    // Whether the body works through a room, not whether its socket is up:
    // going offline closes the socket a moment later, and edits made in a room
    // meanwhile are kept in its document and handed over on reconnect.
    const message = joinsRoom
      ? t("detail.offline.collaborative")
      : t("detail.offline.nonCollaborative");
    toast.warning(message, { id: TOAST_ID, duration: Infinity });
    return () => {
      toast.dismiss(TOAST_ID);
    };
  }, [isOnline, joinsRoom, t]);

  // Every save the user asks for by hand — the Save button, Ctrl+S, a featured
  // image change — goes through here. While the editing room is live it is
  // the writer of the content column and refuses a body sent any other way,
  // so the body goes to the room and the PATCH carries only the rest, the
  // same split the autosave makes. Whether to save while one is already in
  // flight is the caller's call: the buttons hold off, an image change does
  // not, because it is the only save that change would get.
  const saveNow = useCallback(
    (overrides?: { featured_image_url?: string | null }) => {
      if (!canEditFile) return;
      const payload = {
        name: title?.trim(),
        featured_image_url: featuredImageUrl,
        ...overrides,
      };
      if (collaboration.isCollaborating) {
        saveFile.mutate(payload);
        return;
      }
      saveFile.mutate({ ...payload, content: contentForSave });
    },
    [canEditFile, saveFile, title, featuredImageUrl, contentForSave, collaboration.isCollaborating]
  );

  // Stores what the page shows, for a print or an export made from the server's copy. A room
  // stores its own body, and the rest goes by PATCH, as every save splits it.
  const saveForExport = async () => {
    if (!canEditFile) return;
    if (saveFile.isPending) {
      await new Promise<void>((resolve) => {
        saveWaitersRef.current.push(resolve);
      });
    }
    const inRoom = joinsRoom && collaboration.hasSynced;
    if (inRoom ? nameIsDirty : isDirty) {
      isAutosaveRef.current = true;
      await saveFile.mutateAsync({
        name: title?.trim(),
        ...(inRoom ? null : { content: contentForSave }),
        featured_image_url: featuredImageUrl,
      });
    }
    if (inRoom) await collaboration.save();
  };
  // A report draws the widgets on screen, which in a live room are ahead of
  // the cached file.
  const exportAs = useExportAsMenu(Tool.file, file && { ...file, content: contentForSave }, {
    save: saveForExport,
  });
  const print = usePrintFile(
    file && { ...file, content: contentForSave },
    saveForExport,
    Boolean(history.view)
  );

  const setFeaturedImage = useCallback(
    (url: string | null) => {
      setFeaturedImageUrl(url);
      isAutosaveRef.current = true;
      saveNow({ featured_image_url: url });
    },
    [saveNow]
  );
  // What the editor's pictures can be made: only a writer's.
  const featuredImage = useMemo(
    () => (canEditFile ? { url: featuredImageUrl, set: setFeaturedImage } : null),
    [canEditFile, featuredImageUrl, setFeaturedImage]
  );

  // Ctrl+S / Cmd+S manual save shortcut
  useEffect(() => {
    if (!canEditFile) return;
    const handler = (e: KeyboardEvent) => {
      if (e.key === "s" && (e.metaKey || e.ctrlKey)) {
        e.preventDefault();
        if (!saveFile.isPending) saveNow();
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [canEditFile, saveFile.isPending, saveNow]);

  const handleFeaturedImageChange = async (file: File) => {
    if (!canEditFile) {
      return;
    }
    if (!file.type.startsWith("image/")) {
      toast.error(t("detail.imageFileRequired"));
      return;
    }
    setIsUploadingFeaturedImage(true);
    try {
      const response = await uploadAttachment(communityId, file);
      setFeaturedImage(response.url);
      toast.success(t("detail.imageUploaded"));
    } catch (error) {
      console.error(error);
      toast.error(t("detail.imageUploadError"));
    } finally {
      setIsUploadingFeaturedImage(false);
    }
  };

  if (fileQuery.isLoading || !itemMode.ready) {
    return <FileDetailSkeleton />;
  }

  if (fileId === null || fileQuery.isError || !file) {
    return (
      <ToolAccessStatus
        error={fileQuery.error}
        keys="files:detail."
        backTo={gp(toolListRoute(Tool.file, initiativeId))}
        backLabel={t("detail.backToFiles")}
        entity={fileId === null ? undefined : { kind: "file", id: fileId }}
      />
    );
  }

  const { Body, Actions, framed, themed, editable, prose, menus } = fileBody(file.file_type);
  // A picture or a video is shown as itself, so it takes no featured image.
  const showsItself = file.kind === FileKind.image || file.kind === FileKind.video;
  const showSummaryTab = prose && isAIEnabled;
  const collaborationStatus =
    joinsRoom || !isOnline ? (
      <CollaborationStatusBadge
        connectionStatus={collaboration.connectionStatus}
        collaborators={collaboration.collaborators}
        isCollaborating={collaboration.isCollaborating}
        isSynced={collaboration.isSynced}
        isOnline={isOnline}
      />
    ) : null;
  const fullscreenLabel = t(isFullscreen ? "detail.exitFullscreen" : "detail.enterFullscreen");
  const FullscreenIcon = isFullscreen ? Minimize2 : Maximize2;
  const fullscreenButton = (
    <Button
      type="button"
      variant="ghost"
      size={menus ? "icon-sm" : "sm"}
      onClick={() => setIsFullscreen((value) => !value)}
      aria-label={fullscreenLabel}
      title={fullscreenLabel}
    >
      <FullscreenIcon className="h-4 w-4" />
      {menus ? null : fullscreenLabel}
    </Button>
  );
  // A body with a ribbon takes the frame's controls into it, where a word
  // processor keeps each: export and history under File, the contents, light
  // or dark and full screen under View, and the summary with the writing help.
  // Full screen is at its end too, where it is one press both ways.
  const pageMenus = menus
    ? {
        file: [print.item, exportAs, history.item],
        show: prose ? (
          <DropdownMenuCheckboxItem checked={outline.isOpen} onCheckedChange={outline.setIsOpen}>
            <ListTree className="size-4" />
            {t("outline.show")}
          </DropdownMenuCheckboxItem>
        ) : null,
        view: (
          <>
            {prose ? lightOrDark.item : null}
            <DropdownMenuCheckboxItem checked={isFullscreen} onCheckedChange={setIsFullscreen}>
              <Maximize2 className="size-4" />
              {t("detail.enterFullscreen")}
            </DropdownMenuCheckboxItem>
          </>
        ),
        design: themed ? theme.design : [],
        ai: showSummaryTab ? (
          <RibbonButton
            icon={<RibbonIcon name="summary" />}
            label={t("editor:summary.title")}
            title={t("editor:summary.generateDescription")}
            pressed={sidePanel.isOpen}
            onClick={() => sidePanel.setIsOpen(!sidePanel.isOpen)}
          />
        ) : null,
        end: (
          <>
            {collaborationStatus}
            {fullscreenButton}
          </>
        ),
        paper: prose ? lightOrDark.paper : undefined,
      }
    : undefined;
  const body = (
    <Suspense
      fallback={
        <div className={cn("flex h-96 items-center justify-center", framed && "rounded-xl border")}>
          <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
        </div>
      }
    >
      {/* Keyed by file and by its body being put back from its history alone:
          entering collaborative mode does not remount — the
          CollaborationPlugin syncs the existing content to Yjs. */}
      <Body
        key={`${file.id}:${restored}`}
        file={file}
        version={history.upload}
        saved={saved}
        // A document stays editable in Viewing: its editor keeps the mode.
        canEdit={isDocument ? canEditFile : editing}
        mode={itemMode.mode}
        onModeChange={itemMode.set}
        collaboration={collaboration}
        live={collaborationEnabled && collaboration.isReady}
        // The file as the server has it now: fetched since the page mounted,
        // or by the route on the way here and still fresh, which is never
        // fetched again on mount. Data restored from the offline cache is
        // stale, and data carried over from another file is a placeholder;
        // both wait for the refetch.
        settled={
          fileQuery.isFetchedAfterMount ||
          (fileQuery.isSuccess && !fileQuery.isStale && !fileQuery.isPlaceholderData)
        }
        title={title}
        className={cn(isFullscreen && "h-full max-h-none min-h-0 flex-1")}
        onChange={handleBodyChange}
        menus={pageMenus}
      />
    </Suspense>
  );
  // A version chosen in its history, drawn in place of the body while it is.
  // The body stays, hidden, so nothing typed in it and not yet saved is lost.
  // Above it, what others changed since the reader last opened it.
  const shownBody = (
    <>
      {history.notice}
      {history.view ? (
        <Suspense
          fallback={
            <div
              className={cn("flex h-96 items-center justify-center", framed && "rounded-xl border")}
            >
              <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
            </div>
          }
        >
          {history.view}
        </Suspense>
      ) : null}
      <div hidden={Boolean(history.view)} className="contents">
        {body}
      </div>
    </>
  );

  return (
    <div className="space-y-6">
      <ToolPageHeader
        tool={Tool.file}
        initiativeId={file.initiative_id}
        folderId={file.folder_id}
        starId={file.id}
        settingsTo={canEditFile ? toolSettingsRoute(Tool.file, initiativeId, file.id) : undefined}
        modeSwitch={
          canEditFile && !isDocument ? (
            <ModeSwitch mode={itemMode.mode} onChange={itemMode.set} />
          ) : undefined
        }
        titleExtras={
          <ToolItemPageMenu
            tool={Tool.file}
            item={{ ...file, content: contentForSave }}
            own={print.item}
            history={history.item}
            save={saveForExport}
          />
        }
        properties={<ToolProperties tool={ContentKind.file} entity={file} readOnly={!editing} />}
        chest={
          <ToolChest
            tool={Tool.file}
            entity={file}
            readOnly={!editing}
            template={{
              isTemplate: file.is_template,
              onChange: (isTemplate) => setTemplate.mutateAsync({ is_template: isTemplate }),
            }}
          >
            <ToolChestSegment label={t("detail.updatedLabel")}>
              <span>{relativeUpdatedAt}</span>
            </ToolChestSegment>
            <ToolChestSegment label={t("collections.heading")}>
              <FileCollections file={file} />
            </ToolChestSegment>
          </ToolChest>
        }
        title={
          // The name stays an open field: the collaboration room keeps it in
          // step with everyone editing the file.
          <span className="flex items-center gap-2">
            <Input
              value={title}
              onChange={(event) => setTitle(event.target.value)}
              onFocus={() => setTitleHasFocus(true)}
              onBlur={() => setTitleHasFocus(false)}
              placeholder={t("detail.titlePlaceholder")}
              aria-label={t("detail.titlePlaceholder")}
              className="field-sizing-content h-auto w-auto min-w-0 max-w-full font-semibold text-3xl tracking-tight md:text-3xl"
              disabled={!editing}
            />
            {titleIsDirty ? (
              <Button
                type="button"
                size="sm"
                onClick={() => {
                  if (!saveFile.isPending) saveNow();
                }}
                pending={saveFile.isPending}
                className="shrink-0"
              >
                <Save className="h-4 w-4" />
                {t("common:save")}
              </Button>
            ) : null}
          </span>
        }
      />

      <FeaturedImageProvider value={featuredImage}>
        <div className="space-y-6">
          {showsItself ? null : (
            <FileFeaturedImage
              url={featuredImageUrl}
              canEdit={editing}
              uploading={isUploadingFeaturedImage}
              onUpload={handleFeaturedImageChange}
              initiativeId={file.initiative_id}
              onChoose={setFeaturedImage}
              onRemove={() => setFeaturedImage(null)}
            />
          )}

          {framed ? (
            // Scoped to the body editor alone: a comment composer further down
            // the page is an editor too, and its headings are not this
            // file's contents.
            <DocumentOutlineScope>
              <div
                className={cn(
                  "flex flex-col gap-4",
                  isFullscreen &&
                    "fixed inset-x-0 top-app bottom-0 z-50 m-0! overflow-hidden bg-background p-4"
                )}
              >
                {/* Collaboration status - shown between featured image and editor.
                  Also shown when offline even in non-collaborative mode, so the
                  user sees an explicit offline indicator at the top of the editor.
                  A body with a ribbon shows it at the ribbon's end instead. */}
                {menus ? null : (
                  <div className="flex flex-wrap items-center gap-2">
                    {collaborationStatus}
                    {Actions ? <Actions file={file} /> : null}
                    <div className={cn("flex items-center gap-2", !Actions && "ml-auto")}>
                      {print.button}
                      {fullscreenButton}
                    </div>
                  </div>
                )}
                <div className={cn("flex min-w-0 gap-4", isFullscreen && "min-h-0 flex-1")}>
                  {prose && (
                    <DocumentOutlinePanel
                      isOpen={outline.isOpen}
                      onOpenChange={outline.setIsOpen}
                      className={cn(
                        "hidden w-64 shrink-0 md:flex",
                        isFullscreen ? "min-h-0" : "max-h-[80vh]"
                      )}
                    />
                  )}
                  {themed ? (
                    <FileThemeProvider
                      theme={theme.shown}
                      brandName={t("theme.brand")}
                      className={cn("flex min-w-0 flex-1 flex-col", isFullscreen && "min-h-0")}
                    >
                      {shownBody}
                    </FileThemeProvider>
                  ) : (
                    <div className={cn("flex min-w-0 flex-1 flex-col", isFullscreen && "min-h-0")}>
                      {shownBody}
                    </div>
                  )}
                </div>
                {editable ? (
                  <div className="flex flex-wrap items-center gap-3">
                    {canEditFile ? (
                      <>
                        {/* When collaboration is active, changes sync in real-time */}
                        {collaboration.isCollaborating ? (
                          <span className="text-muted-foreground text-sm">
                            {t("detail.collaborationDescription")}
                          </span>
                        ) : (
                          <>
                            <Button
                              type="button"
                              onClick={() => saveNow()}
                              disabled={!isDirty}
                              pending={saveFile.isPending}
                            >
                              {saveFile.isPending ? t("detail.saving") : t("detail.saveChanges")}
                            </Button>
                            <div className="flex items-center gap-2">
                              <Checkbox
                                id="autosave"
                                checked={autosaveEnabled}
                                onCheckedChange={(checked) => setAutosaveEnabled(checked === true)}
                              />
                              <Label htmlFor="autosave" className="cursor-pointer text-sm">
                                {t("detail.autosave")}
                              </Label>
                            </div>
                            {!isDirty ? (
                              <span className="self-center text-muted-foreground text-sm">
                                {t("detail.allChangesSaved")}
                              </span>
                            ) : null}
                          </>
                        )}
                        {/* Always show collaboration toggle */}
                        <div className="flex items-center gap-2">
                          <Checkbox
                            id="collaboration"
                            checked={collaborationEnabled}
                            onCheckedChange={(checked) => setCollaborationEnabled(checked === true)}
                          />
                          <Label htmlFor="collaboration" className="cursor-pointer text-sm">
                            {t("detail.liveCollaboration")}
                          </Label>
                        </div>
                      </>
                    ) : (
                      <p className="text-muted-foreground text-sm">{t("detail.readOnly")}</p>
                    )}
                  </div>
                ) : null}
              </div>
            </DocumentOutlineScope>
          ) : (
            shownBody
          )}

          {/* Everything this file is connected to, in place of a read-only
            list of projects and a read-only list of backlinks. The projects half
            was editable only from the project's side, which meant the same fact
            had two renderings and one of them could not be changed. */}
          <ToolRelationsPanel
            tool={Tool.file}
            entity={file}
            canEdit={editing}
            entityTitle={file.name}
          />

          {/* The thread, at the width of the file it is about — the same
            place every other tool puts it. */}
          <ToolCommentsPanel
            tool={Tool.file}
            entity={file}
            onCountChange={updateFileCommentCount}
          />
        </div>
      </FeaturedImageProvider>

      {history.sheet}
      {theme.dialog}
      {/* Side panel for the AI summary */}
      {showSummaryTab && (
        <SummarySheet
          open={sidePanel.isOpen}
          onOpenChange={sidePanel.setIsOpen}
          request={(options, signal) => generateSummary(communityId, fileId, options, signal)}
          summary={aiSummary}
          onSummaryChange={setAiSummary}
        />
      )}
    </div>
  );
};
