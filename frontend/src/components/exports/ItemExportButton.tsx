/**
 * Exporting one item, for whoever may: the button that opens the export
 * wizard for it, in the formats it has, from its settings' export card, and
 * Export as in the menus on its own page.
 *
 * Everything is derived from the tool and the item: a file's formats follow
 * its type, a whiteboard adds pictures only the browser can draw, a
 * document's report draws its widgets as the page shows them, a wiki's page
 * exports on its own as a document, and a project starts from the exporting
 * person's view of its tasks. A tool
 * plug-in's row's formats come with its settings.
 */

import { FileDown } from "lucide-react";
import { type ReactNode, useRef } from "react";
import { useTranslation } from "react-i18next";

import { FileType, Tool, type ToolCan } from "@/api/generated/initiativeAPI.schemas";
import { EntitiesExportButton } from "@/components/exports/BulkExportButton";
import {
  type ExportExtraAction,
  type ExportFormatOption,
  useExportFormat,
  type WidgetPictures,
} from "@/components/exports/ExportButton";
import type { ExportContentSeed } from "@/components/exports/ExportWizard";
import { genericFormatOptions, selectionExportFormats } from "@/components/exports/formats";
import { loadWhiteboardSceneFromContent } from "@/components/tools/files/whiteboardSceneCache";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useProjectTaskExportView } from "@/hooks/useProjectTaskView";
import { downloadBlob } from "@/lib/csv";
import { exportFilenameStem } from "@/lib/exportDownload";
import { toast } from "@/lib/mascotToast";
import {
  isBuiltInTool,
  toolEnvelopeType,
  toolExportEndpoint,
  toolExportFormats,
  toolKebabSingular,
} from "@/lib/tools";
import { pictureWidgets } from "@/lib/widgets/pictures";
import {
  DropdownMenuItem,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
} from "@/ui/dropdown-menu";

export interface ExportableItem {
  id: number;
  name: string;
  can: ToolCan;
  /** A file's type, which decides its formats. */
  file_type?: FileType;
  /** A file's content: a whiteboard's pictures are drawn from its scene. */
  content?: unknown;
}

interface ItemExportProps {
  /** A built-in tool, or a tool plug-in's kind. */
  tool: string;
  item: ExportableItem;
  /** A tool plug-in's row's formats, which come with its settings. */
  formats?: ExportFormatOption[];
  variant?: "outline" | "default";
  /** Its words, in place of "Export". */
  label?: string;
}

/** What one item exports as; nothing for one of a tool with no export. */
export const itemExportFormats = (
  tool: string,
  item: ExportableItem,
  formats?: ExportFormatOption[]
): ExportFormatOption[] =>
  formats ?? (isBuiltInTool(tool) ? selectionExportFormats(tool, [item]) : null) ?? [];

export function ItemExportButton({ tool, item, formats, variant, label }: ItemExportProps) {
  const offered = itemExportFormats(tool, item, formats);
  if (!item.can.export || offered.length === 0) return null;
  const props = { tool, item, formats: offered, variant, label };
  if (tool === Tool.project) return <ProjectExport {...props} />;
  if (tool === Tool.file && item.file_type === FileType.excalidraw) {
    return <WhiteboardExport {...props} />;
  }
  return <Export {...props} />;
}

type ExportProps = ItemExportProps & {
  formats: ExportFormatOption[];
  extraActions?: ExportExtraAction[];
  content?: ExportContentSeed;
};

/** One page of a wiki, to export on its own. */
interface ExportablePage {
  id: number;
  title: string;
  content?: unknown;
}

/** A document's widgets, or a wiki page's, as the exporting person sees them
 *  on its page, for a report of it to draw; exported from anywhere else, each
 *  prints its title. */
export function useWidgetPictures(
  tool: string,
  item: ExportableItem | undefined,
  page?: ExportablePage
): WidgetPictures | undefined {
  const communityId = useActiveCommunityId();
  const shown =
    page ?? (tool === Tool.file && item?.file_type === FileType.lexical ? item : undefined);
  return shown && ((format) => pictureWidgets(communityId, shown.content, format));
}

/** A project's export lists the tasks the exporting person's view of it does. */
const ProjectExport = (props: ExportProps) => (
  <Export {...props} content={useProjectTaskExportView(props.item.id)} />
);

const WhiteboardExport = (props: ExportProps) => (
  <Export {...props} extraActions={useWhiteboardPictures(props.item)} />
);

/** What one item's downloads are called: its name, and the importable
 *  envelope by the name the importer answers to. */
const downloadNames = (tool: string, name: string, formats: ExportFormatOption[]) => {
  const builtIn = isBuiltInTool(tool) ? tool : null;
  // A tool plug-in's rows are named by their table's key, as its bulk export
  // names them.
  const stem = exportFilenameStem(name, builtIn ? toolKebabSingular(builtIn) : tool.split(".")[0]);
  const named = builtIn
    ? formats.map((option) =>
        option.format === "json" && !option.filenameStem
          ? { ...option, filenameStem: `${stem}.${toolEnvelopeType(builtIn)}` }
          : option
      )
    : formats;
  return { stem, named };
};

/**
 * Export as, for the menus on an item's own page: each format downloads at
 * once, with nothing to choose on the way, and a document's report draws its
 * widgets as the page shows them. The page calls it, and outlives its menus,
 * so an export that takes a while still arrives. `page` is the wiki's page it
 * is for, which exports on its own in the formats a wiki is read in. `save`
 * stores what the page holds first, on a page edited in place.
 */
export function useExportAsMenu(
  tool: string,
  item: ExportableItem | undefined,
  { page, save }: { page?: ExportablePage; save?: () => Promise<void> } = {}
): ReactNode {
  const { t } = useTranslation("exports");
  // A page alone is a document to read, with no importable file of its own.
  const offered = page
    ? genericFormatOptions(
        (toolExportFormats(tool as Tool) ?? []).filter((format) => format !== "json")
      )
    : item && itemExportFormats(tool, item);
  const { stem, named } = downloadNames(tool, page?.title ?? item?.name ?? "", offered ?? []);
  const { busy, exportAs } = useExportFormat({
    endpoint: toolExportEndpoint(tool),
    params: { ids: [item?.id] },
    filters: page && { page: { id: page.id } },
    filenameStem: stem,
    pictures: useWidgetPictures(tool, item, page),
    save,
  });
  if (!item?.can.export || named.length === 0) return null;

  return (
    <DropdownMenuSub key="export">
      <DropdownMenuSubTrigger disabled={busy}>
        <FileDown />
        {t("export.as")}
      </DropdownMenuSubTrigger>
      <DropdownMenuSubContent>
        {named.map((option) => (
          <DropdownMenuItem key={option.labelKey} onSelect={() => void exportAs(option)}>
            {t(option.labelKey as never)}
          </DropdownMenuItem>
        ))}
      </DropdownMenuSubContent>
    </DropdownMenuSub>
  );
}

function Export({ tool, item, formats, variant, label, extraActions, content }: ExportProps) {
  const { stem, named } = downloadNames(tool, item.name, formats);
  return (
    <EntitiesExportButton
      tool={tool}
      ids={[item.id]}
      formats={named}
      filenameStem={stem}
      extraActions={extraActions}
      content={content}
      pictures={useWidgetPictures(tool, item)}
      variant={variant}
      label={label}
    />
  );
}

/**
 * A whiteboard's PNG and SVG, which only Excalidraw's own renderer draws
 * faithfully, so they are made in the browser from the scene while the engine
 * handles the importable JSON.
 */
function useWhiteboardPictures(item: ExportableItem): ExportExtraAction[] {
  const { t } = useTranslation("exports");
  const stem = exportFilenameStem(item.name, "file");
  // Engine entries are debounced by the wizard's busy state; the client-side
  // renders need their own in-flight guard.
  const exporting = useRef(false);

  const exportScene = async (kind: "png" | "svg") => {
    if (exporting.current) return;
    exporting.current = true;
    try {
      const scene = loadWhiteboardSceneFromContent(item.content);
      // Lazy: the excalidraw bundle is heavy.
      const { exportToBlob, exportToSvg } = await import("@excalidraw/excalidraw");
      if (kind === "png") {
        const blob = await exportToBlob({
          elements: scene.elements,
          appState: scene.appState,
          files: scene.files,
          mimeType: "image/png",
        });
        downloadBlob(blob, `${stem}.png`);
      } else {
        const svg = await exportToSvg({
          elements: scene.elements,
          appState: scene.appState,
          files: scene.files,
        });
        downloadBlob(new Blob([svg.outerHTML], { type: "image/svg+xml" }), `${stem}.svg`);
      }
      toast.success(t("export.success"));
    } catch {
      toast.error(t("export.error"));
    } finally {
      exporting.current = false;
    }
  };

  return [
    { labelKey: "export.formatPng", onSelect: () => void exportScene("png") },
    { labelKey: "export.formatSvg", onSelect: () => void exportScene("svg") },
  ];
}
