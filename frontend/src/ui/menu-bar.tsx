import { Children, type ReactNode, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuTrigger } from "@/ui/dropdown-menu";
import { useRovingFocus } from "@/ui/lib/rovingFocus";
import { cn } from "@/ui/lib/utils";

/** The menus, in the order a word processor puts them. */
const MENUS = ["file", "edit", "view", "insert", "format", "layout", "tools"] as const;
export type MenuId = (typeof MENUS)[number];

/** Each menu's entries, as a list. An entry left out (`null`, `false`) is one
 *  this surface does not have, and a menu with none is not drawn. */
export type Menus = Partial<Record<MenuId, ReactNode>>;

/** What the page around an editor adds to its menus, each after the editor's
 *  own entries, and what it shows at the bar's far end. */
export interface PageMenus extends Menus {
  end?: ReactNode;
}

const STEP: Partial<Record<string, 1 | -1>> = { ArrowRight: 1, ArrowLeft: -1 };

/**
 * A word processor's row of menus: File, Edit, View and the rest, each a
 * dropdown of commands.
 *
 * It works as a desktop menu bar does. Once one menu is open, pointing at
 * another title opens that one, and Left and Right move between them; closed,
 * the titles are one Tab stop with the arrow keys between them.
 */
export const MenuBar = ({
  menus,
  end,
  returnFocus,
  className,
}: {
  menus: Menus;
  end?: ReactNode;
  /** Puts focus back on what is being worked on as a menu closes, unless the
   *  entry chosen put it somewhere itself (a dialog, a field). */
  returnFocus?: () => void;
  className?: string;
}) => {
  const { t } = useTranslation("ui");
  const [open, setOpen] = useState<MenuId | null>(null);
  // Read as a menu closes: another open in its place has focus already.
  const openNow = useRef(open);
  openNow.current = open;
  const bar = useRovingFocus<HTMLDivElement>();
  const shown = MENUS.map((id) => ({ id, entries: Children.toArray(menus[id]) })).filter(
    (menu) => menu.entries.length > 0
  );

  const step = (id: MenuId, by: 1 | -1) => {
    const at = shown.findIndex((menu) => menu.id === id);
    setOpen(shown[(at + by + shown.length) % shown.length].id);
  };

  return (
    <div className={cn("flex min-w-0 items-center gap-2", className)}>
      <div
        role="menubar"
        aria-label={t("menuBar.label")}
        className="flex min-w-0 flex-wrap items-center"
        {...bar.props}
      >
        {shown.map((menu) => (
          <DropdownMenu
            key={menu.id}
            // Not modal, so the other titles can still be pointed at.
            modal={false}
            open={open === menu.id}
            // A press on another title opens it before this one hears it
            // was pressed outside, so closing leaves a newer menu open.
            onOpenChange={(isOpen) =>
              setOpen((current) => (isOpen ? menu.id : current === menu.id ? null : current))
            }
          >
            <DropdownMenuTrigger asChild>
              <Button
                type="button"
                role="menuitem"
                variant="ghost"
                size="sm"
                className="h-7 px-2 font-normal data-[state=open]:bg-accent"
                onPointerEnter={(event) => {
                  if (event.pointerType === "mouse" && open !== null && open !== menu.id) {
                    setOpen(menu.id);
                  }
                }}
              >
                {t(`menuBar.${menu.id}`)}
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent
              align="start"
              sideOffset={2}
              className="min-w-56"
              onKeyDown={(event) => {
                // A submenu takes Left and Right first, and says so.
                const by = STEP[event.key];
                if (!by || event.defaultPrevented) return;
                event.preventDefault();
                step(menu.id, by);
              }}
              onCloseAutoFocus={(event) => {
                if (openNow.current !== null) {
                  event.preventDefault();
                  return;
                }
                if (!returnFocus) return;
                event.preventDefault();
                const active = document.activeElement;
                if (!active || active === document.body) returnFocus();
              }}
            >
              {menu.entries}
            </DropdownMenuContent>
          </DropdownMenu>
        ))}
      </div>
      {end ? <div className="ml-auto flex shrink-0 items-center gap-2">{end}</div> : null}
    </div>
  );
};
