/**
 * Exporting one item, for whoever may: the button that opens the export
 * wizard for it, in the formats it has, from its settings' export card, and
 * Export as in the menus on its own page.
 *
 * Everything is derived from the tool and the item: a file's formats follow
 * its type, a whiteboard adds pictures only the browser can draw, a
 * document's report draws its widgets as the page shows them, and a project
 * starts from the exporting person's view of its tasks. A tool
 * plug-in's row's formats come with its settings.
 */

import { FileDown } from "lucide-react";
import { type ReactNode, useRef } from "react";
import { useTranslation } from "react-i18next";

import { FileType, Tool, type ToolCan } from "@/api/generated/initiativeAPI.schemas";
import { EntitiesExportButton } from "@/components/exports/BulkExportButton";
import type { ExportExtraAction, ExportFormatOption } from "@/components/exports/ExportButton";
import type { ExportContentSeed } from "@/components/exports/ExportWizard";
import { selectionExportFormats } from "@/components/exports/formats";
import { loadWhiteboardSceneFromContent } from "@/components/tools/files/whiteboardSceneCache";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useExportJob } from "@/hooks/useExportJob";
import { useProjectTaskExportView } from "@/hooks/useProjectTaskView";
import { downloadBlob } from "@/lib/csv";
import { exportFilenameStem } from "@/lib/exportDownload";
import { toast } from "@/lib/mascotToast";
import {
  isBuiltInTool,
  toolEnvelopeType,
  toolExportEndpoint,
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
  if (tool === Tool.file && item.file_type === FileType.lexical) {
    return <DocumentExport {...props} />;
  }
  return <Export {...props} />;
}

type ExportProps = ItemExportProps & {
  formats: ExportFormatOption[];
  extraActions?: ExportExtraAction[];
  content?: ExportContentSeed;
  pictures?: () => Promise<Record<string, string>>;
};

/** A document's report draws its widgets as the exporting person sees them
 *  on its page; exported from anywhere else, each prints its title. */
const DocumentExport = (props: ExportProps) => {
  const communityId = useActiveCommunityId();
  return <Export {...props} pictures={() => pictureWidgets(communityId, props.item.content)} />;
};

/** A project's export lists the tasks the exporting person's view of it does. */
const ProjectExport = (props: ExportProps) => (
  <Export {...props} content={useProjectTaskExportView(props.item.id)} />
);

const WhiteboardExport = (props: ExportProps) => (
  <Export {...props} extraActions={useWhiteboardPictures(props.item)} />
);

/** What one item's downloads are called: its name, and the importable
 *  envelope by the name the importer answers to. */
const downloadNames = (tool: string, item: ExportableItem, formats: ExportFormatOption[]) => {
  const builtIn = isBuiltInTool(tool) ? tool : null;
  // A tool plug-in's rows are named by their table's key, as its bulk export
  // names them.
  const stem = exportFilenameStem(
    item.name,
    builtIn ? toolKebabSingular(builtIn) : tool.split(".")[0]
  );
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
 * so an export that takes a while still arrives.
 */
export function useExportAsMenu(tool: Tool, item: ExportableItem | undefined): ReactNode {
  const { t } = useTranslation("exports");
  const communityId = useActiveCommunityId();
  const { busy, start } = useExportJob();
  const offered = item ? itemExportFormats(tool, item) : [];
  if (!item?.can.export || offered.length === 0) return null;
  const { stem, named } = downloadNames(tool, item, offered);
  const isDocument = tool === Tool.file && item.file_type === FileType.lexical;

  const exportAs = async (option: ExportFormatOption) => {
    const pictures =
      isDocument && option.format !== "json"
        ? await pictureWidgets(communityId, item.content)
        : null;
    await start({
      endpoint: toolExportEndpoint(tool),
      params: {
        ids: [item.id],
        format: option.format,
        ...option.extraParams,
        ...(pictures ? { filters: JSON.stringify({ widgets: { pictures } }) } : {}),
      },
      fallbackFilename: `${option.filenameStem ?? stem}.${option.format}`,
    });
  };

  return (
    <DropdownMenuSub>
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

function Export({
  tool,
  item,
  formats,
  variant,
  label,
  extraActions,
  content,
  pictures,
}: ExportProps) {
  const { stem, named } = downloadNames(tool, item, formats);
  return (
    <EntitiesExportButton
      tool={tool}
      ids={[item.id]}
      formats={named}
      filenameStem={stem}
      extraActions={extraActions}
      content={content}
      pictures={pictures}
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
