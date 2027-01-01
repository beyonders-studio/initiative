import { MoreHorizontal } from "lucide-react";
import {
  type ComponentProps,
  type ReactNode,
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";

import { Button } from "@/ui/button";
import { useRovingFocus } from "@/ui/lib/rovingFocus";
import { cn } from "@/ui/lib/utils";
import { Popover, PopoverContent, PopoverTrigger } from "@/ui/popover";

/**
 * How many items of a single row fit, given the width the row actually has.
 *
 * Widths are read from the laid-out row and remembered against each item's id,
 * because an item that has been put away measures nothing — and putting items
 * away is the whole point. Keying on id rather than position means a row whose
 * contents swap (an editor toolbar entering a code block, say) measures the
 * new items rather than reusing the old ones' widths.
 *
 * Where there is no layout to read (a row that has not been painted, a test
 * environment), everything stays in the row: showing too much is a far better
 * failure than hiding something with nowhere to reach it.
 *
 * Room for the control that holds the overflow is not reserved here. That
 * control is a sibling of the row rather than one of its children, so it takes
 * its width out of the row's before any of this runs — layout does the
 * reserving, and there is no width left to guess.
 */
export const useRowCapacity = (ids: string[]) => {
  const rowRef = useRef<HTMLDivElement>(null);
  const widths = useRef<Map<string, number>>(new Map());
  const [fits, setFits] = useState(ids.length);

  // The measurement runs from an effect, after the items it should measure
  // have rendered — so it reads the ids from a ref rather than closing over
  // an array that is a new one on every render.
  const idsRef = useRef(ids);
  idsRef.current = ids;
  const signature = ids.join("\n");

  const measure = useCallback(() => {
    const row = rowRef.current;
    if (!row) return;

    const current = idsRef.current;
    const children = Array.from(row.children) as HTMLElement[];
    current.forEach((id, index) => {
      const width = children[index]?.offsetWidth ?? 0;
      if (width > 0) widths.current.set(id, width);
    });

    const known = current.map((id) => widths.current.get(id) ?? 0);
    if (known.some((width) => !width)) {
      setFits(current.length);
      return;
    }

    const gap = Number.parseFloat(getComputedStyle(row).columnGap) || 0;
    const available = row.clientWidth;
    const total = known.reduce((sum, width) => sum + width + gap, -gap);
    if (total <= available) {
      setFits(current.length);
      return;
    }

    let used = 0;
    let fitted = 0;
    for (const width of known) {
      if (used + width > available) break;
      used += width + gap;
      fitted += 1;
    }
    setFits(fitted);
    // `signature` rather than `ids`: the array is a new one every render, and
    // what matters is whether the items in it changed.
  }, [signature]);

  // `fits` is a dependency so the pass that puts the overflow control on screen
  // is followed by one that measures against the narrower row it left behind.
  useLayoutEffect(measure, [measure, fits]);

  useEffect(() => {
    const row = rowRef.current;
    if (!row || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(row);
    // The items too, not only the row: a control can grow without the row
    // doing so — the block-type picker names the block the caret is in, and
    // "Numbered list" is wider than "H1". The row is parent-determined, so
    // nothing about that reaches an observer watching only the row, and the
    // control would be clipped rather than shed until the next resize.
    for (const child of Array.from(row.children)) observer.observe(child);
    return () => observer.disconnect();
  }, [measure]);

  return { rowRef, fits };
};

/** The rule between two groups of a toolbar row, as tall as they are where
 *  they are named. */
export const ToolbarDivider = ({ tall = false }: { tall?: boolean }) => (
  <span
    aria-hidden="true"
    className={cn("mx-1 w-px shrink-0 bg-border", tall ? "self-stretch" : "h-5")}
  />
);

/**
 * One control of a toolbar, as data rather than as a position in the markup.
 *
 * It has to be data because the same control is placed two ways: in the row
 * while it fits, in the panel at the end of the row once it doesn't.
 */
export interface OverflowToolbarItem {
  id: string;
  /** The control itself, the same in the row and in the panel. */
  node: ReactNode;
  /** Opens a new group: a rule goes before it, in the row and in the panel. */
  startsGroup?: boolean;
  /** The group's name, drawn under its controls, as a ribbon names them. */
  label?: string;
  /**
   * Never in the row, always in the panel — for a control a surface keeps out
   * of the way however wide it gets.
   */
  panelOnly?: boolean;
}

interface OverflowToolbarProps extends Omit<ComponentProps<"div">, "children"> {
  items: OverflowToolbarItem[];
  /** Names the toolbar for assistive technology. */
  label: string;
  /** Names the control that opens the panel, and the panel. */
  moreLabel: string;
  /** Pinned to the start of the row, outside the measurement: never sheds. */
  leading?: ReactNode;
  /** Applied to the measured row. */
  rowClassName?: string;
  /** Everything stays in the row, which scrolls: for a touch screen. */
  scroll?: boolean;
  /** What the toolbar works on: Alt+F10 there moves to the toolbar, and
   *  Escape in the toolbar moves back. */
  surface?: HTMLElement | null;
  /** The panel, which takes focus out of the toolbar, opened or closed. */
  onPanel?: (open: boolean) => void;
}

/** The items of one row or panel, each group after a rule. */
const Group = ({ items, hiddenFrom }: { items: OverflowToolbarItem[]; hiddenFrom?: number }) =>
  items.map((item, index) => (
    // One element per item, its rule included, so the row's children line up
    // one-to-one with what is being measured.
    //
    // Hidden by the attribute rather than a class: preflight's `!important`
    // display rule beats one, and the attribute is what takes the control out
    // of the accessibility tree.
    <span
      key={item.id}
      hidden={hiddenFrom !== undefined && index >= hiddenFrom}
      className="flex shrink-0 items-center gap-1"
    >
      {item.startsGroup && index > 0 && <ToolbarDivider tall={Boolean(item.label)} />}
      {item.label ? (
        <div role="group" aria-label={item.label} className="flex flex-col gap-0.5">
          <div className="flex h-19 items-center gap-1">{item.node}</div>
          <span aria-hidden="true" className="text-center text-2xs text-muted-foreground">
            {item.label}
          </span>
        </div>
      ) : (
        item.node
      )}
    </span>
  ));

/**
 * A toolbar row that never wraps, worked from the keyboard as one Tab stop
 * with the arrow keys between its controls.
 *
 * As it narrows, the controls that no longer fit move into a panel at its end,
 * shown there as they are in the row, rather than stacking into a second row
 * or scrolling out of reach. What fits is measured from the row itself, so a
 * toolbar in a pane beside the sidebar sheds at the width it really has rather
 * than the width the window reports.
 */
export const OverflowToolbar = ({
  items,
  label,
  moreLabel,
  leading,
  className,
  rowClassName,
  scroll = false,
  surface,
  onPanel,
  ...rest
}: OverflowToolbarProps) => {
  // Who was working when the panel opened — the grid, a cell input, the body
  // of a document. Radix hands focus to the `…` button on the way out; the
  // surface below is where it belongs.
  const focusedBeforeOpen = useRef<HTMLElement | null>(null);
  const rowItems = items.filter((item) => !item.panelOnly);
  const { rowRef, fits: measured } = useRowCapacity(rowItems.map((item) => item.id));
  const fits = scroll ? rowItems.length : measured;
  const panelItems = [...rowItems.slice(fits), ...items.filter((item) => item.panelOnly)];
  const toolbar = useRovingFocus<HTMLDivElement>();
  const panel = useRovingFocus<HTMLDivElement>();
  const { root } = toolbar;

  useEffect(() => {
    if (!surface || !root) return;
    const toToolbar = (event: KeyboardEvent) => {
      if (!event.altKey || event.key !== "F10") return;
      const stop = root.querySelector<HTMLElement>('[tabindex="0"]');
      if (!stop) return;
      event.preventDefault();
      stop.focus();
    };
    surface.addEventListener("keydown", toToolbar);
    return () => surface.removeEventListener("keydown", toToolbar);
  }, [surface, root]);

  return (
    <div
      role="toolbar"
      aria-label={label}
      aria-keyshortcuts={surface ? "Alt+F10" : undefined}
      className={cn("flex min-w-0 items-center gap-1", className)}
      {...rest}
      {...toolbar.props}
      onKeyDown={(event) => {
        toolbar.props.onKeyDown(event);
        if (
          event.key === "Escape" &&
          surface &&
          !event.defaultPrevented &&
          event.currentTarget.contains(event.target as Node)
        ) {
          event.preventDefault();
          surface.focus({ preventScroll: true });
        }
      }}
    >
      {leading}
      <div
        ref={rowRef}
        className={cn(
          "flex min-w-0 flex-1 items-center gap-1",
          scroll
            ? "overflow-x-auto [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
            : "overflow-hidden",
          rowClassName
        )}
      >
        <Group items={rowItems} hiddenFrom={fits} />
      </div>

      <span hidden={panelItems.length === 0} className="flex shrink-0 items-center">
        <Popover
          onOpenChange={(isOpen) => {
            onPanel?.(isOpen);
            if (!isOpen) return;
            const active = document.activeElement;
            focusedBeforeOpen.current =
              active instanceof HTMLElement && active !== document.body ? active : null;
          }}
        >
          <PopoverTrigger asChild>
            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              className="text-muted-foreground hover:text-foreground"
              title={moreLabel}
              aria-label={moreLabel}
              // The surface below keeps the caret or the cell it had, so what
              // the panel then does lands where the writer left off.
              onMouseDown={(event) => event.preventDefault()}
            >
              <MoreHorizontal className="h-4 w-4" aria-hidden={true} />
            </Button>
          </PopoverTrigger>
          <PopoverContent
            align="end"
            collisionPadding={8}
            onCloseAutoFocus={(event) => {
              // Nothing to go back to: let Radix put focus on the trigger.
              const previous = focusedBeforeOpen.current;
              if (!previous?.isConnected) return;
              event.preventDefault();
              previous.focus({ preventScroll: true });
            }}
            className="w-auto max-w-[min(28rem,var(--radix-popover-content-available-width))] p-1"
          >
            {/* The rest of the row, as a second row of the same controls. */}
            <div
              role="toolbar"
              aria-label={moreLabel}
              className="flex flex-wrap items-center gap-1"
              {...panel.props}
            >
              <Group items={panelItems} />
            </div>
          </PopoverContent>
        </Popover>
      </span>
    </div>
  );
};
