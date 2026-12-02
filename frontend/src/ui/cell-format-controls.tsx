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
  Eraser,
  Grid2x2,
  PaintBucket,
  Square,
  SquareDashed,
  SquareDashedTopSolid,
} from "lucide-react";
import { type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import {
  BORDER_LINE_STYLES,
  type BorderEdge,
  type BorderLineStyle,
  type BorderPreset,
  type CellAlign,
  type CellStyle,
  type CellVAlign,
} from "@/ui/cell-format";
import { ColorPickerPopover } from "@/ui/color-picker-popover";
import { cn } from "@/ui/lib/utils";
import { Popover, PopoverContent, PopoverTrigger } from "@/ui/popover";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";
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

/** One labelled popover per related group of controls, so a toolbar stays a
 *  short row instead of a long horizontal scroll. */
export const GroupPopover = ({
  icon,
  label,
  disabled,
  children,
}: {
  icon: ReactNode;
  label: string;
  disabled?: boolean;
  children: ReactNode;
}) => (
  <Popover>
    <PopoverTrigger asChild>
      <Button type="button" size="sm" variant="ghost" disabled={disabled} className="h-8 gap-1.5">
        {icon}
        <span>{label}</span>
      </Button>
    </PopoverTrigger>
    <PopoverContent align="start" className="w-auto max-w-[18rem] p-3">
      {children}
    </PopoverContent>
  </Popover>
);

interface ColorTriggerProps {
  icon: ReactNode;
  label: string;
  value: string;
  active: boolean;
  disabled?: boolean;
  onPick: (hex: string) => void;
  /** Clear affordance is shown only when ``onClear`` is provided (it's
   *  meaningless for the border-color selector, which has no "unset"). */
  onClear?: () => void;
  clearLabel?: string;
}

// Live ticks only move the swatch here; the colour is applied once, when the
// picker closes, because applying it re-formats the whole selection.
export const ColorTrigger = ({
  icon,
  label,
  clearLabel,
  value,
  active,
  disabled,
  onPick,
  onClear,
}: ColorTriggerProps) => {
  const [draft, setDraft] = useState(value);

  // The committed value only changes externally (other clients, clear),
  // never mid-pick — so syncing the swatch here can't fight the drag.
  const [prevValue, setPrevValue] = useState(value);
  if (prevValue !== value) {
    setPrevValue(value);
    setDraft(value);
  }

  return (
    <div className="flex items-center" title={label}>
      <ColorPickerPopover
        value={value}
        onChange={setDraft}
        onChangeComplete={onPick}
        disabled={disabled}
        triggerLabel={label}
        opaque
      >
        <button
          type="button"
          disabled={disabled}
          className={cn(
            "relative flex h-8 cursor-pointer items-center gap-1.5 rounded-md border border-input bg-background px-2 hover:bg-accent",
            disabled && "pointer-events-none opacity-50",
            active && "ring-2 ring-primary"
          )}
        >
          <span className="text-muted-foreground" aria-hidden>
            {icon}
          </span>
          <span
            aria-hidden
            className="h-4 w-4 rounded-sm border border-border"
            style={{ backgroundColor: active ? draft : "transparent" }}
          />
        </button>
      </ColorPickerPopover>
      {onClear && active && !disabled && (
        <Button
          type="button"
          size="icon-sm"
          variant="ghost"
          className="h-8"
          onClick={onClear}
          aria-label={clearLabel}
        >
          <Eraser className="h-3.5 w-3.5" />
        </Button>
      )}
    </div>
  );
};

/** Text colour and fill. */
export const CellColorControls = ({ style, disabled, onChange }: CellFormatControlProps) => {
  const { t } = useTranslation("ui");
  return (
    <div className="flex flex-col gap-2">
      <ColorTrigger
        icon={<Baseline className="h-4 w-4" />}
        label={t("cellFormat.textColor")}
        value={style.color ?? "#111111"}
        active={Boolean(style.color)}
        disabled={disabled}
        onPick={(hex) => onChange({ color: hex })}
        onClear={() => onChange({ color: undefined })}
        clearLabel={t("cellFormat.clearColor")}
      />
      <ColorTrigger
        icon={<PaintBucket className="h-4 w-4" />}
        label={t("cellFormat.fill")}
        value={style.fill ?? "#fff7cc"}
        active={Boolean(style.fill)}
        disabled={disabled}
        onPick={(hex) => onChange({ fill: hex })}
        onClear={() => onChange({ fill: undefined })}
        clearLabel={t("cellFormat.clearFill")}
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

const FONT_SIZES = [10, 11, 12, 14, 16, 18, 20, 24, 28, 36];

/** The font size, showing `defaultSize` (the surface's own text size) where
 *  the format sets none. */
export const CellFontSizeSelect = ({
  style,
  disabled,
  onChange,
  defaultSize,
}: CellFormatControlProps & { defaultSize: number }) => {
  const { t } = useTranslation("ui");
  return (
    <Select
      value={String(style.fontSize ?? defaultSize)}
      onValueChange={(v) => onChange({ fontSize: Number(v) })}
      disabled={disabled}
    >
      <SelectTrigger className="h-8 w-18" aria-label={t("cellFormat.fontSize")}>
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        {FONT_SIZES.map((s) => (
          <SelectItem key={s} value={String(s)}>
            {s}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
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
