/**
 * One item on the page of the row it sits under, as a list of them draws it:
 * a card in its tint colour, edge to edge, with what Initiative gives every
 * item's card there, a handle that drags it and a menu of what can be done
 * with it, and any counter it shows drawn large between large buttons that
 * step it.
 */

import { useSortable } from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { Link } from "@tanstack/react-router";
import {
  Copy,
  GripVertical,
  Maximize2,
  Minus,
  MoreVertical,
  Pencil,
  Plus,
  Trash2,
} from "lucide-react";
import { createContext, type ReactNode, useContext } from "react";
import { useTranslation } from "react-i18next";

import {
  type CounterLook,
  MetadataType,
  type PropertySummary,
} from "@/api/generated/initiativeAPI.schemas";
import { useDuplicatePluginToolRow } from "@/hooks/usePluginToolRows";
import { toast } from "@/lib/mascotToast";
import type { ToolRow, ToolTable } from "@/lib/toolPlugins";
import { toolText } from "@/lib/toolPlugins";
import { Button } from "@/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/ui/dropdown-menu";
import type { FieldDef } from "@/ui/layouts/fields";
import {
  type LayoutContext,
  type LayoutNode,
  LayoutTree,
  type Parts,
  renderField,
  tinted,
} from "@/ui/layouts/tree";
import { colorHex, colorInk } from "@/ui/lib/colors";
import { cn } from "@/ui/lib/utils";
import { CounterView } from "@/ui/properties/CounterView";
import { useSteppedCount } from "@/ui/properties/PropertyValueCell";

import { ActionIcon, useDeclaredActions } from "./RowActions";

/** How a list lays its items' cards out: one under another, or as tiles. */
export type CardShape = "rows" | "grid";

/** What one card's parts share: its shape and its words' colour, how a
 *  counter's typed count is saved, and Initiative's handle and menu, which
 *  the first counter it shows (`at`) puts beside its buttons in a row. */
type CardChrome = {
  shape: CardShape;
  fg: string;
  light: boolean;
  grip: ReactNode;
  menu: ReactNode;
  at: string | null;
  setCount: (key: string, count: number) => void;
};

const Chrome = createContext<CardChrome | null>(null);

/** A counter on a card, as the built-in tool drew one: large, typed into in
 *  place, between buttons tinted against the card's colour. A step shows at
 *  once; a reader steps nothing. */
const LargeCounter = ({
  row,
  field,
  summary,
  view,
}: {
  row: ToolRow;
  field: FieldDef<ToolRow>;
  summary: PropertySummary;
  view: LayoutContext<ToolRow>;
}) => {
  const { t } = useTranslation("properties");
  const chrome = useContext(Chrome) as CardChrome;
  const onStep = view.env.stepCounter?.(row, summary) ?? null;
  const { count, settings, step } = useSteppedCount(summary, onStep ?? (() => Promise.resolve([])));
  const grid = chrome.shape === "grid";
  const stepButton = (up: boolean) => (
    <Button
      type="button"
      variant="ghost"
      size="icon"
      onClick={() => step(up)}
      disabled={
        !onStep ||
        (up
          ? settings.max !== null && count >= settings.max
          : settings.min !== null && count <= settings.min)
      }
      aria-label={t(up ? "input.stepUp" : "input.stepDown", { name: row.name })}
      // `touch-manipulation` lets a press that moves a little still click.
      className={cn(
        grid ? "h-10 w-10" : "h-11 w-11",
        "touch-manipulation rounded-md text-current shadow-sm",
        chrome.light
          ? "bg-black/25 hover:bg-black/35 active:bg-black/45"
          : "bg-white/25 hover:bg-white/35 active:bg-white/45"
      )}
      style={{ color: chrome.fg }}
    >
      {up ? <Plus className="h-5 w-5" /> : <Minus className="h-5 w-5" />}
    </Button>
  );
  const drawn = (
    <CounterView
      counter={{
        count: String(count),
        step: String(settings.step),
        min: settings.min === null ? null : String(settings.min),
        max: settings.max === null ? null : String(settings.max),
        look: (field.displayOf?.(row) ?? field.display ?? settings.look) as CounterLook,
      }}
      name={row.name}
      disabled={!onStep}
      textColor={chrome.fg}
      onCommit={(typed) => {
        const typedCount = Number(typed);
        if (summary.key && Number.isFinite(typedCount)) chrome.setCount(summary.key, typedCount);
      }}
      size={grid ? "xl" : "lg"}
    />
  );
  // The handle and the menu go beside the first counter's buttons in a row,
  // in the corners above it in a tile.
  const beside = !grid && chrome.at === field.id;
  return grid ? (
    <>
      <div className="flex min-h-0 w-full flex-1 items-center justify-center">{drawn}</div>
      <div className="mt-1 flex w-full items-center justify-between gap-2">
        {stepButton(false)}
        {stepButton(true)}
      </div>
    </>
  ) : (
    <div className="flex w-full items-center gap-2 sm:gap-3">
      {beside ? chrome.grip : null}
      {stepButton(false)}
      <div className="flex min-w-0 flex-1 justify-center">{drawn}</div>
      {stepButton(true)}
      {beside ? chrome.menu : null}
    </div>
  );
};

/** The parts an item's card draws its own way: its name, a link to its page
 *  in the card's words, and a counter large. Every other part is the kit's. */
export const ITEM_CARD_PARTS: Parts<ToolRow> = {
  field: (node, row, view) => {
    const field = view.fields.get(String(node.props?.field));
    if (!field) return null;
    const value = field.value(row);
    if (field.id === "name") {
      return <ItemName row={row} href={view.env.itemHref(row)} />;
    }
    const summary = value as PropertySummary | null;
    return summary?.type === MetadataType.counter ? (
      <LargeCounter row={row} field={field} summary={summary} view={view} />
    ) : (
      renderField(field, value, row, view)
    );
  },
};

const ItemName = ({ row, href }: { row: ToolRow; href: string }) => {
  const { shape } = useContext(Chrome) as CardChrome;
  return (
    <Link
      to={href}
      draggable={false}
      title={row.name}
      className={cn(
        "block max-w-full font-semibold underline-offset-4 hover:underline",
        shape === "grid" ? "line-clamp-1 px-1 text-sm leading-tight" : "truncate text-base"
      )}
    >
      {row.name}
    </Link>
  );
};

/** One item's card: in its tint, or the card's own colours, with its handle,
 *  which drags it while `canMove`, and its `menu`. `counterAt` names the
 *  first counter it shows, which takes the handle and the menu beside it in
 *  a row; a card with none holds them at its ends. */
export const ItemCard = ({
  row,
  shape,
  node,
  view,
  tint,
  canMove,
  counterAt,
  menu,
  setCount,
}: {
  row: ToolRow;
  shape: CardShape;
  node: LayoutNode;
  view: LayoutContext<ToolRow>;
  tint: string | undefined;
  canMove: boolean;
  counterAt: string | null;
  /** Its menu, drawn in the card's words' colour. */
  menu: (fg: string, light: boolean) => ReactNode;
  setCount: CardChrome["setCount"];
}) => {
  const { t } = useTranslation("plugins");
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({
    id: String(row.id),
    disabled: !canMove,
  });
  const colors = tinted(tint);
  const fg = colors.color;
  // A tinted card is light where its words are not white.
  const light = Boolean(tint) && colorInk(colorHex(tint))?.toUpperCase() !== "#FFFFFF";
  const drawnMenu = menu(fg, light);
  const grip = (
    <button
      type="button"
      className={cn(
        "shrink-0 cursor-grab touch-none rounded p-1 opacity-50 transition disabled:cursor-not-allowed disabled:opacity-25",
        light ? "hover:bg-black/10" : "hover:bg-white/10"
      )}
      disabled={!canMove}
      aria-label={t("tool.item.dragToReorder")}
      {...attributes}
      {...listeners}
    >
      <GripVertical className="h-4 w-4" />
    </button>
  );
  const style = { transform: CSS.Transform.toString(transform), transition, ...colors };
  const frame = "overflow-hidden rounded-lg border border-black/10 shadow-sm dark:border-white/10";
  const body = <LayoutTree node={node} item={row} view={view} />;
  const drawn =
    shape === "grid" ? (
      <div
        ref={setNodeRef}
        style={style}
        // A tile stands square once there is room; on a phone, two to a
        // line, it grows from a floor instead, so it never spills into the
        // tile below.
        className={cn(
          "relative flex min-h-45 flex-col px-3 pt-2 pb-3 sm:aspect-square",
          frame,
          isDragging && "opacity-70"
        )}
      >
        <div className="absolute inset-x-2 top-1 -mx-1 flex items-center justify-between">
          {grip}
          {drawnMenu}
        </div>
        <div className="flex min-h-0 flex-1 flex-col items-center justify-center gap-1 pt-5">
          {body}
        </div>
      </div>
    ) : counterAt ? (
      <div
        ref={setNodeRef}
        style={style}
        className={cn("flex flex-col gap-2 p-3", frame, isDragging && "opacity-70")}
      >
        {body}
      </div>
    ) : (
      <div
        ref={setNodeRef}
        style={style}
        className={cn("flex items-center gap-2 p-3 sm:gap-3", frame, isDragging && "opacity-70")}
      >
        {grip}
        <div className="flex min-w-0 flex-1 flex-col gap-2">{body}</div>
        {drawnMenu}
      </div>
    );
  return (
    <Chrome.Provider value={{ shape, fg, light, grip, menu: drawnMenu, at: counterAt, setCount }}>
      {drawn}
    </Chrome.Provider>
  );
};

/** What can be done with an item from its card: open its counter full
 *  screen, run its table's actions, edit it, duplicate it or remove it, each
 *  as its `can` allows. */
export const ItemMenu = ({
  table,
  row,
  fg,
  light,
  language,
  onFullScreen,
  onEdit,
  onRemove,
}: {
  table: ToolTable;
  row: ToolRow;
  fg: string;
  light: boolean;
  language: string;
  /** Where the card shows a counter. */
  onFullScreen?: () => void;
  onEdit: () => void;
  /** Where the item is this page's own: another page's is copied and removed
   *  there. */
  onRemove?: () => void;
}) => {
  const { t } = useTranslation(["plugins", "common"]);
  const declared = useDeclaredActions(table, row, language);
  const duplicate = useDuplicatePluginToolRow(table.kind, {
    onSuccess: () => toast.success(t("common:subToolDuplicate.done")),
  });
  const name = toolText(table.name, language);
  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            aria-label={t("tool.item.more")}
            className={cn(
              "h-7 w-7 opacity-70 hover:opacity-100",
              light
                ? "hover:bg-black/15 focus-visible:bg-black/15"
                : "hover:bg-white/15 focus-visible:bg-white/15"
            )}
            style={{ color: fg }}
          >
            <MoreVertical className="h-4 w-4" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end">
          {onFullScreen ? (
            <DropdownMenuItem onSelect={onFullScreen}>
              <Maximize2 className="h-4 w-4" />
              {t("tool.item.fullScreen")}
            </DropdownMenuItem>
          ) : null}
          {declared.actions.map((action) => (
            <DropdownMenuItem
              key={action.id}
              disabled={declared.pending}
              onSelect={() => declared.start(action)}
            >
              <ActionIcon action={action} />
              {toolText(action.name, language)}
            </DropdownMenuItem>
          ))}
          <DropdownMenuItem onSelect={onEdit} disabled={!row.can.edit}>
            <Pencil className="h-4 w-4" />
            {t("tool.item.edit", { name })}
          </DropdownMenuItem>
          {onRemove ? (
            <>
              <DropdownMenuItem
                onSelect={() => duplicate.mutate(row.id)}
                disabled={!row.can.contribute || duplicate.isPending}
              >
                <Copy className="h-4 w-4" />
                {t("common:subToolDuplicate.action")}
              </DropdownMenuItem>
              <DropdownMenuItem
                onSelect={onRemove}
                disabled={!row.can.contribute}
                className="text-destructive"
              >
                <Trash2 className="h-4 w-4" />
                {t("tool.item.remove", { name })}
              </DropdownMenuItem>
            </>
          ) : null}
        </DropdownMenuContent>
      </DropdownMenu>
      {declared.dialog}
    </>
  );
};
