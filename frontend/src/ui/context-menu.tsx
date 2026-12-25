import * as ContextMenuPrimitive from "@radix-ui/react-context-menu";
import * as React from "react";

import { InContextMenu } from "@/ui/dropdown-menu";
import { host } from "@/ui/host";
import { usePortalContainer } from "@/ui/lib/portalContainer";
import { useCollisionPadding } from "@/ui/lib/titleBar";
import { cn } from "@/ui/lib/utils";

/** Closes the open menu, for its trigger. */
const CloseMenu = React.createContext<() => void>(() => {});

/**
 * A right-click menu, which a long press opens on a touch screen and the
 * keyboard's menu key on whatever has focus. Its content takes the dropdown's
 * parts (`DropdownMenuItem`, `DropdownMenuSub`…), which draw whichever menu
 * they sit in, so an item's ⋯ content opens here unchanged.
 */
const ContextMenu = ({ open, onOpenChange, ...props }: ContextMenuPrimitive.ContextMenuProps) => {
  const [opened, setOpened] = React.useState(false);
  const shown = open ?? opened;
  const change = (next: boolean) => {
    if (next) host.haptic?.();
    setOpened(next);
    onOpenChange?.(next);
  };
  return (
    <CloseMenu.Provider value={() => shown && change(false)}>
      <ContextMenuPrimitive.Root open={shown} onOpenChange={change} {...props} />
    </CloseMenu.Provider>
  );
};

/**
 * What a right click opens the menu on. On a touch screen a long press opens
 * it, so holding a row doesn't also start selecting its text.
 */
const ContextMenuTrigger = React.forwardRef<
  React.ElementRef<typeof ContextMenuPrimitive.Trigger>,
  React.ComponentPropsWithoutRef<typeof ContextMenuPrimitive.Trigger>
>(({ className, onTouchMove, ...props }, ref) => {
  const close = React.useContext(CloseMenu);
  return (
    <ContextMenuPrimitive.Trigger
      ref={ref}
      className={cn("pointer-coarse:select-none", className)}
      // A board or a sortable list starts its drag on a shorter hold, which
      // stops the touch scrolling: once the finger moves, the menu the hold
      // went on to open gives way to the drag.
      onTouchMove={(event) => {
        onTouchMove?.(event);
        if (event.defaultPrevented) close();
      }}
      {...props}
    />
  );
});
ContextMenuTrigger.displayName = ContextMenuPrimitive.Trigger.displayName;

const ContextMenuContent = React.forwardRef<
  React.ElementRef<typeof ContextMenuPrimitive.Content>,
  React.ComponentPropsWithoutRef<typeof ContextMenuPrimitive.Content>
>(({ className, collisionPadding, children, ...props }, ref) => (
  <ContextMenuPrimitive.Portal container={usePortalContainer()}>
    <ContextMenuPrimitive.Content
      ref={ref}
      collisionPadding={useCollisionPadding(collisionPadding)}
      className={cn(
        "data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0 data-[state=closed]:zoom-out-95 data-[state=open]:zoom-in-95 data-[side=bottom]:slide-in-from-top-2 data-[side=left]:slide-in-from-right-2 data-[side=right]:slide-in-from-left-2 data-[side=top]:slide-in-from-bottom-2 z-50 max-h-(--radix-context-menu-content-available-height) min-w-[8rem] origin-(--radix-context-menu-content-transform-origin) overflow-y-auto overflow-x-hidden rounded-md border bg-popover p-1 text-popover-foreground shadow-md data-[state=closed]:animate-out data-[state=open]:animate-in",
        className
      )}
      {...props}
    >
      <InContextMenu.Provider value>{children}</InContextMenu.Provider>
    </ContextMenuPrimitive.Content>
  </ContextMenuPrimitive.Portal>
));
ContextMenuContent.displayName = ContextMenuPrimitive.Content.displayName;

/** A right click in a field keeps the platform's own menu: Cut, Copy, Paste. */
const FIELD = "input, textarea, select, [contenteditable='true']";

const itemKey = (target: Element) =>
  target.closest<HTMLElement>("[data-menu-item]")?.dataset.menuItem ?? null;

/** Opened on the space between the items rather than on one of them. */
const EMPTY_SPACE = Symbol("empty space");

/**
 * One right-click menu for everything in a list, a table or a board. Each
 * item carries `data-menu-item` with its key, and `menu` draws the menu of
 * the one opened on: a long list mounts no menu and runs no item's hooks
 * until somebody opens one. What `menu` drew stays mounted until another
 * item's menu opens, so a dialog its entry opened outlives the menu closing.
 * Off an item, or on one `menu` draws nothing for, `emptySpace` shows, the
 * platform's own menu without one; in a field, the platform's own always.
 */
const ContextMenuArea = ({
  menu,
  emptySpace,
  children,
}: {
  menu: (key: string) => React.ReactNode;
  /** The list's own menu, for the space between its items. */
  emptySpace?: React.ReactNode;
  children: React.ReactElement;
}) => {
  const hit = React.useRef<string | typeof EMPTY_SPACE | null>(null);
  const [opened, setOpened] = React.useState<string | typeof EMPTY_SPACE | null>(null);
  // What a click on the event's target opens; null leaves it to the platform.
  // A dialog portalled out of the list is no part of it, and an item with no
  // menu is as the space around it: an open menu with nothing drawn would
  // stay open, and no later right click would reach it.
  const hitOf = ({ target, currentTarget }: React.SyntheticEvent) => {
    const element = target as Element;
    if (!currentTarget.contains(element)) return null;
    const key = itemKey(element);
    if (key !== null && menu(key) != null) return key;
    return emptySpace ? EMPTY_SPACE : null;
  };
  return (
    <ContextMenu
      onOpenChange={(open) => {
        if (open) setOpened(hit.current);
      }}
    >
      <ContextMenuTrigger
        asChild
        // Ahead of the trigger's own handler, which never hears of a click
        // it should leave alone.
        onContextMenuCapture={(event) => {
          hit.current = (event.target as Element).closest(FIELD) ? null : hitOf(event);
          if (hit.current === null) event.stopPropagation();
        }}
        // A long press is timed from the touch down; off an item, and off the
        // empty space where that has no menu, it isn't.
        onPointerDown={(event) => {
          if (event.pointerType === "mouse") return;
          hit.current = hitOf(event);
          if (hit.current === null) event.preventDefault();
        }}
      >
        {children}
      </ContextMenuTrigger>
      {opened === EMPTY_SPACE ? (
        emptySpace
      ) : opened === null ? null : (
        <React.Fragment key={opened}>{menu(opened)}</React.Fragment>
      )}
    </ContextMenu>
  );
};

export { ContextMenu, ContextMenuArea, ContextMenuContent, ContextMenuTrigger };
