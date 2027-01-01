import { Loader2, Printer } from "lucide-react";
import { type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";

import { FileType, Tool } from "@/api/generated/initiativeAPI.schemas";
import { useExportFormat } from "@/components/exports/ExportButton";
import { type ExportableItem, useWidgetPictures } from "@/components/exports/ItemExportButton";
import { loadWhiteboardSceneFromContent } from "@/components/tools/files/whiteboardSceneCache";
import { usePrintShortcut } from "@/hooks/usePrintShortcut";
import { toast } from "@/lib/mascotToast";
import { canPrint, printPdf, printPicture } from "@/lib/printing";
import { toolExportEndpoint } from "@/lib/tools";
import { Button } from "@/ui/button";
import { DropdownMenuItem } from "@/ui/dropdown-menu";

/**
 * Print, for a file the editor keeps: a document prints the PDF it exports as,
 * and a whiteboard the picture it does, so each is for whoever may export it.
 * An uploaded file's is in its viewer, which knows the version it shows.
 * `save` stores what the page holds: the server makes the PDF from its own copy,
 * which the page's saves reach a while after the edit. `covered` is while an
 * older version is drawn in its place, which Ctrl+P must not take for this one.
 */
export function usePrintFile(
  file: ExportableItem | undefined,
  save: () => Promise<void>,
  covered = false
): {
  item: ReactNode;
  button: ReactNode;
} {
  const { t } = useTranslation("files");
  // Saving or drawing it, before there is anything to print.
  const [preparing, setPreparing] = useState(false);
  const name = file?.name ?? "";

  /** Whether it went through; if not, says so. */
  const attempt = async (step: () => Promise<void>) => {
    try {
      await step();
      return true;
    } catch (error) {
      console.error("Print error:", error);
      toast.error(t("viewer.printError"));
      return false;
    }
  };

  const { busy: exporting, exportAs } = useExportFormat({
    endpoint: toolExportEndpoint(Tool.file),
    params: { ids: [file?.id] },
    filenameStem: name,
    pictures: useWidgetPictures(Tool.file, file),
    deliver: async (pdf) => {
      await attempt(() => printPdf(pdf, name));
    },
  });

  const printDocument = async () => {
    setPreparing(true);
    const saved = await attempt(save);
    setPreparing(false);
    if (saved) await exportAs({ format: "pdf", labelKey: "" });
  };

  const printWhiteboard = async () => {
    setPreparing(true);
    await attempt(async () => {
      const { elements, appState, files } = loadWhiteboardSceneFromContent(file?.content);
      // Lazy: the excalidraw bundle is heavy.
      const { exportToSvg } = await import("@excalidraw/excalidraw");
      const svg = await exportToSvg({
        elements,
        appState: { ...appState, exportWithDarkMode: false },
        files,
      });
      await printPicture(new Blob([svg.outerHTML], { type: "image/svg+xml" }), name);
    });
    setPreparing(false);
  };

  const isDocument = file?.file_type === FileType.lexical;
  const printable =
    file?.can.export && canPrint() && (isDocument || file.file_type === FileType.excalidraw);
  const busy = exporting || preparing;
  const print = () => {
    if (!busy) void (isDocument ? printDocument() : printWhiteboard());
  };
  usePrintShortcut(printable && !covered ? print : null);
  if (!printable) return { item: null, button: null };

  return {
    item: (
      <DropdownMenuItem key="print" disabled={busy} onSelect={print}>
        {busy ? <Loader2 className="animate-spin" /> : <Printer />}
        {t("viewer.print")}
      </DropdownMenuItem>
    ),
    button: (
      <Button type="button" variant="ghost" size="sm" onClick={print} pending={busy}>
        <Printer className="h-4 w-4" />
        {t("viewer.print")}
      </Button>
    ),
  };
}
