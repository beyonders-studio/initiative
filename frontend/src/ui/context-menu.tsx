import * as ContextMenuPrimitive from "@radix-ui/react-context-menu";
import * as React from "react";

import { InContextMenu } from "@/ui/dropdown-menu";
import { host } from "@/ui/host";
import { usePortalContainer } from "@/ui/lib/portalContainer";
import { useCollisionPadding } from "@/ui/lib/titleBar";
import { cn } from "@/ui/lib/utils";

/** Closes the open menu, for its trigger. */
const CloseMenu = React.createContext<() => void>(() => {});

/** Set by the trigger as a right click or a touch lands: whether it landed
 *  on what keeps the platform's own menu. */
const Refused = React.createContext<React.MutableRefObject<boolean>>({ current: false });

/** What keeps the platform's own menu: a field, with its Cut, Copy and
 *  Paste, and a link or a picture in text somebody wrote (`data-written`),
 *  whose menu copies its address or the picture. */
const PLATFORM =
  "input, textarea, select, [contenteditable='true'], [data-written] a[href], [data-written] img";

/** Another menu's trigger, which takes what lands on it. */
const TRIGGER = "[data-menu-trigger]:not([data-disabled])";

/** Whether a right click or a touch on `target` keeps the platform's own
 *  menu rather than `trigger`'s: in a field, on a written link or picture, on
 *  selected text, whose Copy is the selection's, and on what a portal drew
 *  that opens no menu of its own, such as a comment's reaction picker, whose
 *  events React hands to the comment around it. */
const keepsPlatformMenu = (target: Element, trigger: Element) => {
  // A written link with a menu of its own, such as a mention, opens that.
  const platform = target.closest(PLATFORM);
  if (platform && !platform.matches(TRIGGER)) return true;
  const selection = window.getSelection();
  if (selection && !selection.isCollapsed) {
    for (let i = 0; i < selection.rangeCount; i++) {
      if (selection.getRangeAt(i).intersectsNode(target)) return true;
    }
  }
  return !trigger.contains(target) && target.closest(TRIGGER) === null;
};

/** What happens in an open menu stays in it: React hands a portal's events
 *  to the components around its trigger, a card's link among them. */
const keepIn = (event: React.SyntheticEvent) => event.stopPropagation();

/**
 * A right-click menu, which a long press opens on a touch screen and the
 * keyboard's menu key on whatever has focus. Its content takes the dropdown's
 * parts (`DropdownMenuItem`, `DropdownMenuSub`…), which draw whichever menu
 * they sit in, so an item's ⋯ content opens here unchanged. `refuse` says,
 * as it opens, that it shouldn't.
 */
const ContextMenu = ({
  open,
  onOpenChange,
  refuse,
  ...props
}: ContextMenuPrimitive.ContextMenuProps & { refuse?: () => boolean }) => {
  const [opened, setOpened] = React.useState(false);
  const refused = React.useRef(false);
  const shown = open ?? opened;
  const change = (next: boolean) => {
    // A long press is timed from the touch down, which can't be stopped
    // without cancelling the touch, and a field under it would lose its
    // focus: the menu turns the press down when it comes due instead.
    if (next && (refused.current || refuse?.())) return;
    if (next) host.haptic?.();
    setOpened(next);
    onOpenChange?.(next);
  };
  return (
    <CloseMenu.Provider value={() => shown && change(false)}>
      <Refused.Provider value={refused}>
        <ContextMenuPrimitive.Root open={shown} onOpenChange={change} {...props} />
      </Refused.Provider>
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
>(({ className, onTouchMove, onContextMenuCapture, onPointerDownCapture, ...props }, ref) => {
  const close = React.useContext(CloseMenu);
  const refused = React.useContext(Refused);
  return (
    <ContextMenuPrimitive.Trigger
      ref={ref}
      data-menu-trigger=""
      className={cn("pointer-coarse:select-none", className)}
      // Ahead of the trigger's own handler, which would open the menu and
      // cancel the platform's: on what keeps the platform's, it never hears
      // of the click.
      onContextMenuCapture={(event) => {
        refused.current = keepsPlatformMenu(event.target as Element, event.currentTarget);
        if (refused.current) event.stopPropagation();
        else onContextMenuCapture?.(event);
      }}
      onPointerDownCapture={(event) => {
        refused.current =
          event.pointerType !== "mouse" &&
          keepsPlatformMenu(event.target as Element, event.currentTarget);
        onPointerDownCapture?.(event);
      }}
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
>(({ className, collisionPadding, children, onClick, onContextMenu, ...props }, ref) => (
  <ContextMenuPrimitive.Portal container={usePortalContainer()}>
    <ContextMenuPrimitive.Content
      ref={ref}
      onClick={(event) => {
        onClick?.(event);
        keepIn(event);
      }}
      onContextMenu={(event) => {
        onContextMenu?.(event);
        keepIn(event);
      }}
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

const itemKey = (target: Element) =>
  target.closest<HTMLElement>("[data-menu-item]")?.dataset.menuItem ?? null;

/** Opened on the space between the items rather than on one of them. */
const EMPTY_SPACE = Symbol("empty space");

/** The empty space's menu of the area around, for one inside it without its
 *  own: a table's rows in a list. */
const AroundSpace = React.createContext<React.ReactNode>(null);

/**
 * One right-click menu for everything in a list, a table or a board. Each
 * item carries `data-menu-item` with its key, and `menu` draws the menu of
 * the one opened on: a long list mounts no menu and runs no item's hooks
 * until somebody opens one. What `menu` drew stays mounted until another
 * item's menu opens, so a dialog its entry opened outlives the menu closing.
 * Off an item, or on one `menu` draws nothing for, `emptySpace` shows, or
 * the area around's, the platform's own menu without one; where the trigger
 * keeps the platform's (a field, selected text), that always.
 */
const ContextMenuArea = ({
  menu,
  emptySpace: own,
  onOpenChange,
  children,
}: {
  menu: (key: string) => React.ReactNode;
  /** The list's own menu, for the space between its items. */
  emptySpace?: React.ReactNode;
  /** Told as the menu opens and closes, for a press it opens on. */
  onOpenChange?: (open: boolean) => void;
  children: React.ReactElement;
}) => {
  const around = React.useContext(AroundSpace);
  const emptySpace = own ?? around;
  const hit = React.useRef<string | typeof EMPTY_SPACE | null>(null);
  const [opened, setOpened] = React.useState<string | typeof EMPTY_SPACE | null>(null);
  // What a click on the event's target opens; null opens nothing. An item
  // with no menu is as the space around it: an open menu with nothing drawn
  // would stay open, and no later right click would reach it.
  const hitOf = ({ target, currentTarget }: React.SyntheticEvent) => {
    const element = target as Element;
    if (!currentTarget.contains(element)) return null;
    const key = itemKey(element);
    if (key !== null && menu(key) != null) return key;
    return emptySpace ? EMPTY_SPACE : null;
  };
  return (
    <AroundSpace.Provider value={emptySpace}>
      <ContextMenu
        refuse={() => hit.current === null}
        onOpenChange={(open) => {
          if (open) setOpened(hit.current);
          onOpenChange?.(open);
        }}
      >
        <ContextMenuTrigger
          asChild
          // Off an item, the platform's own menu; on another menu's trigger
          // that a portal drew, that menu.
          onContextMenuCapture={(event) => {
            hit.current = hitOf(event);
            if (hit.current === null && event.currentTarget.contains(event.target as Node)) {
              event.stopPropagation();
            }
          }}
          onPointerDownCapture={(event) => {
            hit.current = hitOf(event);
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
    </AroundSpace.Provider>
  );
};

export { ContextMenu, ContextMenuArea, ContextMenuContent, ContextMenuTrigger };
