import {
  AlignCenter,
  AlignLeft,
  AlignRight,
  AlignVerticalJustifyCenter,
  AlignVerticalJustifyEnd,
  AlignVerticalJustifyStart,
  Baseline,
  ChevronDown,
  PaintBucket,
  Paintbrush,
  PenLine,
} from "lucide-react";
import { Fragment, type ReactNode, useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import {
  BORDER_LINE_STYLES,
  type BorderEdge,
  type BorderLineStyle,
  type BorderPreset,
  borderCss,
  type CellAlign,
  type CellStyle,
  type CellStyleSpec,
  type CellVAlign,
  cellInk,
  pickCellStyle,
  styleToCss,
} from "@/ui/cell-format";
import { ColorPickerPopover } from "@/ui/color-picker-popover";
import {
  DropdownMenuItem,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
} from "@/ui/dropdown-menu";
import { host } from "@/ui/host";
import { colorCss } from "@/ui/lib/colors";
import { cn } from "@/ui/lib/utils";
import { Popover, PopoverContent, PopoverTrigger } from "@/ui/popover";
import {
  RibbonButton,
  type RibbonLook,
  RibbonMenu,
  RibbonPanel,
  RibbonRows,
  useRibbon,
} from "@/ui/ribbon";
import { RibbonIcon } from "@/ui/ribbon-icons";
import { themeVariables, useFileTheme } from "@/ui/theme";
import { ToggleGroup, ToggleGroupItem } from "@/ui/toggle-group";

/**
 * The controls that format table cells, for a spreadsheet's toolbar and a
 * document table's menu alike. Each shows the format of the cell in focus
 * and reports a change, which the surface applies to the cells it has
 * selected.
 */
export interface CellFormatControlProps {
  /** The format of the cell in focus. */
  style: CellStyle;
  disabled?: boolean;
  /** A change to apply; a key given as `undefined` is cleared. */
  onChange: (patch: Partial<CellStyle>) => void;
}

// Module-level so their identity is stable across a host's frequent
// re-renders — an inline component would remount on every formatting change
// and slam any open popover shut mid-edit.

/** One popover per related group of controls, named by its icon and tooltip,
 *  so a toolbar stays a short row instead of a long horizontal scroll. In a
 *  file it opens over the page, so it sets the file's theme to draw the
 *  theme's colors and fonts. `outlined`, it is drawn as the outlined buttons
 *  over a picture are, at their height. */
export const GroupPopover = ({
  icon,
  label,
  disabled,
  outlined = false,
  className,
  onOpenChange,
  children,
}: {
  icon: ReactNode;
  label: string;
  disabled?: boolean;
  outlined?: boolean;
  className?: string;
  onOpenChange?: (open: boolean) => void;
  children: ReactNode;
}) => {
  const fileTheme = useFileTheme();
  return (
    <Popover onOpenChange={onOpenChange}>
      <PopoverTrigger asChild>
        <Button
          type="button"
          size="sm"
          variant={outlined ? "outline" : "ghost"}
          disabled={disabled}
          className={cn("h-8 gap-0.5 px-1.5", outlined && "h-7")}
          aria-label={label}
          title={label}
        >
          {icon}
          <ChevronDown className="size-3 text-muted-foreground" />
        </Button>
      </PopoverTrigger>
      <PopoverContent
        align="start"
        className={cn("w-auto max-w-[18rem] p-3", className)}
        style={fileTheme ? themeVariables(fileTheme) : undefined}
      >
        {children}
      </PopoverContent>
    </Popover>
  );
};

interface ColorTriggerProps {
  icon: ReactNode;
  label: string;
  /** Drawn as a command of a ribbon, named where it has the room. */
  look?: RibbonLook;
  /** The stored color, or "" for none. */
  value: string;
  active: boolean;
  /** Offers transparency. */
  alpha?: boolean;
  /** Always has a color: No color is not offered. */
  required?: boolean;
  disabled?: boolean;
  /** The stored color picked, or "" for No color. */
  onPick: (color: string) => void;
  /** Told when the picker opens and closes, after a pick is reported. */
  onOpenChange?: (open: boolean) => void;
}

/**
 * A color button as a word processor draws one: the icon over a bar in the
 * color it holds, opening the picker.
 *
 * Live ticks only move the bar here; the colour is applied once, when the
 * picker closes, because applying it re-formats the whole selection.
 */
export const ColorTrigger = ({
  icon,
  label,
  look,
  value,
  active,
  alpha,
  required,
  disabled,
  onPick,
  onOpenChange,
}: ColorTriggerProps) => {
  const [draft, setDraft] = useState(value);

  // The committed value only changes externally (other clients, clear),
  // never mid-pick — so syncing the bar here can't fight the drag.
  const [prevValue, setPrevValue] = useState(value);
  if (prevValue !== value) {
    setPrevValue(value);
    setDraft(value);
  }

  const drawn = (
    <span
      aria-hidden
      className={cn("flex flex-col items-center gap-0.5", look === "big" && "relative")}
    >
      {icon}
      <span
        className={cn(
          "h-1 w-4 rounded-full",
          !(active && draft) && "border border-border",
          // In the space over the label, so the label lines up with the others'.
          look === "big" && "absolute -bottom-1"
        )}
        style={{ backgroundColor: active ? colorCss(draft) : undefined }}
      />
    </span>
  );

  return (
    <ColorPickerPopover
      value={value}
      onChange={setDraft}
      onChangeComplete={onPick}
      onOpenChange={onOpenChange}
      disabled={disabled}
      triggerLabel={label}
      alpha={alpha}
      required={required}
    >
      {look ? (
        <RibbonButton icon={drawn} label={label} look={look} opens disabled={disabled} />
      ) : (
        <Button type="button" variant="ghost" size="icon-sm" disabled={disabled} title={label}>
          {drawn}
        </Button>
      )}
    </ColorPickerPopover>
  );
};

/** The cell styles a ribbon shows without opening the gallery. */
const QUICK_STYLES = ["normal", "good", "bad", "neutral", "heading-1", "note"];

/**
 * Excel's cell styles, each drawn as a small cell in its own look, in the
 * theme's Body font where it names none: a few in a ribbon, and behind the
 * button all of them by group. Picking one gives the cells that style and
 * clears their own formatting, as Excel does. Pointing at one, or moving to it
 * with the keyboard, shows it on the cells first, through `onPreview`.
 */
export const CellStyleGallery = ({
  style,
  disabled,
  onChange,
  onPreview,
}: CellFormatControlProps & {
  /** The patch a style pointed at would apply, or null when none is. */
  onPreview?: (patch: Partial<CellStyle> | null) => void;
}) => {
  const { t } = useTranslation("ui");
  const { compact } = useRibbon();
  const id = useId();
  const current = style.style ?? "normal";
  const groups = new Map<string, CellStyleSpec[]>();
  for (const spec of host.cellStyles) {
    groups.set(spec.group, [...(groups.get(spec.group) ?? []), spec]);
  }
  // A themed style is named for its accent and tint, as Excel's are:
  // "primary-20" is "20% - Accent 1", and "primary" the accent itself.
  const nameOf = ({ name, group }: CellStyleSpec): string => {
    if (group !== "themed") return t(`cellStyles.names.${name}` as never) as string;
    const [role, percent] = name.split("-");
    const roleName = t(`themeRole.${role}` as never) as string;
    return percent ? t("cellStyles.themed", { percent, role: roleName }) : roleName;
  };
  const tile = (spec: CellStyleSpec) => {
    const name = nameOf(spec);
    return (
      <button
        key={spec.name}
        type="button"
        disabled={disabled}
        title={name}
        aria-pressed={current === spec.name}
        onClick={() => onChange(pickCellStyle(spec.name))}
        onPointerEnter={() => onPreview?.(pickCellStyle(spec.name))}
        // Not the focus the panel gives its first style as it opens.
        onFocus={(event) => {
          if (event.currentTarget.matches(":focus-visible")) onPreview?.(pickCellStyle(spec.name));
        }}
        onPointerLeave={() => onPreview?.(null)}
        onBlur={() => onPreview?.(null)}
        className={cn(
          "h-7 min-w-0 truncate rounded-sm border border-border bg-background px-1.5 text-left text-foreground text-xs outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50",
          current === spec.name && "ring-2 ring-primary"
        )}
        // Every style at one size, so the gallery stays a grid.
        style={{
          fontFamily: "var(--theme-body)",
          color: cellInk(spec.look),
          ...styleToCss(spec.look),
          fontSize: undefined,
        }}
      >
        {name}
      </button>
    );
  };
  const quick = compact ? [] : host.cellStyles.filter(({ name }) => QUICK_STYLES.includes(name));
  return (
    <>
      {quick.length ? (
        <div className="grid w-64 grid-cols-3 gap-1 p-0.5">{quick.map(tile)}</div>
      ) : null}
      <RibbonPanel
        icon={<Paintbrush />}
        label={t("cellStyles.label")}
        look="icon"
        disabled={disabled}
        contentClassName="max-w-[min(28rem,var(--radix-popover-content-available-width))] p-3"
        onOpenChange={(open) => (open ? undefined : onPreview?.(null))}
      >
        {() => (
          <div className="flex flex-col gap-3">
            {[...groups].map(([group, specs]) => (
              <div
                key={group}
                role="group"
                aria-labelledby={`${id}-${group}`}
                className="flex flex-col gap-1.5"
              >
                <p id={`${id}-${group}`} className="font-medium text-muted-foreground text-xs">
                  {t(`cellStyles.groups.${group}` as never)}
                </p>
                <div className="grid grid-cols-4 gap-1">{specs.map(tile)}</div>
              </div>
            ))}
          </div>
        )}
      </RibbonPanel>
    </>
  );
};

/** Text colour and fill. */
export const CellColorControls = ({ style, disabled, onChange }: CellFormatControlProps) => {
  const { t } = useTranslation("ui");
  return (
    <div className="flex items-center gap-1">
      <ColorTrigger
        icon={<Baseline className="h-4 w-4" />}
        label={t("cellFormat.textColor")}
        value={style.color ?? ""}
        active={Boolean(style.color)}
        disabled={disabled}
        onPick={(color) => onChange({ color: color || undefined })}
      />
      <ColorTrigger
        icon={<PaintBucket className="h-4 w-4" />}
        label={t("cellFormat.fill")}
        value={style.fill ?? ""}
        active={Boolean(style.fill)}
        alpha
        disabled={disabled}
        onPick={(fill) => onChange({ fill: fill || undefined })}
      />
    </div>
  );
};

/** Horizontal and vertical alignment. */
export const CellAlignControls = ({ style, disabled, onChange }: CellFormatControlProps) => {
  const { t } = useTranslation("ui");
  return (
    <div className="flex flex-wrap items-center justify-between gap-2">
      <ToggleGroup
        type="single"
        size="sm"
        value={style.align ?? ""}
        onValueChange={(v) => onChange({ align: (v || undefined) as CellAlign | undefined })}
        disabled={disabled}
        aria-label={t("cellFormat.alignment")}
      >
        <ToggleGroupItem value="left" aria-label={t("cellFormat.alignLeft")}>
          <AlignLeft className="h-4 w-4" />
        </ToggleGroupItem>
        <ToggleGroupItem value="center" aria-label={t("cellFormat.alignCenter")}>
          <AlignCenter className="h-4 w-4" />
        </ToggleGroupItem>
        <ToggleGroupItem value="right" aria-label={t("cellFormat.alignRight")}>
          <AlignRight className="h-4 w-4" />
        </ToggleGroupItem>
      </ToggleGroup>
      <ToggleGroup
        type="single"
        size="sm"
        value={style.valign ?? ""}
        onValueChange={(v) => onChange({ valign: (v || undefined) as CellVAlign | undefined })}
        disabled={disabled}
        aria-label={t("cellFormat.valignment")}
      >
        <ToggleGroupItem value="top" aria-label={t("cellFormat.alignTop")}>
          <AlignVerticalJustifyStart className="h-4 w-4" />
        </ToggleGroupItem>
        <ToggleGroupItem value="middle" aria-label={t("cellFormat.alignMiddle")}>
          <AlignVerticalJustifyCenter className="h-4 w-4" />
        </ToggleGroupItem>
        <ToggleGroupItem value="bottom" aria-label={t("cellFormat.alignBottom")}>
          <AlignVerticalJustifyEnd className="h-4 w-4" />
        </ToggleGroupItem>
      </ToggleGroup>
    </div>
  );
};

/** Where words sit in a cell, as Word's nine buttons set it: across and down
 *  at once. A cell that sets neither starts at its top left. */
export const CellPlaceGrid = ({ style, disabled, onChange }: CellFormatControlProps) => {
  const { t } = useTranslation("ui");
  const { compact } = useRibbon();
  return (
    <div
      role="group"
      aria-label={t("cellFormat.alignment")}
      className={cn("grid gap-0.5", compact ? "grid-cols-9" : "grid-cols-3")}
    >
      {CELL_PLACES.map(({ align, valign, name, x, y }) => {
        const label = t(`cellFormat.places.${name}`);
        return (
          <button
            key={name}
            type="button"
            disabled={disabled}
            aria-label={label}
            title={label}
            aria-pressed={(style.align ?? "left") === align && (style.valign ?? "top") === valign}
            onClick={() => onChange({ align, valign })}
            className="grid size-6 place-items-center rounded-sm outline-none hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50 aria-pressed:bg-accent"
          >
            <svg viewBox="0 0 24 24" fill="none" strokeWidth="1.5" className="size-5" aria-hidden>
              <path d="M2 2h20v20H2z" className="stroke-current" />
              <path d={`M${x} ${y}h7M${x} ${y + 4}h7`} className="stroke-primary" />
            </svg>
          </button>
        );
      })}
    </div>
  );
};

const CELL_PLACES = (
  [
    ["top", 5.5],
    ["middle", 10],
    ["bottom", 14.5],
  ] as const
).flatMap(([valign, y]) =>
  (
    [
      ["left", 5],
      ["center", 8.5],
      ["right", 12],
    ] as const
  ).map(([align, x]) => ({ align, valign, name: `${valign}-${align}` as const, x, y }))
);

/** Each choice of borders, in Word's order, as the lines of a block of cells
 *  it draws. */
const BORDER_CHOICES = [
  ["bottom", "M4 20h16"],
  ["top", "M4 4h16"],
  ["left", "M4 4v16"],
  ["right", "M20 4v16"],
  ["none", ""],
  ["all", "M4 4h16v16H4zM12 4v16M4 12h16"],
  ["outer", "M4 4h16v16H4z"],
  ["inside", "M12 4v16M4 12h16"],
  ["insideHorizontal", "M4 12h16"],
  ["insideVertical", "M12 4v16"],
] as const satisfies readonly (readonly [BorderPreset, string])[];

/** The rules between the choices: one edge, the whole block, inside it. */
const BORDER_GROUPS: ReadonlySet<BorderPreset> = new Set(["none", "inside"]);

/** A line style and a color, and the menu that draws borders in them. The
 *  style and color are choices of the moment, not stored formatting: they
 *  parameterize whichever border the person then picks. */
export const CellBorderControls = ({
  disabled,
  onBorder,
}: {
  disabled?: boolean;
  onBorder: (preset: BorderPreset, edge: BorderEdge) => void;
}) => {
  const { t } = useTranslation("ui");
  const [line, setLine] = useState<BorderLineStyle>("thin");
  const [color, setColor] = useState("#475569");
  const drawn = (style: BorderLineStyle, width: string) => (
    <span
      aria-hidden
      className={width}
      style={{ borderTop: borderCss({ style, color: "currentColor" }) }}
    />
  );
  return (
    <>
      <RibbonRows>
        <RibbonMenu
          icon={drawn(line, "w-4")}
          label={t("cellFormat.borderStyle")}
          look="small"
          disabled={disabled}
        >
          <DropdownMenuRadioGroup value={line}>
            {BORDER_LINE_STYLES.map((style) => (
              <DropdownMenuRadioItem key={style} value={style} onSelect={() => setLine(style)}>
                <span className="w-16">{t(`cellFormat.lines.${style}`)}</span>
                {drawn(style, "w-24")}
              </DropdownMenuRadioItem>
            ))}
          </DropdownMenuRadioGroup>
        </RibbonMenu>
        <ColorTrigger
          icon={<PenLine className="size-4" />}
          label={t("cellFormat.borderColor")}
          look="small"
          value={color}
          active
          required
          disabled={disabled}
          onPick={setColor}
        />
      </RibbonRows>
      <RibbonMenu
        icon={<RibbonIcon name="borders" />}
        label={t("cellFormat.borders")}
        disabled={disabled}
      >
        {BORDER_CHOICES.map(([preset, sides]) => (
          <Fragment key={preset}>
            {BORDER_GROUPS.has(preset) ? <DropdownMenuSeparator /> : null}
            <DropdownMenuItem onSelect={() => onBorder(preset, { style: line, color })}>
              <svg viewBox="0 0 24 24" fill="none" strokeWidth="1.5" aria-hidden>
                <path
                  d="M4 4h16v16H4zM12 4v16M4 12h16"
                  strokeDasharray="1 2.5"
                  className="stroke-muted-foreground"
                />
                <path d={sides} strokeWidth="2" className="stroke-foreground" />
              </svg>
              {t(`cellFormat.border.${preset}`)}
            </DropdownMenuItem>
          </Fragment>
        ))}
      </RibbonMenu>
    </>
  );
};
