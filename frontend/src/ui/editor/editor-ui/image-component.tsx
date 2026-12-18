import { AutoFocusPlugin } from "@lexical/react/LexicalAutoFocusPlugin";
import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { LexicalErrorBoundary } from "@lexical/react/LexicalErrorBoundary";
import { HistoryPlugin } from "@lexical/react/LexicalHistoryPlugin";
import { LexicalNestedComposer } from "@lexical/react/LexicalNestedComposer";
import { RichTextPlugin } from "@lexical/react/LexicalRichTextPlugin";
import { useExtensionDependency } from "@lexical/react/useExtensionComponent";
import { useExtensionSignalValue } from "@lexical/react/useExtensionSignalValue";
import { useLexicalEditable } from "@lexical/react/useLexicalEditable";
import { useLexicalNodeSelection } from "@lexical/react/useLexicalNodeSelection";
import { mergeRegister } from "@lexical/utils";
import type { BaseSelection, LexicalCommand, LexicalEditor, NodeKey } from "lexical";
import {
  $getNodeByKey,
  $getSelection,
  $isNodeSelection,
  $isRangeSelection,
  $setSelection,
  CLICK_COMMAND,
  COMMAND_PRIORITY_LOW,
  createCommand,
  DRAGSTART_COMMAND,
  KEY_BACKSPACE_COMMAND,
  KEY_DELETE_COMMAND,
  KEY_ENTER_COMMAND,
  KEY_ESCAPE_COMMAND,
  ParagraphNode,
  RootNode,
  SELECTION_CHANGE_COMMAND,
  TextNode,
} from "lexical";
import { Maximize2, PanelRightOpen, SlidersHorizontal, Star } from "lucide-react";
import {
  type CSSProperties,
  type JSX,
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import { useFeaturedImage } from "@/ui/editor/context/featured-image-context";
import { useNestedEditorState } from "@/ui/editor/editor-hooks/use-nested-editor-state";
import { ContentEditable } from "@/ui/editor/editor-ui/content-editable";
import {
  type FormatChange,
  FormatPanel,
  OutlinePopover,
  useEditAltText,
  WrapPopover,
} from "@/ui/editor/editor-ui/format-controls";
import { pressedOn, Resizer } from "@/ui/editor/editor-ui/resizer";
import { ImagesExtension } from "@/ui/editor/extensions/images-extension";
import {
  $canWrap,
  $setFormat,
  $setWrap,
  dashArray,
  type Format,
  shadowCss,
  turnCss,
  type WrapMode,
} from "@/ui/editor/nodes/format-state";
import { $isImageNode } from "@/ui/editor/nodes/image-node";
import { SuggestionsExtension } from "@/ui/editor/suggestions/suggestions-extension";
import { host } from "@/ui/host";
import { colorCss } from "@/ui/lib/colors";
import { cn } from "@/ui/lib/utils";
import { useImageLightbox } from "@/ui/lightbox";
import { useRowCapacity } from "@/ui/overflow-toolbar";
import type { PhotoEditorSave, PhotoEdits } from "@/ui/photo-editor";

const PhotoEditor = lazy(() =>
  import("@/ui/photo-editor").then((m) => ({ default: m.PhotoEditor }))
);

const imageCache = new Set();

export const RIGHT_CLICK_IMAGE_COMMAND: LexicalCommand<MouseEvent> = createCommand(
  "RIGHT_CLICK_IMAGE_COMMAND"
);

function useSuspenseImage(src: string) {
  if (!imageCache.has(src)) {
    throw new Promise((resolve) => {
      const img = new Image();
      img.src = src;
      img.onload = () => {
        imageCache.add(src);
        resolve(null);
      };
      // Settled either way, so a refused picture mounts and reports its error.
      img.onerror = () => {
        imageCache.add(src);
        resolve(null);
      };
    });
  }
}

function LazyImage({
  altText,
  className,
  imageRef,
  src,
  width,
  height,
  look,
  onError,
}: {
  altText: string;
  className: string | null;
  imageRef: { current: null | HTMLImageElement };
  src: string;
  width: "inherit" | number;
  height: "inherit" | number;
  look?: CSSProperties;
  onError: () => void;
}): JSX.Element {
  useSuspenseImage(src);
  return (
    <img
      className={className || undefined}
      src={src}
      alt={altText}
      ref={imageRef}
      style={{
        width,
        height: height === "inherit" ? "auto" : height,
        ...look,
      }}
      onError={onError}
      draggable="false"
      // Inline document images can resolve to an authenticated ``/uploads/`` URL
      // (which carries a token query param on native); keep that out of Referer.
      referrerPolicy="no-referrer"
    />
  );
}

function BrokenImage(): JSX.Element {
  const { t } = useTranslation("editor");
  return (
    <img
      src={""}
      style={{
        height: 200,
        opacity: 0.2,
        width: 200,
      }}
      draggable="false"
      alt={t("brokenImage")}
    />
  );
}

export default function ImageComponent({
  src,
  original,
  edits,
  fileId,
  altText,
  nodeKey,
  width,
  height,
  format: stored,
  resizable,
  showCaption,
  caption,
  captionState,
  captionsEnabled,
}: {
  altText: string;
  format: Format;
  original: string;
  edits: PhotoEdits | null;
  fileId: number | null;
  caption: LexicalEditor;
  captionState: string;
  nodeKey: NodeKey;
  resizable: boolean;
  showCaption: boolean;
  src: string;
  width: "inherit" | number;
  height: "inherit" | number;
  captionsEnabled: boolean;
}): JSX.Element {
  const images = useExtensionDependency(ImagesExtension).config;
  const resolvedSrc = images.resolveSrc(src, "display");
  const imageRef = useRef<null | HTMLImageElement>(null);
  const buttonRef = useRef<HTMLButtonElement | null>(null);
  const [isSelected, setSelected, clearSelection] = useLexicalNodeSelection(nodeKey);
  const [isResizing, setIsResizing] = useState<boolean>(false);
  // const { isCollabActive } = useCollaborationContext();
  const [editor] = useLexicalComposerContext();
  const [selection, setSelection] = useState<BaseSelection | null>(null);
  const activeEditorRef = useRef<LexicalEditor | null>(null);
  const [isLoadError, setIsLoadError] = useState<boolean>(false);
  const isEditable = useLexicalEditable();
  // A suggestion carries words, not pictures: a picture changes only while
  // editing.
  const mode = useExtensionSignalValue(SuggestionsExtension, "mode");
  const editingMode = isEditable && mode === "editing";
  const { t } = useTranslation(["editor", "ui"]);
  // A picture opens full size, paging with the others in the document. Being
  // read, a click opens it; being written, a click selects it to resize, so it
  // opens from a button on the selected picture or a double click instead.
  const lightbox = useImageLightbox();
  const [lightboxTarget, setLightboxTarget] = useState<HTMLDivElement | null>(null);
  const opensFullSize = lightbox !== null && !isLoadError;
  useEffect(
    () =>
      lightbox && lightboxTarget && !isLoadError
        ? lightbox.register(lightboxTarget, { src: images.resolveSrc(src), alt: altText })
        : undefined,
    [lightbox, lightboxTarget, isLoadError, images, src, altText]
  );
  const openFullSize = () => {
    if (lightboxTarget) lightbox?.open(lightboxTarget);
  };
  const openLabel = altText ? t("ui:lightbox.openNamed", { name: altText }) : t("ui:lightbox.open");
  const featured = useFeaturedImage();
  const upload = images.useUpload();
  const [editing, setEditing] = useState(false);
  const [formatting, setFormatting] = useState<boolean | "altText">(false);
  useEditAltText(nodeKey, () => setFormatting("altText"));
  // What a turn or a slider shows before it is let go and kept.
  const [preview, setPreview] = useState<Partial<Format> | null>(null);
  const format = preview ? { ...stored, ...preview } : stored;
  // A picture keeps its proportions until it is unlocked; only then is the
  // height it was given drawn.
  const locked = format.lockAspect !== false;
  const drawnHeight = locked ? "inherit" : height;
  // The caption is the node's `captionState`, and the caption editor shows it.
  useNestedEditorState(caption, captionState, editingMode, (next) => {
    const node = $getNodeByKey(nodeKey);
    if ($isImageNode(node) && node.getCaptionState() !== next) node.setCaptionState(next);
  });

  const $onDelete = useCallback(
    (payload: KeyboardEvent) => {
      const deleteSelection = $getSelection();
      if (isSelected && $isNodeSelection(deleteSelection)) {
        const event: KeyboardEvent = payload;
        event.preventDefault();
        editor.update(() => {
          deleteSelection.getNodes().forEach((node) => {
            if ($isImageNode(node)) {
              node.remove();
            }
          });
        });
      }
      return false;
    },
    [editor, isSelected]
  );

  const $onEnter = useCallback(
    (event: KeyboardEvent | null) => {
      const latestSelection = $getSelection();
      const buttonElem = buttonRef.current;
      if (
        isSelected &&
        $isNodeSelection(latestSelection) &&
        latestSelection.getNodes().length === 1
      ) {
        if (showCaption) {
          // Move focus into nested editor
          $setSelection(null);
          event?.preventDefault();
          caption.focus();
          return true;
        } else if (buttonElem !== null && buttonElem !== document.activeElement) {
          event?.preventDefault();
          buttonElem.focus();
          return true;
        }
      }
      return false;
    },
    [caption, isSelected, showCaption]
  );

  const $onEscape = useCallback(
    (event: KeyboardEvent) => {
      if (activeEditorRef.current === caption || buttonRef.current === event.target) {
        $setSelection(null);
        editor.update(() => {
          setSelected(true);
          const parentRootElement = editor.getRootElement();
          if (parentRootElement !== null) {
            parentRootElement.focus();
          }
        });
        return true;
      }
      return false;
    },
    [caption, editor, setSelected]
  );

  const onClick = useCallback(
    (payload: MouseEvent) => {
      const event = payload;

      if (isResizing) {
        return true;
      }
      if (pressedOn(event, imageRef.current)) {
        if (event.shiftKey) {
          setSelected(!isSelected);
        } else {
          clearSelection();
          setSelected(true);
        }
        return true;
      }

      return false;
    },
    [isResizing, isSelected, setSelected, clearSelection]
  );

  const onRightClick = useCallback(
    (event: MouseEvent): void => {
      editor.getEditorState().read(() => {
        const latestSelection = $getSelection();
        const domElement = event.target as HTMLElement;
        if (
          domElement.tagName === "IMG" &&
          $isRangeSelection(latestSelection) &&
          latestSelection.getNodes().length === 1
        ) {
          editor.dispatchCommand(RIGHT_CLICK_IMAGE_COMMAND, event as MouseEvent);
        }
      });
    },
    [editor]
  );

  useEffect(() => {
    let isMounted = true;
    const rootElement = editor.getRootElement();
    const unregister = mergeRegister(
      editor.registerUpdateListener(({ editorState }) => {
        if (isMounted) {
          setSelection(editorState.read(() => $getSelection()));
        }
      }),
      editor.registerCommand(
        SELECTION_CHANGE_COMMAND,
        (_, activeEditor) => {
          activeEditorRef.current = activeEditor;
          return false;
        },
        COMMAND_PRIORITY_LOW
      ),
      editor.registerCommand<MouseEvent>(CLICK_COMMAND, onClick, COMMAND_PRIORITY_LOW),
      editor.registerCommand<MouseEvent>(RIGHT_CLICK_IMAGE_COMMAND, onClick, COMMAND_PRIORITY_LOW),
      editor.registerCommand(
        DRAGSTART_COMMAND,
        (event) => {
          if (event.target === imageRef.current) {
            // TODO This is just a temporary workaround for FF to behave like other browsers.
            // Ideally, this handles drag & drop too (and all browsers).
            event.preventDefault();
            return true;
          }
          return false;
        },
        COMMAND_PRIORITY_LOW
      ),
      editor.registerCommand(KEY_DELETE_COMMAND, $onDelete, COMMAND_PRIORITY_LOW),
      editor.registerCommand(KEY_BACKSPACE_COMMAND, $onDelete, COMMAND_PRIORITY_LOW),
      editor.registerCommand(KEY_ENTER_COMMAND, $onEnter, COMMAND_PRIORITY_LOW),
      editor.registerCommand(KEY_ESCAPE_COMMAND, $onEscape, COMMAND_PRIORITY_LOW)
    );

    rootElement?.addEventListener("contextmenu", onRightClick);

    return () => {
      isMounted = false;
      unregister();
      rootElement?.removeEventListener("contextmenu", onRightClick);
    };
  }, [editor, $onDelete, $onEnter, $onEscape, onClick, onRightClick]);

  const setShowCaption = () => {
    editor.update(() => {
      const node = $getNodeByKey(nodeKey);
      if ($isImageNode(node)) {
        node.setShowCaption(true);
      }
    });
  };

  const onResizeEnd = (nextWidth: number, nextHeight: number) => {
    // Delay hiding the resize bars for click case
    setTimeout(() => {
      setIsResizing(false);
    }, 200);

    editor.update(() => {
      const node = $getNodeByKey(nodeKey);
      if ($isImageNode(node)) {
        node.setWidthAndHeight(nextWidth, nextHeight);
      }
    });
  };

  const onResizeStart = () => {
    setIsResizing(true);
  };

  // Its size as the Format panel shows it: the width it was given, or the
  // one it is drawn at, and the height it was given unlocked or else the one
  // its proportions give that.
  const shown = imageRef.current;
  const shownWidth = typeof width === "number" ? width : (shown?.offsetWidth ?? 0);
  const shownHeight =
    typeof drawnHeight === "number"
      ? drawnHeight
      : shown?.naturalWidth
        ? Math.round((shownWidth * shown.naturalHeight) / shown.naturalWidth)
        : (shown?.offsetHeight ?? 0);
  const onFormat: FormatChange = (
    { width: across, height: down, altText: named, ...patch },
    commit = true
  ) => {
    if (!commit) {
      setPreview(patch);
      return;
    }
    setPreview(null);
    editor.update(() => {
      const node = $getNodeByKey(nodeKey);
      if (!$isImageNode(node)) return;
      // Unlocked, it keeps the size it shows, not a height kept from before
      // it was cropped.
      if (across !== undefined || down !== undefined || patch.lockAspect === false) {
        node.setWidthAndHeight(Math.round(across ?? shownWidth), Math.round(down ?? shownHeight));
      }
      if (named !== undefined) node.setAltText(named);
      $setFormat(node, patch);
    });
  };
  const canWrap = editor.getEditorState().read(() => {
    const node = $getNodeByKey(nodeKey);
    return node !== null && $canWrap(node);
  });
  const onWrap = (mode: WrapMode) =>
    editor.update(() => {
      const node = $getNodeByKey(nodeKey);
      if (node) $setWrap(editor, node, mode);
    });
  // Its panel is for it while it is the one selected.
  if (formatting && !(editingMode && isSelected)) setFormatting(false);
  // Flipped, see-through and shadowed as its format says, its border drawn
  // over its edge; turning is its box's, below.
  const picture = (className: string) => (
    <span
      className="relative block"
      style={{ transform: turnCss(0, format.flipHorizontal, format.flipVertical) }}
    >
      <LazyImage
        className={cn("block", className)}
        src={resolvedSrc}
        altText={altText}
        imageRef={imageRef}
        width={width}
        height={drawnHeight}
        look={{ opacity: format.fillOpacity, filter: shadowCss(format.shadow) }}
        onError={() => setIsLoadError(true)}
      />
      {format.outline ? (
        <svg
          aria-hidden
          className="pointer-events-none absolute inset-0 size-full overflow-visible"
        >
          <rect
            width="100%"
            height="100%"
            fill="none"
            stroke={colorCss(format.outline)}
            strokeWidth={format.outlineWidth}
            strokeDasharray={dashArray(format.dash, format.outlineWidth)}
          />
        </svg>
      ) : null}
    </span>
  );

  // An edit starts from the picture as it was put in, while the page keeps
  // it. What comes out is the page's own picture: whatever the picture came
  // from, an upload or a file in Files, stays as it is.
  const editedFrom = original || src;
  const saveEdits = async ({ edits: next, file, keepOriginal, ratio }: PhotoEditorSave) => {
    const shown = file && upload ? await upload(file) : editedFrom;
    editor.update(() => {
      const node = $getNodeByKey(nodeKey);
      if ($isImageNode(node)) {
        node.setPicture(shown, file && keepOriginal ? editedFrom : "", next, ratio);
      }
    });
    if (featured?.url === src && images.canBeFeatured(shown)) featured.set(shown);
  };

  const isFocused = (isSelected || isResizing) && isEditable;
  const offersFeatured = featured !== null && isFocused && !isResizing && images.canBeFeatured(src);
  const isFeatured = featured?.url === src;
  const featuredLabel = isFeatured
    ? t("featuredImage.isFeatured")
    : t("featuredImage.makeFeatured");
  // Its label shows while it fits beside the buttons on the right; where it
  // doesn't, the button is its star alone, still named by the label.
  const { rowRef: featuredRow, fits: featuredFits } = useRowCapacity(
    offersFeatured ? ["featured"] : []
  );
  const featuredButton = (labelled: boolean) => (
    <Button
      type="button"
      size={labelled ? "sm" : "icon"}
      variant={isFeatured ? "secondary" : "outline"}
      className={cn("pointer-events-auto", labelled ? "h-7 gap-1.5" : "size-7")}
      aria-label={labelled ? undefined : featuredLabel}
      title={featuredLabel}
      disabled={isFeatured}
      onClick={() => featured?.set(src)}
    >
      <Star className={cn("h-3.5 w-3.5", isFeatured && "fill-current")} aria-hidden />
      {labelled ? featuredLabel : null}
    </Button>
  );
  return (
    <Suspense fallback={null}>
      <>
        {/* Being written, a double click is a shortcut to full size; the
            button on the selected picture is the way in. */}
        <div
          ref={setLightboxTarget}
          className="relative"
          // Turned inside its box, which keeps its place in the line.
          style={{ transform: turnCss(format.rotation) }}
          data-selected={isFocused || undefined}
          onDoubleClick={opensFullSize && isEditable ? openFullSize : undefined}
        >
          {isLoadError ? (
            // One picked from Files that the reader is refused offers to ask
            // for the file, where they know it is there.
            fileId !== null && host.AskWhereUnavailable ? (
              <host.AskWhereUnavailable kind="file" entityId={fileId}>
                <BrokenImage />
              </host.AskWhereUnavailable>
            ) : (
              <BrokenImage />
            )
          ) : opensFullSize && !isEditable ? (
            <button
              type="button"
              aria-label={openLabel}
              onClick={openFullSize}
              className="block max-w-full cursor-zoom-in rounded-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              {picture("max-w-full")}
            </button>
          ) : (
            picture(
              `max-w-full cursor-default ${
                isFocused
                  ? `${$isNodeSelection(selection) ? "draggable cursor-grab active:cursor-grabbing" : ""} focused ring-2 ring-primary ring-offset-2`
                  : ""
              }`
            )
          )}
          {resizable && $isNodeSelection(selection) && isFocused && editingMode ? (
            <Resizer
              editor={editor}
              nodeKey={nodeKey}
              elementRef={imageRef}
              minSize={100}
              lockAspect={locked}
              rotation={format.rotation}
              onRotate={(rotation, done) => onFormat({ rotation }, done)}
              onResizeStart={onResizeStart}
              onResizeEnd={onResizeEnd}
            />
          ) : null}
        </div>

        {showCaption && (
          <div className="image-caption-container absolute right-0 bottom-1 left-0 m-0 block min-w-[100px] overflow-hidden border-t bg-background/90">
            <LexicalNestedComposer
              initialEditor={caption}
              initialNodes={[RootNode, TextNode, ParagraphNode]}
              skipEditableListener
            >
              <AutoFocusPlugin />
              <HistoryPlugin />
              <RichTextPlugin
                contentEditable={
                  <ContentEditable
                    className="ImageNode__contentEditable user-select-text word-break-break-word relative block min-h-5 w-[calc(100%-20px)] cursor-text resize-none whitespace-pre-wrap border-0 p-2.5 text-sm caret-primary outline-none"
                    placeholderClassName="ImageNode__placeholder text-sm text-muted-foreground overflow-hidden absolute top-2.5 left-2.5 pointer-events-none text-ellipsis user-select-none whitespace-nowrap inline-block"
                    placeholder={t("caption.placeholder")}
                  />
                }
                ErrorBoundary={LexicalErrorBoundary}
              />
            </LexicalNestedComposer>
          </div>
        )}
        {isFocused && !isResizing && !preview ? (
          // One row; the picture between its buttons still takes a click.
          <div className="pointer-events-none absolute inset-x-1 top-1 flex gap-1">
            {offersFeatured && !featuredFits ? featuredButton(false) : null}
            <div ref={featuredRow} className="flex min-w-0 flex-1">
              {offersFeatured && featuredFits ? featuredButton(true) : null}
            </div>
            <div className="pointer-events-auto flex shrink-0 gap-1">
              {editingMode && upload && !isLoadError ? (
                <Button
                  type="button"
                  size="icon"
                  variant="outline"
                  className="size-7"
                  aria-label={t("editPicture")}
                  title={t("editPicture")}
                  onClick={() => setEditing(true)}
                >
                  <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden />
                </Button>
              ) : null}
              {opensFullSize ? (
                <Button
                  type="button"
                  size="icon"
                  variant="outline"
                  className="size-7"
                  aria-label={openLabel}
                  title={openLabel}
                  onClick={openFullSize}
                >
                  <Maximize2 className="h-3.5 w-3.5" aria-hidden />
                </Button>
              ) : null}
              {editingMode ? (
                <>
                  <OutlinePopover
                    label={t("pictureBorder")}
                    format={format}
                    outlined
                    onChange={onFormat}
                  />
                  <WrapPopover
                    value={format.wrap?.mode ?? "inline"}
                    canWrap={canWrap}
                    outlined
                    onChange={onWrap}
                  />
                  <Button
                    type="button"
                    size="icon"
                    variant="outline"
                    className="size-7"
                    aria-label={t("format")}
                    title={t("format")}
                    onClick={() => setFormatting(true)}
                  >
                    <PanelRightOpen className="h-3.5 w-3.5" aria-hidden />
                  </Button>
                </>
              ) : null}
            </div>
          </div>
        ) : null}
        <FormatPanel
          open={formatting}
          onOpenChange={setFormatting}
          format={{ ...format, altText, lockAspect: locked }}
          width={shownWidth}
          height={shownHeight}
          transparencyLabel={t("formatPanel.transparency")}
          canWrap={canWrap}
          onWrap={onWrap}
          onChange={onFormat}
        />
        {editing ? (
          <PhotoEditor
            src={images.resolveSrc(editedFrom)}
            // The server names what it stores; this gives the type its extension.
            name="picture"
            edits={original ? edits : null}
            keepOriginal
            turns={false}
            onSave={saveEdits}
            onClose={() => setEditing(false)}
          />
        ) : null}
        {resizable &&
          $isNodeSelection(selection) &&
          isFocused &&
          editingMode &&
          !showCaption &&
          !isLoadError &&
          captionsEnabled && (
            <Button
              className="absolute bottom-1 left-1/2 -translate-x-1/2"
              ref={buttonRef}
              variant="outline"
              onClick={setShowCaption}
            >
              {t("caption.add")}
            </Button>
          )}
      </>
    </Suspense>
  );
}
