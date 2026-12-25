import * as ContextMenuPrimitive from "@radix-ui/react-context-menu";
import * as React from "react";

import { InContextMenu } from "@/ui/dropdown-menu";
import { host } from "@/ui/host";
import { usePortalContainer } from "@/ui/lib/portalContainer";
import { useCollisionPadding } from "@/ui/lib/titleBar";
import { cn } from "@/ui/lib/utils";

/**
 * A right-click menu, which a long press opens on a touch screen and the
 * keyboard's menu key on whatever has focus. Its content takes the dropdown's
 * parts (`DropdownMenuItem`, `DropdownMenuSub`…), which draw whichever menu
 * they sit in, so an item's ⋯ content opens here unchanged.
 */
const ContextMenu = ({ onOpenChange, ...props }: ContextMenuPrimitive.ContextMenuProps) => (
  <ContextMenuPrimitive.Root
    onOpenChange={(open) => {
      if (open) host.haptic?.();
      onOpenChange?.(open);
    }}
    {...props}
  />
);

/**
 * What a right click opens the menu on. On a touch screen a long press opens
 * it, so holding a row doesn't also start selecting its text.
 */
const ContextMenuTrigger = React.forwardRef<
  React.ElementRef<typeof ContextMenuPrimitive.Trigger>,
  React.ComponentPropsWithoutRef<typeof ContextMenuPrimitive.Trigger>
>(({ className, ...props }, ref) => (
  <ContextMenuPrimitive.Trigger
    ref={ref}
    className={cn("pointer-coarse:select-none", className)}
    {...props}
  />
));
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

const itemKey = (target: EventTarget) =>
  (target as Element).closest<HTMLElement>("[data-menu-item]")?.dataset.menuItem ?? null;

/**
 * One right-click menu for everything in a list, a table or a board. Each
 * item carries `data-menu-item` with its key, and `menu` draws the menu of
 * the one opened on: a long list mounts no menu and runs no item's hooks
 * until somebody opens one. What `menu` drew stays mounted until another
 * item's menu opens, so a dialog its entry opened outlives the menu closing.
 * Off an item, and in a field, the platform's own menu shows.
 */
const ContextMenuArea = ({
  menu,
  children,
}: {
  menu: (key: string) => React.ReactNode;
  children: React.ReactElement;
}) => {
  const hit = React.useRef<string | null>(null);
  const [opened, setOpened] = React.useState<string | null>(null);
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
          hit.current = (event.target as Element).closest(FIELD) ? null : itemKey(event.target);
          if (hit.current === null) event.stopPropagation();
        }}
        // A long press is timed from the touch down; off an item it isn't.
        onPointerDown={(event) => {
          if (event.pointerType === "mouse") return;
          hit.current = itemKey(event.target);
          if (hit.current === null) event.preventDefault();
        }}
      >
        {children}
      </ContextMenuTrigger>
      {opened === null ? null : <React.Fragment key={opened}>{menu(opened)}</React.Fragment>}
    </ContextMenu>
  );
};

export { ContextMenu, ContextMenuArea, ContextMenuContent, ContextMenuTrigger };
