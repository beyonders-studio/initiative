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
import type { LexicalEditor, NodeKey } from "lexical";
import {
  $getNodeByKey,
  $getSelection,
  $isNodeSelection,
  $setSelection,
  COMMAND_PRIORITY_LOW,
  DRAGSTART_COMMAND,
  KEY_ENTER_COMMAND,
  KEY_ESCAPE_COMMAND,
  ParagraphNode,
  RootNode,
  SELECTION_CHANGE_COMMAND,
  TextNode,
} from "lexical";
import { Maximize2, SlidersHorizontal, Star } from "lucide-react";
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
import { useEditorValue } from "@/ui/editor/editor-hooks/use-editor-value";
import { useNestedEditorState } from "@/ui/editor/editor-hooks/use-nested-editor-state";
import { ArrangeButtons, PopUpBar } from "@/ui/editor/editor-ui/arrange-buttons";
import { ContentEditable } from "@/ui/editor/editor-ui/content-editable";
import {
  EDIT_PICTURE_COMMAND,
  type FormatChange,
  OutlinePopover,
  WrapPopover,
} from "@/ui/editor/editor-ui/format-controls";
import { OverPage } from "@/ui/editor/editor-ui/object-frame";
import { Resizer } from "@/ui/editor/editor-ui/resizer";
import { ImagesExtension } from "@/ui/editor/extensions/images-extension";
import { LayersExtension } from "@/ui/editor/extensions/layers-extension";
import { $changeFormat, $selectedObjects } from "@/ui/editor/layers";
import { dashArray, type Format, shadowCss, turnCss } from "@/ui/editor/nodes/format-state";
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
  const [isSelected, setSelected] = useLexicalNodeSelection(nodeKey);
  const [isResizing, setIsResizing] = useState<boolean>(false);
  // const { isCollabActive } = useCollaborationContext();
  const [editor] = useLexicalComposerContext();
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
  // What a turn, or the panel, shows before it is let go and kept.
  const [dragged, setPreview] = useState<Partial<Format> | null>(null);
  const previewed = useExtensionSignalValue(LayersExtension, "preview");
  const preview = dragged ?? (isSelected ? previewed : null);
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

  useEffect(() => {
    return mergeRegister(
      editor.registerCommand(
        EDIT_PICTURE_COMMAND,
        (key) => {
          if (key !== nodeKey) return false;
          setEditing(true);
          return true;
        },
        COMMAND_PRIORITY_LOW
      ),
      editor.registerCommand(
        SELECTION_CHANGE_COMMAND,
        (_, activeEditor) => {
          activeEditorRef.current = activeEditor;
          return false;
        },
        COMMAND_PRIORITY_LOW
      ),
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
      editor.registerCommand(KEY_ENTER_COMMAND, $onEnter, COMMAND_PRIORITY_LOW),
      editor.registerCommand(KEY_ESCAPE_COMMAND, $onEscape, COMMAND_PRIORITY_LOW)
    );
  }, [editor, nodeKey, $onEnter, $onEscape]);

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

    onFormat({ width: nextWidth, height: nextHeight });
  };

  const onResizeStart = () => {
    setIsResizing(true);
  };

  const onFormat: FormatChange = (patch, commit = true) => {
    setPreview(commit ? null : patch);
    if (!commit) return;
    editor.update(() => {
      const node = $getNodeByKey(nodeKey);
      if ($isImageNode(node)) $changeFormat(editor, node, patch);
    });
  };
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

  // Alone: several have one frame around them all.
  const alone = useEditorValue(editor, () => $selectedObjects().length === 1);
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
  const controls =
    isResizing || preview ? null : (
      <>
        {/* One row; the picture between its buttons still takes a click. */}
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
          </div>
        </div>
        {editingMode ? (
          <PopUpBar>
            <OutlinePopover label={t("pictureBorder")} format={format} onChange={onFormat} />
            <WrapPopover />
            <ArrangeButtons />
          </PopUpBar>
        ) : null}
        {resizable && editingMode && !showCaption && !isLoadError && captionsEnabled ? (
          <Button
            className="pointer-events-auto absolute bottom-1 left-1/2 -translate-x-1/2"
            ref={buttonRef}
            variant="outline"
            onClick={setShowCaption}
          >
            {t("caption.add")}
          </Button>
        ) : null}
      </>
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
            picture("max-w-full cursor-default")
          )}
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
        {isFocused && alone && !format.locked ? (
          editingMode && resizable ? (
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
              onDoubleClick={opensFullSize ? openFullSize : undefined}
            >
              {controls}
            </Resizer>
          ) : (
            // A suggestion carries words, not pictures: while suggesting, one
            // is framed for what opens it and no more.
            <OverPage editor={editor} keys={[nodeKey]}>
              <div className="absolute inset-0 outline-2 outline-primary outline-offset-2" />
              {controls}
            </OverPage>
          )
        ) : null}
      </>
    </Suspense>
  );
}
