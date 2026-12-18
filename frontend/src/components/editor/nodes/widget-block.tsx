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
 *
 * While an export takes its picture, it draws a copy of itself off the page
 * for it (`lib/widgets/pictures`).
 *
 * A click on it, other than on one of its own buttons or links, selects it as
 * a click selects a picture: Enter then opens a paragraph below it, the arrow
 * keys move to the space before or after it, and Delete takes it away.
 */

import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { useLexicalEditable } from "@lexical/react/useLexicalEditable";
import { useLexicalNodeSelection } from "@lexical/react/useLexicalNodeSelection";
import { $getNodeByKey, CLICK_COMMAND, COMMAND_PRIORITY_LOW, type NodeKey } from "lexical";
import { type CSSProperties, type ReactNode, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useTranslation } from "react-i18next";

import {
  useEditorInitiative,
  useEditorSubject,
} from "@/components/editor/context/editor-initiative-context";
import { $isWidgetNode, type WidgetNode } from "@/components/editor/nodes/widget-node";
import { DashboardWidget, type WidgetView } from "@/components/tools/dashboards/DashboardWidget";
import { WidgetConfigDialog } from "@/components/tools/dashboards/WidgetConfigDialog";
import { useAuth } from "@/hooks/useAuth";
import { effectiveThemeColors } from "@/hooks/useColorTheme";
import { useWidgetCatalog } from "@/hooks/useDashboards";
import { DEFAULT_THEME } from "@/lib/themes";
import { catalogEntry, type PlacedWidget } from "@/lib/widgets/definition";
import {
  PICTURE_SETTLE_MS,
  PICTURE_WAIT_MS,
  scrolledPast,
  usePictureRequest,
  WIDGET_ID_ATTR,
} from "@/lib/widgets/pictures";
import { WIDGET_GAP, WIDGET_ROW_HEIGHT, widgetHeight } from "@/lib/widgets/size";
import { pressedOn } from "@/ui/editor/editor-ui/resizer";
import { cn } from "@/ui/lib/utils";
import { themeVariables, useFileTheme } from "@/ui/theme";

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
  const [isSelected, setSelected, clearSelection] = useLexicalNodeSelection(nodeKey);
  const blockRef = useRef<HTMLDivElement>(null);
  const entry = catalogEntry(catalog, widget.type);
  // While its edge is dragged, the rows it is being dragged to.
  const [dragged, setDragged] = useState<number | null>(null);
  const shown = dragged ?? rows;
  // Its chart or its table, which its picture draws too.
  const [view, setView] = useState<WidgetView>("scene");
  const picture = usePictureRequest(widget.id);
  // As tall as an editor made it or a dashboard has it; a long read left
  // alone as tall as what it holds.
  const height = cn("h-(--widget-height)", shown == null && "has-[[data-long-read]]:h-auto");
  const heightStyle = {
    "--widget-height": `${widgetHeight(shown ?? entry?.default_h)}px`,
  } as CSSProperties;

  const update = (apply: (node: WidgetNode) => void) =>
    editor.update(() => {
      const node = $getNodeByKey(nodeKey);
      if ($isWidgetNode(node)) apply(node);
    });
  const change = (patch: Partial<PlacedWidget>) =>
    update((node) => node.setWidget({ ...node.getWidget(), ...patch }));

  useEffect(() => {
    if (!editable) return;
    return editor.registerCommand<MouseEvent>(
      CLICK_COMMAND,
      (event) => {
        const target = event.target as Element;
        if (!pressedOn(event, blockRef.current) || target.closest?.("button, a, input")) {
          return false;
        }
        if (event.shiftKey) {
          setSelected(!isSelected);
        } else {
          clearSelection();
          setSelected(true);
        }
        return true;
      },
      COMMAND_PRIORITY_LOW
    );
  }, [editor, editable, isSelected, setSelected, clearSelection]);

  return (
    <div
      ref={blockRef}
      {...{ [WIDGET_ID_ATTR]: widget.id }}
      className={cn(
        "group/widget relative my-2 w-full rounded-lg",
        editable && isSelected && "ring-2 ring-primary ring-offset-2",
        height
      )}
      style={heightStyle}
    >
      <DashboardWidget
        widget={widget}
        binding={widget.binding}
        initiativeId={initiativeId}
        subject={subject}
        saved={!editable}
        canEdit={editable}
        movable={false}
        view={view}
        onViewChange={setView}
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
      {picture && (
        <WidgetPicture
          width={picture.width}
          onDrawn={picture.drawn}
          className={height}
          style={heightStyle}
        >
          <DashboardWidget
            widget={widget}
            binding={widget.binding}
            initiativeId={initiativeId}
            subject={subject}
            saved={!editable}
            canEdit={false}
            movable={false}
            view={view}
            bare
          />
        </WidgetPicture>
      )}
    </div>
  );
}

/**
 * The widget drawn for its picture, off the page: `width` wide, so its words
 * print the size of the page's, in the reader's colors as light mode draws
 * them, in the document's theme. Handed to `onDrawn` once it holds still (its
 * data in, its sandbox run, its charts grown in) with nothing left to scroll,
 * or when the longest wait is up.
 */
function WidgetPicture({
  width,
  onDrawn,
  className,
  style,
  children,
}: {
  width: number;
  onDrawn: (element: HTMLElement) => void;
  className: string;
  style: CSSProperties;
  children: ReactNode;
}) {
  const { user } = useAuth();
  const fileTheme = useFileTheme();
  const ref = useRef<HTMLDivElement>(null);
  // Grown by what still scrolls in it, so its picture shows all it holds.
  const [grown, setGrown] = useState<{ width: number; height: number }>();
  const palette: Record<string, string> = effectiveThemeColors(
    user?.color_theme ?? DEFAULT_THEME,
    "light"
  );
  // A preset's pale version is mixed where the page sets it, so it is mixed
  // again here, from the light presets.
  for (const name of Object.keys(palette)) {
    if (name.startsWith("--preset-") && !name.endsWith("-ink")) {
      palette[`${name}-soft`] = `color-mix(in oklab, var(${name}) 25%, var(--background))`;
    }
  }

  useEffect(() => {
    const element = ref.current;
    if (!element) return;
    let still: ReturnType<typeof setTimeout> | undefined;
    const stop = () => {
      observer.disconnect();
      clearTimeout(still);
      clearTimeout(longest);
    };
    const done = () => {
      stop();
      onDrawn(element);
    };
    const drawn = () => {
      const { across, down } = scrolledPast(element);
      // A pixel over is rounding, not more to show.
      if (across <= 1 && down <= 1) {
        done();
      } else {
        // The observer sees it grow, and it is waited on again.
        setGrown({
          width: element.offsetWidth + Math.max(0, across),
          height: element.offsetHeight + Math.max(0, down),
        });
      }
    };
    const wait = () => {
      clearTimeout(still);
      still = setTimeout(() => {
        if (!element.querySelector('[data-slot="skeleton"]')) drawn();
      }, PICTURE_SETTLE_MS);
    };
    const observer = new MutationObserver(wait);
    observer.observe(element, {
      subtree: true,
      childList: true,
      attributes: true,
      characterData: true,
    });
    const longest = setTimeout(done, PICTURE_WAIT_MS);
    wait();
    return stop;
  }, [onDrawn]);

  return createPortal(
    <div
      ref={ref}
      aria-hidden
      inert
      className={cn("light fixed top-0 text-foreground", className)}
      style={{
        ...style,
        ...palette,
        ...(fileTheme ? themeVariables(fileTheme) : {}),
        left: -2 * (grown?.width ?? width),
        width,
        ...grown,
      }}
    >
      {children}
    </div>,
    document.body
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
