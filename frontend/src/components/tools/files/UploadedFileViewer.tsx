import {
  Download,
  ExternalLink,
  FileText,
  Loader2,
  Pencil,
  Printer,
  SlidersHorizontal,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import type { PDFDocumentProxy } from "pdfjs-dist";
import { lazy, Suspense, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Document, Page } from "react-pdf";

import { FileKind, FileType } from "@/api/generated/initiativeAPI.schemas";
import { ImportPeopleStep } from "@/components/imports/ImportPeopleStep";
import { Markdown } from "@/components/markdown/Markdown";
import { MessagePreview, messageFacts } from "@/components/tools/files/MessagePreview";
import {
  useConvertFile,
  useFileConversion,
  useFilePreview,
  useFileVersions,
  usePutVideoThumbnail,
  useUploadFileVersion,
} from "@/hooks/useFiles";
import { usePrintShortcut } from "@/hooks/usePrintShortcut";
import { toast } from "@/lib/mascotToast";
import { PDF_OPTIONS } from "@/lib/pdfjs";
import {
  canPrint,
  canPrintPages,
  printElement,
  printMessage,
  printPdf,
  printPicture,
  printText,
} from "@/lib/printing";
import { resolveFileDownloadUrl, resolveFileVersionDownloadUrl } from "@/lib/uploadUrl";
import { drawVideoFrame } from "@/lib/videoFrame";
import { Button } from "@/ui/button";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import { fileIcon } from "@/ui/lib/fileIcon";
import { FILE_TYPE_KINDS } from "@/ui/lib/fileTypes";
import { formatBytes, getFileExtension, getFileTypeLabel } from "@/ui/lib/fileUtils";
import { cn } from "@/ui/lib/utils";
import { Lightbox } from "@/ui/lightbox";

import "react-pdf/dist/Page/AnnotationLayer.css";
import "react-pdf/dist/Page/TextLayer.css";
import { StatusMessage } from "@/ui/status-message";

// The editor and the shapes it cuts to load when a picture is edited.
const PhotoEditor = lazy(() =>
  import("@/ui/photo-editor").then((m) => ({ default: m.PhotoEditor }))
);

interface UploadedFileViewerProps {
  fileId: number;
  /** The file's OWNING community — downloads are addressed by it, not the
   * active community, so cross-community surfaces (My Tools) resolve correctly. */
  communityId: number;
  /** Whose members its comments' authors are picked from. */
  initiativeId: number;
  fileUrl: string;
  contentType?: string | null;
  originalFilename?: string | null;
  fileSize?: number | null;
  /** Whether the current user can change the file (write or owner). */
  canEdit?: boolean;
  /** The version to show: an older one, chosen in its version history; the
   *  current one when left out. */
  versionId?: number | null;
  /** The current version's thumbnail. A video without one is given a frame
   *  of itself when somebody who can edit it opens it. */
  thumbnailUrl?: string | null;
  /** The file's type, and the type it becomes when converted to edit it
   *  (`null` for one that does not convert). */
  fileType: FileType;
  convertsTo?: FileType | null;
}

/** Pictures edited here: the types the browser reads and writes back as
 *  themselves, so a new version is the same kind of file. */
const EDITABLE_PICTURES = new Set<FileType>([FileType.jpeg, FileType.png, FileType.webp]);

/** Saved emails and web pages, which the server reads for their preview. */
const PREVIEWED = new Set<FileType>([
  FileType.eml,
  FileType.emlx,
  FileType.msg,
  FileType.mhtml,
  FileType.webarchive,
]);

/** What a web page's own frame lets it load (`USER_CONTENT_CSP`), for a copy of
 *  it that is printed. */
const HTML_POLICY =
  "<!doctype html><meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'\">";

const readText = async (url: string) => {
  const response = await fetch(url, { credentials: "include" });
  if (!response.ok) throw new Error(`Reading the file answered ${response.status}`);
  return response.text();
};

/** What converting a file of each type keeps, said before it is converted. */
const CONVERT_NOTES = {
  [FileType.xlsx]: "convert.toSheet.xlsx",
  [FileType.xls]: "convert.toSheet.values",
  [FileType.ods]: "convert.toSheet.ods",
  [FileType.numbers]: "convert.toSheet.numbers",
  [FileType.csv]: "convert.toSheet.table",
  [FileType.tsv]: "convert.toSheet.table",
  [FileType.docx]: "convert.toDocument.word",
  [FileType.odt]: "convert.toDocument.word",
  [FileType.pages]: "convert.toDocument.pages",
  [FileType.md]: "convert.toDocument.markdown",
  [FileType.txt]: "convert.toDocument.text",
} as const;

export const UploadedFileViewer = ({
  fileId,
  communityId,
  initiativeId,
  fileUrl,
  contentType,
  originalFilename,
  fileSize,
  canEdit = false,
  versionId = null,
  thumbnailUrl = null,
  fileType,
  convertsTo = null,
}: UploadedFileViewerProps) => {
  const { t } = useTranslation(["files", "common"]);

  // ── Its versions ────────────────────────────────────────────────────────
  // Its history uploads, deletes and puts back versions; this shows one.
  const { data: versions } = useFileVersions(fileId);
  const { mutate: putVideoThumbnail } = usePutVideoThumbnail();
  const convert = useConvertFile({ onSuccess: () => setConvertOpen(false) });
  const [convertOpen, setConvertOpen] = useState(false);
  // Only a document brings comments, whose authors are asked about. One that
  // can't be read says so once it is converted.
  const asks = convertOpen && convertsTo === FileType.lexical;
  const conversion = useFileConversion(fileId, { enabled: asks });
  const people = conversion.isFetching ? [] : (conversion.data?.people ?? []);
  // What was picked since the dialog opened, over what was suggested.
  const [picked, setPicked] = useState<Record<string, number | null>>({});
  const matches = {
    ...Object.fromEntries(people.map((p) => [p.handle, p.suggested_user_id ?? null])),
    ...picked,
  };
  const convertNote =
    fileType && fileType in CONVERT_NOTES
      ? CONVERT_NOTES[fileType as keyof typeof CONVERT_NOTES]
      : undefined;
  const currentVersion = useMemo(() => versions?.find((v) => v.is_current) ?? null, [versions]);
  const selectedVersion = useMemo(() => {
    if (versionId == null) return currentVersion;
    return versions?.find((v) => v.id === versionId) ?? currentVersion;
  }, [versions, versionId, currentVersion]);
  const isViewingCurrent = selectedVersion == null || selectedVersion.is_current;

  // Always render via the version-specific URL once the version is known —
  // including the current version. The version id lives in the path, so when a
  // new version is uploaded (the current version's id changes) the URL changes
  // too, busting the browser/react-pdf/<img> cache that keys on the URL string.
  // (The plain /download URL is constant and would otherwise show stale bytes.)
  // Falls back to the file download URL only until the version list loads.
  const resolvedUrl = selectedVersion
    ? resolveFileVersionDownloadUrl(fileId, selectedVersion.id, communityId)
    : resolveFileDownloadUrl(fileId, communityId);
  const inlineUrl = selectedVersion
    ? resolveFileVersionDownloadUrl(fileId, selectedVersion.id, communityId, true)
    : resolveFileDownloadUrl(fileId, communityId, true);

  // Header metadata follows the selected version (falls back to props/current).
  const displayFilename = selectedVersion?.original_filename ?? originalFilename;
  const displayFileSize = selectedVersion?.file_size ?? fileSize;

  const fileTypeLabel = getFileTypeLabel(contentType, displayFilename);
  const extension = getFileExtension(displayFilename || fileUrl);

  // PDF viewer state
  const [numPages, setNumPages] = useState<number | null>(null);
  const [scale, setScale] = useState(1.0);
  const [pdfError, setPdfError] = useState<string | null>(null);
  const [baseWidth, setBaseWidth] = useState<number | null>(null);
  // Intrinsic width (PDF units) of the widest page in the file. Every page
  // renders at one shared scale derived from it, so a file that mixes single
  // pages with spreads keeps their relative widths instead of stretching each
  // page to fill the viewer.
  const [maxPageWidth, setMaxPageWidth] = useState<number | null>(null);
  const toolbarRef = useRef<HTMLDivElement>(null);
  // The file the measurement below belongs to, so a version switched mid-flight
  // doesn't get the previous file's scale.
  const measuredPdfRef = useRef<PDFDocumentProxy | null>(null);

  // Image viewer state
  const [lightboxOpen, setLightboxOpen] = useState(false);
  // A picture edited here is saved as its next version.
  const [editing, setEditing] = useState(false);
  const uploadVersion = useUploadFileVersion();

  // Markdown viewer state
  // What was read, beside where from: another version's text is never shown, or
  // printed, as this one's. Null text is a file that couldn't be read.
  const [markdownRead, setMarkdownRead] = useState<{ url: string; text: string | null } | null>(
    null
  );
  const [showRendered, setShowRendered] = useState(true);
  const markdownRef = useRef<HTMLDivElement>(null);

  const [printing, setPrinting] = useState(false);

  // How the file is shown follows from its kind. An Illustrator file is
  // usually a PDF inside, so it is shown as one until it turns out not to be.
  const kind = FILE_TYPE_KINDS[fileType];
  const isPdf = kind === FileKind.pdf || (fileType === FileType.ai && !pdfError);
  const isText = extension === "txt" || contentType === "text/plain";
  const isHtml = extension === "html" || extension === "htm" || contentType === "text/html";
  const isImage = kind === FileKind.image;
  const isMarkdown =
    extension === "md" || extension === "markdown" || contentType === "text/markdown";
  // Played by the browser's own player; one it cannot play offers the download.
  const isVideo = kind === FileKind.video;
  const isAudio = kind === FileKind.audio;

  // Measure toolbar width once on mount for PDF sizing
  useEffect(() => {
    const measureWidth = () => {
      if (toolbarRef.current) {
        setBaseWidth(toolbarRef.current.clientWidth);
      }
    };

    // Measure after a short delay to ensure layout is complete
    const timeoutId = setTimeout(measureWidth, 50);
    return () => clearTimeout(timeoutId);
  }, []);

  // A video with no thumbnail gets a frame of itself from the first editor to
  // open it. Where the browser keeps the frame from the page, it gets none.
  const frameVersionId = selectedVersion?.is_current ? selectedVersion.id : null;
  useEffect(() => {
    if (!isVideo || !canEdit || thumbnailUrl || frameVersionId == null || !inlineUrl) return;
    const leaving = new AbortController();
    drawVideoFrame(inlineUrl, leaving.signal)
      .then((frame) => putVideoThumbnail({ fileId, versionId: frameVersionId, frame }))
      .catch(() => {});
    return () => leaving.abort();
  }, [isVideo, canEdit, thumbnailUrl, frameVersionId, inlineUrl, fileId, putVideoThumbnail]);

  // Fetch markdown content for rendering
  useEffect(() => {
    if (!isMarkdown || !inlineUrl) return;
    let left = false;
    readText(inlineUrl)
      .catch(() => null)
      .then((text) => {
        if (!left) setMarkdownRead({ url: inlineUrl, text });
      });
    return () => {
      left = true;
    };
  }, [isMarkdown, inlineUrl]);
  const markdownShown = markdownRead?.url === inlineUrl ? markdownRead : null;

  // Office files can't be rendered in-browser without external services
  const isWord =
    ["doc", "docx"].includes(extension) ||
    contentType === "application/msword" ||
    contentType === "application/vnd.openxmlformats-officedocument.wordprocessingml.document";
  const isExcel =
    ["xls", "xlsx"].includes(extension) ||
    contentType === "application/vnd.ms-excel" ||
    contentType === "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";
  const isPowerPoint =
    ["ppt", "pptx"].includes(extension) ||
    contentType === "application/vnd.ms-powerpoint" ||
    contentType === "application/vnd.openxmlformats-officedocument.presentationml.presentation";
  const isOffice = isWord || isExcel || isPowerPoint;

  const handleDownload = () => {
    if (!resolvedUrl) return;

    const link = document.createElement("a");
    link.href = resolvedUrl;
    link.download = displayFilename || "file";
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
  };

  const handleOpenInNewTab = () => {
    if (!inlineUrl) return;
    window.open(inlineUrl, "_blank", "noopener,noreferrer");
  };

  // A saved email or web page prints what its preview shows of it.
  const previewed = selectedVersion != null && PREVIEWED.has(selectedVersion.file_type);
  const { data: preview } = useFilePreview(fileId, selectedVersion?.id ?? 0, {
    enabled: previewed && !isPdf,
  });

  // What Print does with the version shown, drawn in the same order as below:
  // nothing for a file the page can't draw, or hasn't yet.
  const printShown = ((): (() => Promise<void>) | null => {
    if (!inlineUrl || !canPrint()) return null;
    const name = displayFilename || t("viewer.file");
    if (isPdf) return pdfError ? null : () => printPdf(inlineUrl, name);
    if (!isImage && !canPrintPages()) return null;
    if (previewed) {
      return preview
        ? () =>
            printMessage(preview.html, name, {
              subject: preview.subject,
              facts: messageFacts(preview, t),
            })
        : null;
    }
    if (isText) return async () => printText(await readText(inlineUrl), name);
    // Held to what its frame lets it load: its own inline styles.
    if (isHtml) {
      return async () => printMessage(`${HTML_POLICY}${await readText(inlineUrl)}`, name);
    }
    if (isImage) return () => printPicture(inlineUrl, name);
    if (isMarkdown && markdownShown?.text != null) {
      return async () => {
        if (markdownRef.current) await printElement(markdownRef.current, name);
      };
    }
    return null;
  })();

  const handlePrint = async () => {
    if (!printShown || printing) return;
    setPrinting(true);
    try {
      await printShown();
    } catch (error) {
      console.error("Print error:", error);
      toast.error(t("viewer.printError"));
    } finally {
      setPrinting(false);
    }
  };
  usePrintShortcut(printShown && (() => void handlePrint()));

  const onDocumentLoadSuccess = async (pdf: PDFDocumentProxy) => {
    measuredPdfRef.current = pdf;
    setNumPages(pdf.numPages);
    setMaxPageWidth(null);
    setPdfError(null);

    // Read each page's viewport (page dictionaries only — no rendering) to find
    // the widest one. `getViewport` already accounts for page rotation.
    const widths = await Promise.all(
      Array.from({ length: pdf.numPages }, (_, index) =>
        pdf
          .getPage(index + 1)
          .then((page) => page.getViewport({ scale: 1 }).width)
          // One unreadable page shouldn't decide the scale for the rest.
          .catch(() => 0)
      )
    );

    // A newer version finished loading while we were measuring.
    if (measuredPdfRef.current !== pdf) return;

    const widest = Math.max(...widths);
    if (widest > 0) {
      setMaxPageWidth(widest);
    } else {
      setPdfError(t("viewer.pdfError"));
    }
  };

  const onDocumentLoadError = (error: Error) => {
    console.error("PDF load error:", error);
    setPdfError(t("viewer.pdfError"));
  };

  const zoomIn = () => setScale((prev) => Math.min(2.5, prev + 0.25));
  const zoomOut = () => setScale((prev) => Math.max(0.5, prev - 0.25));

  // One scale for the whole file: fit the widest page to the viewer (minus the
  // container padding), then apply the user's zoom on top. Null until the pages
  // have been measured.
  const pageScale =
    baseWidth !== null && maxPageWidth !== null ? ((baseWidth - 32) * scale) / maxPageWidth : null;

  if (!resolvedUrl || !inlineUrl) {
    return <StatusMessage />;
  }

  // A file shown only as a card is drawn by its kind's mark.
  const { Icon: KindIcon, colorClass: kindColor } = fileIcon({ file_type: fileType });

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="text-muted-foreground text-sm">
          <span className="font-medium">{fileTypeLabel}</span>
          {displayFileSize && <span className="ml-2">({formatBytes(displayFileSize)})</span>}
          {displayFilename && (
            <span className="ml-2 inline-block max-w-50 truncate align-bottom">
              {displayFilename}
            </span>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {canEdit && convertsTo && isViewingCurrent && (
            <Button
              size="sm"
              onClick={() => {
                setPicked({});
                setConvertOpen(true);
              }}
            >
              <Pencil className="h-4 w-4" />
              {t("convert.edit")}
            </Button>
          )}
          {canEdit &&
            isImage &&
            EDITABLE_PICTURES.has(fileType) &&
            isViewingCurrent &&
            inlineUrl && (
              <Button size="sm" onClick={() => setEditing(true)}>
                <SlidersHorizontal className="h-4 w-4" />
                {t("viewer.editPicture")}
              </Button>
            )}
          <Button variant="outline" size="sm" onClick={handleOpenInNewTab}>
            <ExternalLink className="h-4 w-4" />
            {t("viewer.openNewTab")}
          </Button>
          {printShown ? (
            <Button variant="outline" size="sm" onClick={handlePrint} pending={printing}>
              <Printer className="h-4 w-4" />
              {t("viewer.print")}
            </Button>
          ) : null}
          <Button variant="outline" size="sm" onClick={handleDownload}>
            <Download className="h-4 w-4" />
            {t("viewer.download")}
          </Button>
        </div>
      </div>
      <ConfirmDialog
        open={convertOpen}
        onOpenChange={setConvertOpen}
        title={t("convert.title")}
        description={convertNote ? t(convertNote) : undefined}
        confirmLabel={t("convert.confirm")}
        loadingLabel={t("convert.converting")}
        onConfirm={() =>
          convert.mutate({
            fileId,
            people: Object.fromEntries(
              Object.entries(matches).filter(
                (match): match is [string, number] => match[1] !== null
              )
            ),
          })
        }
        isLoading={convert.isPending}
        confirmDisabled={asks && conversion.isFetching}
      >
        <p className="text-muted-foreground text-sm">{t("convert.replaces")}</p>
        {asks && conversion.isFetching ? (
          <p role="status" className="flex items-center gap-2 text-muted-foreground text-sm">
            <Loader2 className="h-4 w-4 animate-spin" />
            {t("convert.reading")}
          </p>
        ) : null}
        {people.length > 0 ? (
          <section className="space-y-2" aria-labelledby="convert-people">
            <h3 id="convert-people" className="font-medium text-sm">
              {t("convert.people")}
            </h3>
            <div className="max-h-72 overflow-y-auto">
              <ImportPeopleStep
                people={people}
                value={matches}
                onChange={setPicked}
                scope={{ type: "initiative", initiativeId }}
                note={t("convert.peopleNote")}
              />
            </div>
          </section>
        ) : null}
      </ConfirmDialog>
      {!isViewingCurrent && (
        <div className="rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-amber-700 text-sm dark:text-amber-400">
          {t(canEdit ? "versions.viewingOldCanEdit" : "versions.viewingOld")}
        </div>
      )}
      <div
        className="w-full min-w-0 overflow-hidden rounded-lg border bg-card"
        style={baseWidth ? { maxWidth: baseWidth } : undefined}
      >
        {isPdf ? (
          <div className="flex w-full flex-col overflow-hidden">
            {/* PDF Controls */}
            <div
              ref={toolbarRef}
              className="flex flex-wrap items-center justify-between gap-2 border-b bg-muted/50 px-4 py-2"
            >
              <span className="text-muted-foreground text-sm">
                {numPages ? t("viewer.pageCount", { count: numPages }) : t("viewer.loading")}
              </span>
              <div className="flex items-center gap-2">
                <Button variant="outline" size="sm" onClick={zoomOut} disabled={scale <= 0.5}>
                  <ZoomOut className="h-4 w-4" />
                </Button>
                <span className="w-16 text-center text-sm">{Math.round(scale * 100)}%</span>
                <Button variant="outline" size="sm" onClick={zoomIn} disabled={scale >= 2.5}>
                  <ZoomIn className="h-4 w-4" />
                </Button>
              </div>
            </div>

            {/* PDF Viewer */}
            <div
              className="min-w-0 overflow-auto bg-neutral-100 p-4 dark:bg-neutral-900"
              style={{ height: "70vh", minHeight: 500, maxWidth: "100%" }}
            >
              {pdfError ? (
                <div className="flex h-full flex-col items-center justify-center text-center">
                  <FileText className="mb-4 h-16 w-16 text-muted-foreground" />
                  <p className="mb-4 text-muted-foreground">{pdfError}</p>
                  <Button onClick={handleDownload}>
                    <Download className="h-4 w-4" />
                    {t("viewer.downloadPdf")}
                  </Button>
                </div>
              ) : baseWidth ? (
                <Document
                  file={inlineUrl}
                  options={PDF_OPTIONS}
                  // react-pdf 11 suspends while loading and throws failures to the
                  // nearest Error Boundary by default. The viewer handles both
                  // itself — the spinner below and the download fallback above —
                  // so neither escapes into the surrounding page.
                  suspense={false}
                  onLoadSuccess={onDocumentLoadSuccess}
                  onLoadError={onDocumentLoadError}
                  loading={
                    <div className="flex h-full items-center justify-center">
                      <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
                    </div>
                  }
                >
                  <div className="flex flex-col items-center gap-4">
                    {pageScale === null ? (
                      <div className="flex items-center justify-center p-8">
                        <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
                      </div>
                    ) : (
                      Array.from({ length: numPages || 0 }, (_, index) => (
                        <Page
                          // biome-ignore lint/suspicious/noArrayIndexKey: Page numbers are stable and 1-based, so using index as key is fine.
                          key={index + 1}
                          pageNumber={index + 1}
                          scale={pageScale}
                          loading={
                            <div className="flex items-center justify-center p-8">
                              <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
                            </div>
                          }
                        />
                      ))
                    )}
                  </div>
                </Document>
              ) : (
                <div className="flex h-full items-center justify-center">
                  <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
                </div>
              )}
            </div>
          </div>
        ) : previewed ? (
          <MessagePreview
            fileId={fileId}
            versionId={selectedVersion.id}
            title={displayFilename || t("viewer.file")}
          />
        ) : isText ? (
          // Use iframe for text files
          <iframe
            src={inlineUrl}
            className="w-full bg-muted"
            style={{ height: "70vh", minHeight: 500 }}
            title={originalFilename || t("viewer.textDocument")}
            sandbox=""
            referrerPolicy="no-referrer"
          />
        ) : isHtml ? (
          // Use sandboxed iframe for HTML files
          <iframe
            src={inlineUrl}
            className="w-full"
            style={{ height: "70vh", minHeight: 500 }}
            title={originalFilename || t("viewer.htmlDocument")}
            sandbox=""
            referrerPolicy="no-referrer"
          />
        ) : isImage ? (
          <>
            <button
              type="button"
              className="flex w-full cursor-zoom-in items-center justify-center overflow-auto bg-muted/50"
              style={{ height: "70vh", minHeight: 500 }}
              onClick={() => setLightboxOpen(true)}
            >
              <img
                src={inlineUrl}
                alt={originalFilename || t("viewer.image")}
                className="max-h-full max-w-full object-contain"
                referrerPolicy="no-referrer"
              />
            </button>
            <Lightbox
              open={lightboxOpen}
              onOpenChange={setLightboxOpen}
              items={inlineUrl ? [{ id: fileId, src: inlineUrl, alt: originalFilename || "" }] : []}
              index={0}
              onIndexChange={() => {}}
            />
            {editing && inlineUrl ? (
              <Suspense fallback={null}>
                <PhotoEditor
                  src={inlineUrl}
                  name={displayFilename || t("viewer.image")}
                  onSave={({ file }) =>
                    file ? uploadVersion.mutateAsync({ fileId, file }) : Promise.resolve()
                  }
                  onClose={() => setEditing(false)}
                />
              </Suspense>
            ) : null}
          </>
        ) : isVideo ? (
          <div
            className="flex w-full items-center justify-center bg-black"
            style={{ height: "70vh", minHeight: 500 }}
          >
            {/* biome-ignore lint/a11y/useMediaCaption: an uploaded video brings no caption track. */}
            <video
              src={inlineUrl}
              controls
              preload="metadata"
              className="max-h-full max-w-full"
              title={displayFilename || t("viewer.video")}
            />
          </div>
        ) : isAudio ? (
          <div className="flex flex-col items-center justify-center gap-6 bg-muted/50 px-6 py-16">
            <h3 className="w-full min-w-0 break-words text-center font-semibold text-xl tracking-tight">
              {displayFilename || t("viewer.audio")}
            </h3>
            {/* biome-ignore lint/a11y/useMediaCaption: an uploaded recording brings no caption track. */}
            <audio
              src={inlineUrl}
              controls
              preload="metadata"
              className="w-full max-w-xl"
              title={displayFilename || t("viewer.audio")}
            />
          </div>
        ) : isMarkdown ? (
          <div className="flex flex-col">
            <div className="flex items-center justify-between border-b bg-muted/50 px-4 py-2">
              <span className="text-muted-foreground text-sm">{t("viewer.markdownDocument")}</span>
              <Button variant="ghost" size="sm" onClick={() => setShowRendered((prev) => !prev)}>
                {showRendered ? t("viewer.showSource") : t("viewer.showRendered")}
              </Button>
            </div>
            <div className="overflow-auto p-6" style={{ height: "70vh", minHeight: 500 }}>
              {markdownShown === null ? (
                <div className="flex h-full items-center justify-center">
                  <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
                </div>
              ) : markdownShown.text === null ? (
                <p className="text-muted-foreground text-sm" role="alert">
                  {t("error")}
                </p>
              ) : (
                <div ref={markdownRef}>
                  {showRendered ? (
                    <Markdown content={markdownShown.text} />
                  ) : (
                    <pre className="whitespace-pre-wrap font-mono text-muted-foreground text-sm">
                      {markdownShown.text}
                    </pre>
                  )}
                </div>
              )}
            </div>
          </div>
        ) : isOffice ? (
          // Office files - show preview card with download options
          <div
            className="flex flex-col items-center justify-center bg-muted/50"
            style={{ height: "70vh", minHeight: 500 }}
          >
            <KindIcon className={cn("mb-6 h-24 w-24", kindColor)} />
            <h3 className="mb-2 font-semibold text-xl tracking-tight">
              {originalFilename || t("viewer.file")}
            </h3>
            <p className="mb-6 max-w-md text-center text-muted-foreground">
              {t("viewer.cannotPreview", { fileType: fileTypeLabel })}
              <br />
              {t("viewer.downloadToView", {
                app: isWord
                  ? "Microsoft Word"
                  : isExcel
                    ? "Microsoft Excel"
                    : "Microsoft PowerPoint",
              })}
            </p>
            <div className="flex gap-3">
              <Button onClick={handleDownload}>
                <Download className="h-4 w-4" />
                {t("viewer.downloadFileType", { fileType: fileTypeLabel })}
              </Button>
              <Button variant="outline" onClick={handleOpenInNewTab}>
                <ExternalLink className="h-4 w-4" />
                {t("viewer.openNewTab")}
              </Button>
            </div>
          </div>
        ) : (
          // Unknown file type - show generic download prompt
          <div
            className="flex flex-col items-center justify-center bg-muted/50"
            style={{ height: "70vh", minHeight: 500 }}
          >
            <KindIcon className={cn("mb-6 h-24 w-24", kindColor)} />
            <h3 className="mb-2 font-semibold text-xl tracking-tight">
              {originalFilename || t("viewer.file")}
            </h3>
            <p className="mb-6 text-muted-foreground">{t("viewer.unknownFileType")}</p>
            <Button onClick={handleDownload}>
              <Download className="h-4 w-4" />
              {t("viewer.downloadFile")}
            </Button>
          </div>
        )}
      </div>
    </div>
  );
};
