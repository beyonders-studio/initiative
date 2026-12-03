/**
 * The frame every home widget draws in: a card with a title row and a body that
 * scrolls inside the tile.
 *
 * On a wide screen a tile is the size its grid cell says, so a long list
 * scrolls within it rather than pushing the page. Stacked on a narrow screen a
 * tile has no fixed height and the body simply grows, and a chevron before the
 * title folds it away.
 */

import { Link } from "@tanstack/react-router";
import { ChevronDown, type LucideIcon } from "lucide-react";
import { createContext, type ReactNode, useContext, useId } from "react";

import { Button } from "@/ui/button";
import { Card } from "@/ui/card";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/ui/collapsible";
import { cn } from "@/ui/lib/utils";

/** Controls Home puts at the end of a widget's title row, after its own: the
 *  pop-out button, in the desktop app. */
export const HomeTileActions = createContext<ReactNode>(null);

export interface HomeTileFoldState {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

/** Whether the tile is folded, in the narrow stack; `null` on the grid and in a
 *  pop-out, where the tile's size is set for it and nothing folds. */
export const HomeTileFold = createContext<HomeTileFoldState | null>(null);

/** The chevron that folds a tile, named by the tile's title. Goes inside the
 *  tile's `Collapsible`. */
export const HomeTileFoldButton = ({ open, titleId }: { open: boolean; titleId: string }) => (
  <CollapsibleTrigger asChild>
    <Button
      variant="ghost"
      size="sm"
      className="-ml-2 size-8 shrink-0 p-0"
      aria-labelledby={titleId}
    >
      <ChevronDown
        className={cn("size-4 transition-transform", !open && "-rotate-90")}
        aria-hidden="true"
      />
    </Button>
  </CollapsibleTrigger>
);

export interface HomeWidgetCardProps {
  icon: LucideIcon;
  title: ReactNode;
  /** Where the title goes when there is a full page for what the widget shows. */
  to?: string;
  search?: Record<string, string>;
  /** Controls on the right of the title row. */
  actions?: ReactNode;
  children: ReactNode;
  /** For a body that lays itself out edge to edge (a table, a calendar). */
  bodyClassName?: string;
}

export const HomeWidgetCard = ({
  icon: Icon,
  title,
  to,
  search,
  actions,
  children,
  bodyClassName,
}: HomeWidgetCardProps) => {
  const tileActions = useContext(HomeTileActions);
  const fold = useContext(HomeTileFold);
  const open = fold?.open ?? true;
  const titleId = useId();
  return (
    <Collapsible asChild open={open} onOpenChange={fold?.onOpenChange}>
      <Card className="flex h-full min-h-0 flex-col overflow-hidden">
        <div
          className={cn(
            "flex min-h-12 flex-wrap items-center justify-between gap-2 px-4 py-2",
            open && "border-b"
          )}
        >
          <div className="flex min-w-0 items-center">
            {fold ? <HomeTileFoldButton open={open} titleId={titleId} /> : null}
            <h2 id={titleId} className="flex min-w-0 items-center gap-2 font-semibold text-base">
              <Icon className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
              {to ? (
                <Link to={to} search={search} className="truncate hover:underline">
                  {title}
                </Link>
              ) : (
                <span className="truncate">{title}</span>
              )}
            </h2>
          </div>
          {actions || tileActions ? (
            <div className="flex shrink-0 items-center gap-1">
              {actions}
              {tileActions}
            </div>
          ) : null}
        </div>
        <CollapsibleContent className={cn("min-h-0 flex-1 overflow-auto p-4", bodyClassName)}>
          {children}
        </CollapsibleContent>
      </Card>
    </Collapsible>
  );
};

/** A centred line for a widget with nothing to show yet, and what to do about it. */
export const HomeWidgetNotice = ({
  icon: Icon,
  children,
  action,
}: {
  icon?: LucideIcon;
  children: ReactNode;
  /** The one thing to do about it. */
  action?: ReactNode;
}) => (
  <div className="flex h-full min-h-24 flex-col items-center justify-center gap-3 text-center text-muted-foreground text-sm">
    {Icon ? <Icon className="size-6 opacity-50" aria-hidden="true" /> : null}
    <span className="max-w-sm">{children}</span>
    {action}
  </div>
);
