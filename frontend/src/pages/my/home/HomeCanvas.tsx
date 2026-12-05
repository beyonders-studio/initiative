/**
 * The home page's canvas: the reader's widgets, where they put them.
 *
 * It is the dashboards' canvas (`WidgetCanvas`). Narrow, each widget is as tall
 * as it needs, and customizing moves them up and down instead of dragging.
 * Either way the reader can fold a widget down to its title row.
 *
 * While customizing, a widget's own content is inert — a tile full of
 * checkboxes and links is not a drag surface anyone could use otherwise.
 */

import { Capacitor } from "@capacitor/core";
import { ArrowDown, ArrowUp, GripVertical, PictureInPicture2, Settings2, X } from "lucide-react";
import type { ReactNode } from "react";
import type { Layout } from "react-grid-layout";
import { useTranslation } from "react-i18next";

import { WidgetCanvas } from "@/components/canvas/WidgetCanvas";
import { HomeTileActions, HomeTileFold } from "@/components/home/HomeWidgetCard";
import { WidgetBoundary } from "@/components/home/WidgetBoundary";
import { HOME_WIDGETS } from "@/components/home/widgets";
import type { HomeLayout, HomeWidget, HomeWidgetOptions } from "@/lib/home/layout";
import { HOME_WIDGET_SIZES } from "@/lib/home/widgetTypes";
import { Button } from "@/ui/button";
import { cn } from "@/ui/lib/utils";

export interface HomeCanvasProps {
  layout: HomeLayout;
  editing: boolean;
  /** The grid settled somewhere new: every widget's position, by id. */
  onArrange: (placed: Layout) => void;
  onMove: (id: string, step: -1 | 1) => void;
  onRemove: (id: string) => void;
  onConfigure: (id: string) => void;
  /** Open the widget in a window of its own, in the desktop app. */
  onPopOut: (id: string) => void;
  onOptionsChange: (id: string, options: HomeWidgetOptions) => void;
}

export function HomeCanvas({
  layout,
  editing,
  onArrange,
  onMove,
  onRemove,
  onConfigure,
  onPopOut,
  onOptionsChange,
}: HomeCanvasProps) {
  return (
    <WidgetCanvas
      widgets={layout.widgets}
      arranging={editing}
      minimum={(widget) => HOME_WIDGET_SIZES[widget.type]}
      folded={(widget) => widget.options?.collapsed === true}
      onArrange={onArrange}
      renderWidget={(widget, stacked) => (
        <HomeTile
          widget={widget}
          editing={editing}
          stacked={Boolean(stacked)}
          onMoveUp={stacked && !stacked.first ? () => onMove(widget.id, -1) : undefined}
          onMoveDown={stacked && !stacked.last ? () => onMove(widget.id, 1) : undefined}
          onRemove={() => onRemove(widget.id)}
          onConfigure={() => onConfigure(widget.id)}
          onPopOut={() => onPopOut(widget.id)}
          onOptionsChange={(options) => onOptionsChange(widget.id, options)}
        />
      )}
    />
  );
}

interface HomeTileProps {
  widget: HomeWidget;
  editing: boolean;
  /** In the narrow stack, where it is as tall as its content. */
  stacked?: boolean;
  onMoveUp?: () => void;
  onMoveDown?: () => void;
  onRemove: () => void;
  onConfigure: () => void;
  onPopOut: () => void;
  onOptionsChange: (options: HomeWidgetOptions) => void;
}

const EMPTY_OPTIONS: HomeWidgetOptions = {};

function HomeTile({
  widget,
  editing,
  stacked = false,
  onMoveUp,
  onMoveDown,
  onRemove,
  onConfigure,
  onPopOut,
  onOptionsChange,
}: HomeTileProps) {
  const { t } = useTranslation("home");
  const definition = HOME_WIDGETS[widget.type];
  const { Component: Widget } = definition;
  const title = t(`widgets.${widget.type}.title`);
  const options = widget.options ?? EMPTY_OPTIONS;

  // The layout keeps a tile folded the way the reader left it. Arranging the
  // grid shows it at full size, the size being given to it.
  const fold =
    stacked || !editing
      ? {
          open: options.collapsed !== true,
          onOpenChange: (open: boolean) => {
            const { collapsed: _was, ...rest } = options;
            onOptionsChange(open ? rest : { ...rest, collapsed: true });
          },
        }
      : null;

  const actions = (
    <>
      {stacked ? (
        <>
          <TileButton
            label={t("tile.moveUp", { title })}
            onClick={onMoveUp}
            icon={<ArrowUp className="size-4" />}
          />
          <TileButton
            label={t("tile.moveDown", { title })}
            onClick={onMoveDown}
            icon={<ArrowDown className="size-4" />}
          />
        </>
      ) : null}
      {definition.Settings ? (
        <TileButton
          label={t("tile.settings", { title })}
          onClick={onConfigure}
          icon={<Settings2 className="size-4" />}
        />
      ) : null}
      <TileButton
        label={t("tile.remove", { title })}
        onClick={onRemove}
        icon={<X className="size-4" />}
      />
    </>
  );

  // In the desktop app the widget's own title row carries a pop-out button,
  // shown while the tile is hovered or the button has focus.
  const popOutButton =
    Capacitor.getPlatform() === "electron" && !editing ? (
      <span className="opacity-0 focus-within:opacity-100 group-hover/tile:opacity-100">
        <TileButton
          label={t("tile.popOut", { title })}
          onClick={onPopOut}
          icon={<PictureInPicture2 className="size-4" />}
        />
      </span>
    ) : null;

  // The widget sits in the same place in the tree whether or not the page is
  // being customized, so toggling never remounts it (or refetches it).
  return (
    <div
      className={cn(
        "group/tile relative",
        !stacked && "h-full",
        stacked && editing && "space-y-2 rounded-xl border-2 border-primary/50 border-dashed p-2"
      )}
    >
      {/* Stacked, the controls get a row of their own above the widget: a
          narrow tile has no spare corner to float them in without covering
          the widget's own title and controls. */}
      {stacked && editing ? (
        <div className="flex items-center justify-between gap-2">
          <span className="min-w-0 truncate px-1 font-medium text-sm">{title}</span>
          <div className="flex shrink-0 items-center gap-1">{actions}</div>
        </div>
      ) : null}

      <div
        inert={editing}
        className={cn(!stacked && "h-full", editing && "pointer-events-none select-none")}
      >
        <WidgetBoundary title={title}>
          <HomeTileActions value={popOutButton}>
            <HomeTileFold value={fold}>
              <Widget
                widget={widget}
                options={options}
                onOptionsChange={onOptionsChange}
                stacked={stacked}
                onConfigure={onConfigure}
                onRemove={onRemove}
              />
            </HomeTileFold>
          </HomeTileActions>
        </WidgetBoundary>
      </div>

      {!stacked && editing ? (
        <div
          data-canvas-handle=""
          className="absolute inset-0 flex cursor-move items-start justify-between gap-2 rounded-xl border-2 border-primary/50 border-dashed p-2"
        >
          <span className="flex min-w-0 items-center gap-1.5 rounded-md bg-background px-2 py-1 font-medium text-sm shadow-sm">
            <GripVertical className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
            <span className="truncate">{title}</span>
          </span>
          {/* Buttons are not drag handles: a press on one is a click. */}
          <div
            data-canvas-cancel=""
            className="flex shrink-0 items-center gap-1 rounded-md bg-background p-0.5 shadow-sm"
          >
            {actions}
          </div>
        </div>
      ) : null}
    </div>
  );
}

function TileButton({
  label,
  icon,
  onClick,
}: {
  label: string;
  icon: ReactNode;
  onClick?: () => void;
}) {
  return (
    <Button
      type="button"
      variant="ghost"
      size="icon"
      className="size-8"
      aria-label={label}
      title={label}
      disabled={!onClick}
      onClick={onClick}
    >
      {icon}
    </Button>
  );
}
