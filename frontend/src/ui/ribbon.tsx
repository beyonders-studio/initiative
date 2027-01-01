import { ChevronDown, Minus, Plus, Search, X } from "lucide-react";
import {
  Children,
  type ComponentProps,
  type CSSProperties,
  createContext,
  forwardRef,
  type ReactNode,
  useContext,
  useEffect,
  useRef,
  useState,
} from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
  DropdownMenuTrigger,
} from "@/ui/dropdown-menu";
import { type Find, FindField } from "@/ui/find-bar";
import { Input } from "@/ui/input";
import { useRovingFocus } from "@/ui/lib/rovingFocus";
import { useRegionWidthClass } from "@/ui/lib/useWidthClass";
import { cn } from "@/ui/lib/utils";
import { OverflowToolbar } from "@/ui/overflow-toolbar";
import { Popover, PopoverContent, PopoverTrigger } from "@/ui/popover";
import { Tabs, TabsList, TabsTrigger } from "@/ui/tabs";
import { themeVariables, useFileTheme } from "@/ui/theme";

/** A named group of commands on a tab. */
export interface RibbonGroup {
  id: string;
  label: string;
  node: ReactNode;
}

/** A tab, and its groups. One left out (`null`, `false`) is one this surface
 *  does not have here, and a tab with none is not drawn. */
export interface RibbonTab {
  id: string;
  label: string;
  groups: readonly (RibbonGroup | null | false | undefined)[];
  /** There only while what it works on is selected, as a table's are. */
  contextual?: boolean;
}

/** What the page around an editor adds to its ribbon. */
export interface PageMenus {
  /** File, before the editor's own entries. */
  file?: ReactNode;
  /** Ticks for View's list of what is shown. */
  show?: ReactNode;
  /** View's last entries. */
  view?: ReactNode;
  /** The Design tab. */
  design?: readonly RibbonGroup[];
  /** Commands for the Tools tab's AI group, before the editor's own. */
  ai?: ReactNode;
  /** What stands at the far end of the top row. */
  end?: ReactNode;
  /** How the page under the ribbon is drawn where the reader has it other
   *  than the app: its light or dark colors. */
  paper?: { className?: string; style?: CSSProperties };
  /** The widest its text runs, in px, for a page that keeps its reader to
   *  one; all the width there is when left out. */
  measure?: number;
}

const MENUS = ["file", "view"] as const;
type MenuId = (typeof MENUS)[number];

const STEP: Partial<Record<string, 1 | -1>> = { ArrowRight: 1, ArrowLeft: -1 };

interface RibbonState {
  /** The commands are one row, without pictures over their names. */
  compact: boolean;
  /** How many gallery tiles the row is wide. */
  tiles: number;
  /** Puts focus back on what is being worked on. */
  returnFocus?: () => void;
}

const RibbonContext = createContext<RibbonState>({ compact: true, tiles: 0 });

export const useRibbon = () => useContext(RibbonContext);

/** Gives focus back to the work as a menu closes, unless the entry chosen put
 *  it somewhere itself (a dialog, a field). */
const backToWork = (event: Event, returnFocus?: () => void) => {
  if (!returnFocus) return;
  event.preventDefault();
  const active = document.activeElement;
  if (!active || active === document.body) returnFocus();
};

/**
 * File and View, each a dropdown, worked as a desktop menu bar is: once one is
 * open, pointing at the other opens that one, and Left and Right move between
 * them; closed, they are one Tab stop.
 */
const MenuBar = ({ menus }: { menus: Partial<Record<MenuId, ReactNode>> }) => {
  const { t } = useTranslation("ui");
  const { returnFocus } = useRibbon();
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
    <div role="menubar" aria-label={t("ribbon.menus")} className="flex" {...bar.props}>
      {shown.map((menu) => (
        <DropdownMenu
          key={menu.id}
          // Not modal, so the other title can still be pointed at.
          modal={false}
          open={open === menu.id}
          // A press on another title opens it before this one hears it was
          // pressed outside, so closing leaves a newer menu open.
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
              className="gap-1 px-2.5 font-normal data-[state=open]:bg-accent"
              onPointerEnter={(event) => {
                if (event.pointerType === "mouse" && open !== null && open !== menu.id) {
                  setOpen(menu.id);
                }
              }}
            >
              {t(`ribbon.${menu.id}`)}
              <ChevronDown className="size-3 text-muted-foreground" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent
            align="start"
            sideOffset={2}
            className="min-w-60"
            onKeyDown={(event) => {
              // A submenu takes Left and Right first, and says so.
              const by = STEP[event.key];
              if (!by || event.defaultPrevented) return;
              event.preventDefault();
              step(menu.id, by);
            }}
            onCloseAutoFocus={(event) => {
              if (openNow.current !== null) event.preventDefault();
              else backToWork(event, returnFocus);
            }}
          >
            {menu.entries}
          </DropdownMenuContent>
        </DropdownMenu>
      ))}
    </div>
  );
};

/**
 * A word processor's ribbon: the File and View menus, then a tab for each kind
 * of command, with a find box and what the page keeps at the end beside them;
 * and under them, the commands of the tab that is open, in named groups.
 *
 * It is laid out by its own width. Groups that do not fit go into a panel at
 * the row's end, and on a phone the commands are one row that scrolls.
 *
 * Nothing in it but a field takes focus, so the caret or the cell being worked
 * on keeps it.
 */
export const Ribbon = ({
  menus,
  tabs,
  find,
  end,
  slim = false,
  returnFocus,
  surface,
}: {
  menus: Partial<Record<MenuId, ReactNode>>;
  tabs: readonly RibbonTab[];
  find: Find;
  end?: ReactNode;
  /** The commands are few, and take one row whatever the width. */
  slim?: boolean;
  returnFocus?: () => void;
  /** What the commands work on: Alt+F10 there moves to them. */
  surface?: HTMLElement | null;
}) => {
  const { t } = useTranslation("ui");
  const [region, setRegion] = useState<HTMLElement | null>(null);
  const narrow = useRegionWidthClass(region) === "base";
  const tiles = useTilesAcross(region);
  const compact = narrow || slim;
  const [picked, setPicked] = useState<string | null>(null);
  // Where the find box is behind its icon, as on a phone.
  const [finding, setFinding] = useState(false);
  useEffect(() => {
    if (find.focusKey) setFinding(true);
  }, [find.focusKey]);

  const shown = tabs.flatMap((tab) => {
    const groups = tab.groups.filter((group): group is RibbonGroup => Boolean(group));
    return groups.length ? [{ ...tab, groups }] : [];
  });
  const current = shown.find((tab) => tab.id === picked) ?? shown[0];
  // A table's tabs do not push the page down as the caret goes into one. Where
  // they would not fit, the tabs have a row of their own all along; with a
  // little more room, the find box makes way for them.
  const stacked = narrow || (tiles < 10 && tabs.some((tab) => tab.contextual));
  const tucked = narrow || (!stacked && tiles < 12 && shown.some((tab) => tab.contextual));
  const typing = tucked && finding;

  return (
    <RibbonContext.Provider value={{ compact, tiles, returnFocus }}>
      <div
        ref={setRegion}
        className="flex min-w-0 flex-col"
        onMouseDown={(event) => {
          const target = event.target as HTMLElement;
          // A menu opened from here sends its presses through its portal.
          if (!event.currentTarget.contains(target)) return;
          if (!target.closest("input,label,textarea")) event.preventDefault();
        }}
      >
        {/* Reversed, so what does not fit beside the tabs goes above them. */}
        <div className="flex min-w-0 flex-wrap-reverse items-center gap-x-2 px-1 pt-1">
          <div className="flex min-w-0 items-center overflow-x-auto [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
            <MenuBar menus={menus} />
            {current ? (
              <>
                <span aria-hidden className="mx-1 h-5 w-px shrink-0 bg-border" />
                <Tabs value={current.id} onValueChange={setPicked}>
                  <TabsList
                    aria-label={t("ribbon.tabs")}
                    className="h-9 gap-0 rounded-none bg-transparent p-0 text-foreground"
                  >
                    {shown.map((tab) => (
                      <TabsTrigger
                        key={tab.id}
                        value={tab.id}
                        // Opened here rather than by the tab itself, which
                        // takes focus from the caret as it opens.
                        onMouseDown={(event) => {
                          event.preventDefault();
                          if (event.button === 0) setPicked(tab.id);
                        }}
                        className={cn(
                          "h-9 rounded-none border-transparent border-b-2 px-3 font-normal hover:bg-accent focus-visible:ring-inset focus-visible:ring-offset-0 data-[state=active]:border-primary data-[state=active]:bg-transparent data-[state=active]:font-semibold data-[state=active]:shadow-none",
                          tab.contextual && "text-primary data-[state=active]:text-primary"
                        )}
                      >
                        {tab.label}
                      </TabsTrigger>
                    ))}
                  </TabsList>
                </Tabs>
              </>
            ) : null}
          </div>
          <div
            className={cn(
              "flex flex-1 items-center justify-end gap-1",
              stacked ? "min-w-full" : !tucked && "min-w-96"
            )}
          >
            {tucked && !finding ? null : (
              <div
                className={cn("flex flex-1", !tucked && "justify-center")}
                // An empty find gives the row's end back once focus goes
                // elsewhere. Its options menu opens outside this box.
                onBlur={(event) => {
                  const box = event.currentTarget;
                  if (find.query || find.replacing) return;
                  if (
                    box.contains(event.relatedTarget) ||
                    box.querySelector("[aria-expanded=true]")
                  )
                    return;
                  setFinding(false);
                }}
              >
                <FindField
                  find={find}
                  onLeave={() => {
                    setFinding(false);
                    returnFocus?.();
                  }}
                  className={cn("w-full", !tucked && "max-w-72")}
                />
              </div>
            )}
            {typing ? null : (
              <>
                {tucked ? (
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon-sm"
                    className={cn(narrow && "order-1")}
                    aria-label={t("find.searchPlaceholder")}
                    title={t("find.searchPlaceholder")}
                    onClick={find.ask}
                  >
                    <Search />
                  </Button>
                ) : null}
                <div
                  className={cn(
                    "flex shrink-0 items-center gap-1",
                    narrow && "order-2 flex-1 justify-between"
                  )}
                >
                  {end}
                </div>
              </>
            )}
          </div>
        </div>
        {current ? (
          <OverflowToolbar
            key={current.id}
            items={current.groups.map((group) => ({
              id: `${group.id}-${compact ? 0 : tiles}`,
              node: group.node,
              label: compact ? undefined : group.label,
              startsGroup: true,
            }))}
            scroll={narrow}
            label={t("ribbon.commands", { tab: current.label })}
            moreLabel={t("ribbon.more")}
            surface={surface}
            className="border-t px-2 py-1"
          />
        ) : null}
      </div>
    </RibbonContext.Provider>
  );
};

export type RibbonLook = "big" | "small" | "icon";

export interface RibbonButtonProps extends Omit<ComponentProps<"button">, "children"> {
  icon: ReactNode;
  label: string;
  /** `big` is an icon over its name, `small` beside it, and `icon` the icon
   *  alone. On a phone a big one is drawn as a small one. */
  look?: RibbonLook;
  /** On or off, for a command that is one or the other. */
  pressed?: boolean;
  /** It opens a menu or a panel. */
  opens?: boolean;
}

export const RibbonButton = forwardRef<HTMLButtonElement, RibbonButtonProps>(
  ({ icon, label, look = "big", pressed, opens, title, className, ...props }, ref) => {
    const { compact } = useRibbon();
    const down = opens ? (
      <ChevronDown className="inline size-3 shrink-0 text-muted-foreground" />
    ) : null;
    const lastWord = label.lastIndexOf(" ") + 1;
    const [first, last] = [label.slice(0, lastWord), label.slice(lastWord)];
    return (
      <Button
        ref={ref}
        type="button"
        variant="ghost"
        size="sm"
        aria-label={look === "icon" ? label : undefined}
        aria-pressed={pressed}
        title={title ?? (look === "icon" ? label : undefined)}
        className={cn(
          // One that cannot be used here still says why, in its tooltip.
          "font-normal disabled:pointer-events-auto disabled:hover:bg-transparent aria-pressed:bg-accent data-[state=open]:bg-accent",
          look === "big" && !compact
            ? "h-full min-h-18 min-w-15 max-w-24 flex-col justify-start gap-1 whitespace-normal px-1.5 pt-1.5 pb-0.5 text-center text-xs leading-tight has-[>svg]:px-1.5 [&_svg:not([class*='size-'])]:size-7"
            : look === "icon"
              ? "h-8 min-w-8 gap-0.5 px-1.5 has-[>svg]:px-1.5"
              : compact
                ? "gap-1.5 px-2 has-[>svg]:px-2"
                : "h-6 justify-start gap-1.5 px-1.5 text-xs has-[>svg]:px-1.5",
          // Two words take a line each, which leaves room for more commands.
          look === "big" && !compact && label.split(" ").length === 2 && "w-min",
          className
        )}
        {...props}
      >
        {icon}
        {look === "icon" ? (
          down
        ) : (
          <span>
            {first}
            {/* The arrow stays on the line of the last word. */}
            <span className="whitespace-nowrap">
              {last}
              {down}
            </span>
          </span>
        )}
      </Button>
    );
  }
);
RibbonButton.displayName = "RibbonButton";

/** What a menu or a panel opened over the page is drawn with: the file's
 *  theme, so its colors and fonts are the file's. */
const useThemed = () => {
  const fileTheme = useFileTheme();
  return fileTheme ? themeVariables(fileTheme) : undefined;
};

/** A command that opens a menu of choices. */
export const RibbonMenu = ({
  children,
  contentClassName,
  onOpenChange,
  ...button
}: Omit<RibbonButtonProps, "opens"> & {
  children: ReactNode;
  contentClassName?: string;
  onOpenChange?: (open: boolean) => void;
}) => {
  const { returnFocus } = useRibbon();
  return (
    <DropdownMenu onOpenChange={onOpenChange}>
      <DropdownMenuTrigger asChild>
        <RibbonButton {...button} opens />
      </DropdownMenuTrigger>
      <DropdownMenuContent
        align="start"
        className={contentClassName}
        style={useThemed()}
        onCloseAutoFocus={(event) => backToWork(event, returnFocus)}
      >
        {children}
      </DropdownMenuContent>
    </DropdownMenu>
  );
};

/** A command that opens a panel with controls of its own. `children` is given
 *  what closes it. */
export const RibbonPanel = ({
  children,
  contentClassName,
  onOpenChange,
  ...button
}: Omit<RibbonButtonProps, "opens"> & {
  children: (close: () => void) => ReactNode;
  contentClassName?: string;
  onOpenChange?: (open: boolean) => void;
}) => {
  const { returnFocus } = useRibbon();
  const [open, setOpen] = useState(false);
  const change = (next: boolean) => {
    setOpen(next);
    onOpenChange?.(next);
  };
  return (
    <Popover open={open} onOpenChange={change}>
      <PopoverTrigger asChild>
        <RibbonButton {...button} opens />
      </PopoverTrigger>
      <PopoverContent
        align="start"
        className={cn("w-auto p-2", contentClassName)}
        style={useThemed()}
        onCloseAutoFocus={(event) => backToWork(event, returnFocus)}
      >
        {children(() => change(false))}
      </PopoverContent>
    </Popover>
  );
};

/** Rows of small commands, one above the other beside a big one; on a phone,
 *  one after the other. */
export const RibbonRows = ({ children }: { children: ReactNode }) => {
  const { compact } = useRibbon();
  return compact ? (
    children
  ) : (
    <div className="flex flex-col justify-center gap-0.5">{children}</div>
  );
};

export const RibbonRow = ({ children }: { children: ReactNode }) => (
  <div className="flex items-center gap-0.5">{children}</div>
);

/** A measure typed, or stepped up and down, with its unit: what Word's Indent
 *  and Spacing boxes are. */
export const RibbonField = ({
  icon,
  label,
  name,
  value,
  format,
  step,
  max,
  disabled,
  onChange,
}: {
  icon: ReactNode;
  /** What it says beside the box. */
  label: string;
  /** Its whole name, where its label alone does not say. */
  name: string;
  value: number;
  /** The value with its unit. */
  format: (value: number) => string;
  step: number;
  max: number;
  disabled?: boolean;
  onChange: (value: number) => void;
}) => {
  const { t } = useTranslation("ui");
  const { compact } = useRibbon();
  const [typed, setTyped] = useState<string | null>(null);
  const set = (next: number) => {
    const kept = Number(Math.min(max, Math.max(0, next)).toFixed(2));
    if (Number.isFinite(next) && kept !== value) onChange(kept);
  };
  const commit = () => {
    if (typed?.trim()) set(Number.parseFloat(typed.replace(",", ".")));
    setTyped(null);
  };
  // To the next whole step, so a value typed between two joins them.
  const by = (steps: number) => {
    setTyped(null);
    set((Math.round(value / step) + steps) * step);
  };
  const size = compact ? "h-8" : "h-6";
  return (
    <div
      role="group"
      aria-label={name}
      title={name}
      className="flex items-center gap-1.5 px-1.5 text-xs [&>svg]:size-4"
    >
      {icon}
      <span className="min-w-11">{label}</span>
      <div
        className={cn("flex items-center overflow-hidden rounded-md border bg-background", size)}
      >
        <Input
          value={typed ?? format(value)}
          inputMode="decimal"
          disabled={disabled}
          aria-label={name}
          className="h-full w-16 rounded-none border-0 px-2 text-xs shadow-none focus-visible:ring-0 md:text-xs"
          onFocus={(event) => event.target.select()}
          onChange={(event) => setTyped(event.target.value)}
          onBlur={commit}
          onKeyDown={(event) => {
            const steps = { ArrowUp: 1, ArrowDown: -1 }[event.key];
            if (event.key === "Enter") commit();
            else if (steps) by(steps);
            else return;
            event.preventDefault();
          }}
        />
        {([-1, 1] as const).map((steps) => (
          <button
            key={steps}
            type="button"
            disabled={disabled}
            aria-label={t(steps < 0 ? "ribbon.decrease" : "ribbon.increase", { name })}
            onClick={() => by(steps)}
            className="grid h-full w-6 place-items-center border-l outline-none hover:bg-accent focus-visible:bg-accent disabled:opacity-50"
          >
            {steps < 0 ? <Minus className="size-3" /> : <Plus className="size-3" />}
          </button>
        ))}
      </div>
    </div>
  );
};

/** One choice of a gallery, drawn as what it makes. */
export interface RibbonTile {
  id: string;
  label: string;
  node: ReactNode;
  active?: boolean;
  run: () => void;
  /** Shows it on the page while it is pointed at, and stops. */
  onTry?: (trying: boolean) => void;
  /** Takes it out of the list, where the reader can. */
  remove?: { label: string; run: () => void };
}

/** A tile and the space after it, in px: `w-24` and `gap-1`. */
const TILE_WIDTH = 100;

const useTilesAcross = (region: HTMLElement | null) => {
  const [tiles, setTiles] = useState(0);
  useEffect(() => {
    if (!region || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => {
      if (entry) setTiles(Math.floor(entry.contentRect.width / TILE_WIDTH));
    });
    observer.observe(region);
    return () => observer.disconnect();
  }, [region]);
  return tiles;
};

const Tile = ({ tile, onPick }: { tile: RibbonTile; onPick?: () => void }) => (
  <div className="group relative shrink-0">
    <button
      type="button"
      title={tile.label}
      aria-label={tile.label}
      aria-pressed={Boolean(tile.active)}
      onClick={() => {
        tile.onTry?.(false);
        tile.run();
        onPick?.();
      }}
      onPointerEnter={() => tile.onTry?.(true)}
      onPointerLeave={() => tile.onTry?.(false)}
      // Not the focus a panel gives its first tile as it opens.
      onFocus={(event) => {
        if (event.currentTarget.matches(":focus-visible")) tile.onTry?.(true);
      }}
      onBlur={() => tile.onTry?.(false)}
      className="flex h-17 w-24 flex-col items-center justify-center overflow-hidden rounded-md border bg-background px-1.5 py-1 text-foreground outline-none hover:bg-accent/50 focus-visible:ring-2 focus-visible:ring-ring aria-pressed:border-primary aria-pressed:bg-accent"
    >
      {tile.node}
    </button>
    {tile.remove ? (
      <button
        type="button"
        aria-label={tile.remove.label}
        title={tile.remove.label}
        onClick={tile.remove.run}
        className="absolute top-0.5 right-0.5 grid size-5 place-items-center rounded-sm bg-background text-muted-foreground opacity-0 pointer-coarse:opacity-100 outline-none hover:text-foreground focus-visible:opacity-100 focus-visible:ring-2 focus-visible:ring-ring group-hover:opacity-100"
      >
        <X className="size-3" />
      </button>
    ) : null}
  </div>
);

/**
 * Choices drawn as what they make: as many in the row as there is room for,
 * with the rest behind the button at their end. On a phone, or where none fit,
 * it is a box of one width that says what is in use.
 */
export const RibbonGallery = ({
  label,
  tiles,
  beside,
  current,
}: {
  label: string;
  tiles: readonly RibbonTile[];
  /** How many tiles the tab's other groups are wide. */
  beside: number;
  current: ReactNode;
}) => {
  const { t } = useTranslation("ui");
  const { compact, tiles: across, returnFocus } = useRibbon();
  const themed = useThemed();
  const [open, setOpen] = useState(false);
  const inRow = tiles.slice(0, compact ? 0 : Math.max(0, across - beside));
  return (
    <div className="flex items-center gap-1">
      {inRow.map((tile) => (
        <Tile key={tile.id} tile={tile} />
      ))}
      {inRow.length === tiles.length ? null : (
        <Popover open={open} onOpenChange={setOpen}>
          <PopoverTrigger asChild>
            <Button
              type="button"
              variant={inRow.length ? "ghost" : "outline"}
              size="sm"
              aria-label={inRow.length ? t("ribbon.all", { name: label }) : label}
              title={inRow.length ? t("ribbon.all", { name: label }) : label}
              className={
                inRow.length
                  ? "h-17 px-0.5 has-[>svg]:px-0.5"
                  : "w-36 justify-between px-2 font-normal shadow-none"
              }
            >
              {inRow.length ? null : <span className="truncate">{current}</span>}
              <ChevronDown className="size-3 text-muted-foreground" />
            </Button>
          </PopoverTrigger>
          <PopoverContent
            align="end"
            collisionPadding={8}
            className="w-auto p-2"
            style={themed}
            onCloseAutoFocus={(event) => backToWork(event, returnFocus)}
          >
            <div
              role="group"
              aria-label={label}
              className="grid max-h-96 grid-cols-3 gap-1.5 overflow-y-auto"
            >
              {tiles.map((tile) => (
                <Tile key={tile.id} tile={tile} onPick={() => setOpen(false)} />
              ))}
            </div>
          </PopoverContent>
        </Popover>
      )}
    </div>
  );
};

/** One choice in a command's menu. */
export interface RibbonChoice {
  id: string;
  label: string;
  /** What it makes, drawn. */
  icon?: ReactNode;
  /** What it does, or its measures, under its name. */
  note?: ReactNode;
  /** A sample of it, at the entry's end. */
  sample?: ReactNode;
  /** Draws its name, as a font's is drawn in the font. */
  style?: CSSProperties;
  /** Whether it is the one in use, where one of them is. */
  active?: boolean;
  disabled?: boolean;
  run: () => void;
  /** Shows it on the page while it is pointed at, and stops. */
  onTry?: (trying: boolean) => void;
}

/** A row of a menu that says which of its choices is in use, and opens them. */
export const RibbonSubmenu = ({
  icon,
  label,
  value,
  controls = false,
  children,
}: {
  icon: ReactNode;
  label: string;
  value?: string;
  /** It holds fields and buttons, rather than a menu's entries. */
  controls?: boolean;
  children: ReactNode;
}) => (
  <DropdownMenuSub>
    <DropdownMenuSubTrigger
      aria-haspopup={controls ? "dialog" : "menu"}
      onPointerLeave={(event) => {
        // Where there is little room the submenu opens over its entry, and this
        // menu would take focus back from it, and close it.
        const menu = (at: EventTarget | null) =>
          at instanceof Element && at.closest("[data-radix-menu-content]");
        const into = menu(event.relatedTarget);
        if (into && into !== menu(event.currentTarget)) event.preventDefault();
      }}
    >
      {icon}
      {label}
      {value ? <span className="ml-auto pl-4 text-muted-foreground text-xs">{value}</span> : null}
    </DropdownMenuSubTrigger>
    <DropdownMenuSubContent className="min-w-48" role={controls ? "dialog" : "menu"}>
      {children}
    </DropdownMenuSubContent>
  </DropdownMenuSub>
);

/** The choices of a command's menu, one of them marked where one is in use:
 *  choosing that one leaves it. */
export const RibbonChoices = ({
  choices,
  large = false,
}: {
  choices: readonly RibbonChoice[];
  /** Their pictures are drawings to look at, rather than icons. */
  large?: boolean;
}) => {
  const className = cn("gap-2.5", large ? "[&>svg]:size-8" : "[&>svg]:size-4");
  const words = ({ icon, label, note, sample, style }: RibbonChoice) => (
    <>
      {icon}
      <span className="flex min-w-0 flex-col">
        <span className="truncate" style={style}>
          {label}
        </span>
        {note ? <span className="text-muted-foreground text-xs">{note}</span> : null}
      </span>
      {sample ? <span className="ml-auto flex shrink-0 gap-0.5 pl-4">{sample}</span> : null}
    </>
  );
  // A menu's entry has focus while it is pointed at, as well as once the arrow
  // keys reach it.
  const tried = ({ onTry }: RibbonChoice) => ({
    onFocus: onTry && (() => onTry(true)),
    onBlur: onTry && (() => onTry(false)),
  });
  if (choices.every(({ active }) => active === undefined)) {
    return choices.map((choice) => (
      <DropdownMenuItem
        key={choice.id}
        className={className}
        disabled={choice.disabled}
        onSelect={choice.run}
        {...tried(choice)}
      >
        {words(choice)}
      </DropdownMenuItem>
    ));
  }
  return (
    <DropdownMenuRadioGroup value={choices.find(({ active }) => active)?.id ?? ""}>
      {choices.map((choice) => (
        <DropdownMenuRadioItem
          key={choice.id}
          value={choice.id}
          className={className}
          disabled={choice.disabled}
          onSelect={choice.active ? undefined : choice.run}
          {...tried(choice)}
        >
          {words(choice)}
        </DropdownMenuRadioItem>
      ))}
    </DropdownMenuRadioGroup>
  );
};
