import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { $dfsIterator, $insertNodeToNearestRoot } from "@lexical/utils";
import { $getNodeByKey, type NodeKey } from "lexical";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  useEditorInitiative,
  useEditorSubject,
} from "@/components/editor/context/editor-initiative-context";
import { $createWidgetNode, $isWidgetNode } from "@/components/editor/nodes/widget-node";
import { WidgetConfigDialog } from "@/components/tools/dashboards/WidgetConfigDialog";
import { WidgetPicker } from "@/components/tools/dashboards/WidgetPicker";
import { useWidgetCatalog } from "@/hooks/useDashboards";
import { toast } from "@/lib/mascotToast";
import {
  MAX_WIDGETS,
  newPlacedWidgetId,
  newWidget,
  type PlacedWidget,
} from "@/lib/widgets/definition";

/** The picker, then the widget it chose placed at the caret with its settings
 *  open. `onDone` once either is closed. */
export default function WidgetInsert({ onDone }: { onDone: () => void }) {
  const { t } = useTranslation("dashboards");
  const [editor] = useLexicalComposerContext();
  const initiativeId = useEditorInitiative();
  const subject = useEditorSubject() ?? undefined;
  const catalog = useWidgetCatalog().data;
  const [placed, setPlaced] = useState<{ key: NodeKey; widget: PlacedWidget } | null>(null);
  const adding = useRef(false);
  const [count] = useState(() =>
    editor
      .getEditorState()
      .read(() => [...$dfsIterator()].filter(({ node }) => $isWidgetNode(node)).length)
  );
  const full = count >= MAX_WIDGETS;

  useEffect(() => {
    if (!full) return;
    toast.info(t("canvas.widgetCap", { max: MAX_WIDGETS }));
    onDone();
  }, [full, onDone, t]);

  if (full) return null;

  if (placed) {
    return (
      <WidgetConfigDialog
        widget={placed.widget}
        catalog={catalog}
        initiativeId={initiativeId}
        subject={subject}
        open
        onOpenChange={(open) => !open && onDone()}
        onSave={(patch) =>
          editor.update(() => {
            const node = $getNodeByKey(placed.key);
            if ($isWidgetNode(node)) node.setWidget({ ...node.getWidget(), ...patch });
          })
        }
      />
    );
  }

  return (
    <WidgetPicker
      catalog={catalog}
      widgetCount={count}
      open
      onOpenChange={(open) => !open && !adding.current && onDone()}
      onAdd={(type, source, options) => {
        adding.current = true;
        const widget = newWidget(catalog, newPlacedWidgetId(), type, source, options);
        let key = "";
        editor.update(
          () => {
            const node = $createWidgetNode(widget);
            $insertNodeToNearestRoot(node);
            key = node.getKey();
          },
          { discrete: true }
        );
        setPlaced({ key, widget });
      }}
    />
  );
}
