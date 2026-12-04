/**
 * A widget node on the page: the dashboard's widget, drawn by the dashboard's
 * own code, the full width of the text at the height it takes on a dashboard;
 * a long read, such as a summary, as tall as what it holds instead, since a
 * page is read by scrolling it rather than the widget.
 *
 * Its editors read what they are writing, as the settings dialog's preview
 * does, since the room saves the document only every so often; everybody else
 * reads what the document saved, by the widget's id.
 */

import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { useLexicalEditable } from "@lexical/react/useLexicalEditable";
import { $getNodeByKey, type NodeKey } from "lexical";
import { type CSSProperties, useState } from "react";

import {
  useEditorInitiative,
  useEditorSubject,
} from "@/components/editor/context/editor-initiative-context";
import { $isWidgetNode } from "@/components/editor/nodes/widget-node";
import { DashboardWidget } from "@/components/tools/dashboards/DashboardWidget";
import { WidgetConfigDialog } from "@/components/tools/dashboards/WidgetConfigDialog";
import { useWidgetCatalog } from "@/hooks/useDashboards";
import { catalogEntry, type PlacedWidget } from "@/lib/widgets/definition";
import { WIDGET_ID_ATTR } from "@/lib/widgets/pictures";
import { widgetHeight } from "@/lib/widgets/size";

export interface WidgetBlockProps {
  widget: PlacedWidget;
  nodeKey: NodeKey;
}

export default function WidgetBlock({ widget, nodeKey }: WidgetBlockProps) {
  const [editor] = useLexicalComposerContext();
  const editable = useLexicalEditable();
  const initiativeId = useEditorInitiative();
  const subject = useEditorSubject() ?? undefined;
  const catalog = useWidgetCatalog().data;
  const [configuring, setConfiguring] = useState(false);

  const change = (patch: Partial<PlacedWidget>) =>
    editor.update(() => {
      const node = $getNodeByKey(nodeKey);
      if ($isWidgetNode(node)) node.setWidget({ ...node.getWidget(), ...patch });
    });

  return (
    <div
      {...{ [WIDGET_ID_ATTR]: widget.id }}
      className="my-2 h-(--widget-height) w-full has-[[data-long-read]]:h-auto"
      style={
        {
          "--widget-height": `${widgetHeight(catalogEntry(catalog, widget.type)?.default_h)}px`,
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
