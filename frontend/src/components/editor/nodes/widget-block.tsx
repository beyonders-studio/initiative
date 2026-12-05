/**
 * A widget node on the page: the dashboard's widget, drawn by the dashboard's
 * own code, the full width of the text at the height it takes on a dashboard;
 * a long read, such as a summary, as tall as what it holds instead, since a
 * page is read by scrolling it rather than the widget. An editor drags its
 * bottom edge to make it taller or shorter, a grid row at a time, as on a
 * dashboard; a long read made shorter scrolls inside.
 *
 * Its editors read what they are writing, as the settings dialog's preview
 * does, since the room saves the document only every so often; everybody else
 * reads what the document saved, by the widget's id.
 */

import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { useLexicalEditable } from "@lexical/react/useLexicalEditable";
import { $getNodeByKey, type NodeKey } from "lexical";
import { type CSSProperties, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  useEditorInitiative,
  useEditorSubject,
} from "@/components/editor/context/editor-initiative-context";
import { $isWidgetNode, type WidgetNode } from "@/components/editor/nodes/widget-node";
import { DashboardWidget } from "@/components/tools/dashboards/DashboardWidget";
import { WidgetConfigDialog } from "@/components/tools/dashboards/WidgetConfigDialog";
import { useWidgetCatalog } from "@/hooks/useDashboards";
import { catalogEntry, type PlacedWidget } from "@/lib/widgets/definition";
import { WIDGET_ID_ATTR } from "@/lib/widgets/pictures";
import { WIDGET_GAP, WIDGET_ROW_HEIGHT, widgetHeight } from "@/lib/widgets/size";
import { cn } from "@/ui/lib/utils";

export interface WidgetBlockProps {
  widget: PlacedWidget;
  /** How tall an editor made it, in grid rows. */
  rows?: number;
  nodeKey: NodeKey;
}

export default function WidgetBlock({ widget, rows, nodeKey }: WidgetBlockProps) {
  const [editor] = useLexicalComposerContext();
  const editable = useLexicalEditable();
  const initiativeId = useEditorInitiative();
  const subject = useEditorSubject() ?? undefined;
  const catalog = useWidgetCatalog().data;
  const [configuring, setConfiguring] = useState(false);
  const entry = catalogEntry(catalog, widget.type);
  // While its edge is dragged, the rows it is being dragged to.
  const [dragged, setDragged] = useState<number | null>(null);
  const shown = dragged ?? rows;

  const update = (apply: (node: WidgetNode) => void) =>
    editor.update(() => {
      const node = $getNodeByKey(nodeKey);
      if ($isWidgetNode(node)) apply(node);
    });
  const change = (patch: Partial<PlacedWidget>) =>
    update((node) => node.setWidget({ ...node.getWidget(), ...patch }));

  return (
    <div
      {...{ [WIDGET_ID_ATTR]: widget.id }}
      className={cn(
        "group/widget relative my-2 h-(--widget-height) w-full",
        shown == null && "has-[[data-long-read]]:h-auto"
      )}
      style={
        {
          "--widget-height": `${widgetHeight(shown ?? entry?.default_h)}px`,
        } as CSSProperties
      }
    >
      <DashboardWidget
        widget={widget}
        binding={widget.binding}
        initiativeId={initiativeId}
        subject={subject}
        saved={!editable}
        canEdit={editable}
        movable={false}
        onConfigure={() => setConfiguring(true)}
        onRemove={() =>
          editor.update(() => {
            $getNodeByKey(nodeKey)?.remove();
          })
        }
      />
      {editable && (
        <HeightHandle
          rows={shown}
          minRows={entry?.min_h ?? 1}
          onDrag={setDragged}
          onDone={(next) => {
            setDragged(null);
            update((node) => node.setRows(next));
          }}
        />
      )}
      {editable && (
        <WidgetConfigDialog
          widget={widget}
          catalog={catalog}
          initiativeId={initiativeId}
          subject={subject}
          open={configuring}
          onOpenChange={setConfiguring}
          onSave={change}
        />
      )}
    </div>
  );
}

/** How many grid rows a block `height` pixels tall comes to, at least `least`. */
const rowsFor = (height: number, least: number) =>
  Math.max(least, Math.round((height + WIDGET_GAP) / (WIDGET_ROW_HEIGHT + WIDGET_GAP)));

/**
 * The block's bottom edge, which an editor drags a grid row at a time, or
 * moves with the arrow keys; a double-click lets it fit what it holds again.
 */
function HeightHandle({
  rows,
  minRows,
  onDrag,
  onDone,
}: {
  rows: number | undefined;
  minRows: number;
  onDrag: (rows: number) => void;
  onDone: (rows: number | undefined) => void;
}) {
  const { t } = useTranslation("editor");
  const drag = useRef<{ top: number; rows: number } | null>(null);
  const blockHeight = (handle: HTMLElement) =>
    handle.parentElement?.getBoundingClientRect().height ?? 0;

  return (
    <div
      role="separator"
      aria-orientation="horizontal"
      aria-label={t("widgets.height")}
      aria-valuenow={rows}
      aria-valuemin={minRows}
      title={t("widgets.heightHint")}
      tabIndex={0}
      className="absolute inset-x-0 -bottom-2 flex h-4 cursor-row-resize touch-none items-center justify-center opacity-0 transition-opacity focus-visible:opacity-100 group-hover/widget:opacity-100"
      onPointerDown={(event) => {
        event.preventDefault();
        event.currentTarget.setPointerCapture(event.pointerId);
        const block = event.currentTarget.parentElement?.getBoundingClientRect();
        if (block) drag.current = { top: block.top, rows: rowsFor(block.height, minRows) };
      }}
      onPointerMove={(event) => {
        if (!drag.current) return;
        drag.current.rows = rowsFor(event.clientY - drag.current.top, minRows);
        onDrag(drag.current.rows);
      }}
      onPointerUp={() => {
        if (drag.current) onDone(drag.current.rows);
        drag.current = null;
      }}
      onDoubleClick={() => onDone(undefined)}
      onKeyDown={(event) => {
        if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
        event.preventDefault();
        event.stopPropagation();
        const from = rows ?? rowsFor(blockHeight(event.currentTarget), minRows);
        onDone(Math.max(minRows, from + (event.key === "ArrowDown" ? 1 : -1)));
      }}
    >
      <span className="h-1 w-12 rounded-full bg-muted-foreground/40" />
    </div>
  );
}
