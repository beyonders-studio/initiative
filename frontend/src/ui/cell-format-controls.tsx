import {
  AlignCenter,
  AlignLeft,
  AlignRight,
  AlignVerticalJustifyCenter,
  AlignVerticalJustifyEnd,
  AlignVerticalJustifyStart,
  ArrowDownToLine,
  ArrowLeftToLine,
  ArrowRightToLine,
  ArrowUpToLine,
  Baseline,
  ChevronDown,
  Grid2x2,
  PaintBucket,
  Paintbrush,
  Square,
  SquareDashed,
  SquareDashedTopSolid,
} from "lucide-react";
import { type ReactNode, useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import {
  BORDER_LINE_STYLES,
  type BorderEdge,
  type BorderLineStyle,
  type BorderPreset,
  type CellAlign,
  type CellStyle,
  type CellStyleSpec,
  type CellVAlign,
  pickCellStyle,
  styleToCss,
} from "@/ui/cell-format";
import { ColorPickerPopover } from "@/ui/color-picker-popover";
import { host } from "@/ui/host";
import { colorCss } from "@/ui/lib/colors";
import { cn } from "@/ui/lib/utils";
import { Popover, PopoverContent, PopoverTrigger } from "@/ui/popover";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";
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
      <Button
        type="button"
        variant="ghost"
        size="icon-sm"
        disabled={disabled}
        title={label}
        className="flex-col gap-0.5"
      >
        <span aria-hidden className="flex">
          {icon}
        </span>
        <span
          aria-hidden
          className={cn("h-1 w-4 rounded-full", !(active && draft) && "border border-border")}
          style={{ backgroundColor: active ? colorCss(draft) : undefined }}
        />
      </Button>
    </ColorPickerPopover>
  );
};

/**
 * The Cell styles button, opening Excel's gallery of them by its groups, each
 * style drawn as a small cell in its own look, in the theme's Body font where
 * it names none. Picking one gives the cells that style and clears their own
 * formatting, as Excel does. Pointing at one, or moving to it with the
 * keyboard, shows it on the cells first, through `onPreview`.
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
  const id = useId();
  const current = style.style ?? "normal";
  const groups = new Map<string, CellStyleSpec[]>();
  for (const spec of host.cellStyles) {
    groups.set(spec.group, [...(groups.get(spec.group) ?? []), spec]);
  }
  // A themed style is named for its role and tint, as Excel's are:
  // "primary-20" is "20% - Primary", and "primary" the role's color itself.
  const nameOf = ({ name, group }: CellStyleSpec): string => {
    if (group !== "themed") return t(`cellStyles.names.${name}` as never) as string;
    const [role, percent] = name.split("-");
    const roleName = t(`brandRole.${role}` as never) as string;
    return percent ? t("cellStyles.themed", { percent, role: roleName }) : roleName;
  };
  return (
    <GroupPopover
      icon={<Paintbrush className="h-4 w-4" />}
      label={t("cellStyles.label")}
      disabled={disabled}
      className="max-w-[min(28rem,var(--radix-popover-content-available-width))]"
      onOpenChange={(open) => (open ? undefined : onPreview?.(null))}
    >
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
            <div className="grid grid-cols-4 gap-1">
              {specs.map((spec) => {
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
                    // Not the focus the popover gives its first style as it opens.
                    onFocus={(event) => {
                      if (event.currentTarget.matches(":focus-visible")) {
                        onPreview?.(pickCellStyle(spec.name));
                      }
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
                      ...styleToCss(spec.look),
                      fontSize: undefined,
                    }}
                  >
                    {name}
                  </button>
                );
              })}
            </div>
          </div>
        ))}
      </div>
    </GroupPopover>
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
    <div className="flex flex-wrap items-center gap-2">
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

/** A line style and colour, and the buttons that draw borders in them. The
 *  style and colour are choices of the moment, not stored formatting: they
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
  const lineLabels: Record<BorderLineStyle, string> = {
    thin: t("cellFormat.borderThin"),
    medium: t("cellFormat.borderMedium"),
    thick: t("cellFormat.borderThick"),
    dashed: t("cellFormat.borderDashed"),
    dotted: t("cellFormat.borderDotted"),
    double: t("cellFormat.borderDouble"),
  };
  const presets: { key: BorderPreset; icon: ReactNode; label: string }[] = [
    { key: "all", icon: <Grid2x2 className="h-4 w-4" />, label: t("cellFormat.borderAll") },
    { key: "outer", icon: <Square className="h-4 w-4" />, label: t("cellFormat.borderOuter") },
    { key: "top", icon: <ArrowUpToLine className="h-4 w-4" />, label: t("cellFormat.borderTop") },
    {
      key: "right",
      icon: <ArrowRightToLine className="h-4 w-4" />,
      label: t("cellFormat.borderRight"),
    },
    {
      key: "bottom",
      icon: <ArrowDownToLine className="h-4 w-4" />,
      label: t("cellFormat.borderBottom"),
    },
    {
      key: "left",
      icon: <ArrowLeftToLine className="h-4 w-4" />,
      label: t("cellFormat.borderLeft"),
    },
    { key: "none", icon: <SquareDashed className="h-4 w-4" />, label: t("cellFormat.borderNone") },
  ];
  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <Select
          value={line}
          onValueChange={(v) => setLine(v as BorderLineStyle)}
          disabled={disabled}
        >
          <SelectTrigger className="h-8 w-28" aria-label={t("cellFormat.borderStyle")}>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {BORDER_LINE_STYLES.map((s) => (
              <SelectItem key={s} value={s}>
                {lineLabels[s]}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <ColorTrigger
          icon={<SquareDashedTopSolid className="h-4 w-4" />}
          label={t("cellFormat.borderColor")}
          value={color}
          active
          required
          disabled={disabled}
          onPick={setColor}
        />
      </div>
      <div className="grid grid-cols-2 gap-1">
        {presets.map((p) => (
          <Button
            key={p.key}
            type="button"
            size="sm"
            variant="ghost"
            disabled={disabled}
            onClick={() => onBorder(p.key, { style: line, color })}
            className="h-8 justify-start gap-1.5"
          >
            {p.icon}
            <span className="truncate">{p.label}</span>
          </Button>
        ))}
      </div>
    </div>
  );
};
