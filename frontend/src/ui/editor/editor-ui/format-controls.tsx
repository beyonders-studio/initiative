import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import {
  $createNodeSelection,
  $setSelection,
  COMMAND_PRIORITY_LOW,
  createCommand,
  type LexicalCommand,
  type NodeKey,
} from "lexical";
import { FlipHorizontal2, FlipVertical2, LockIcon, SquareIcon, UnlockIcon } from "lucide-react";
import { type ReactNode, useEffect, useEffectEvent, useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { ColorTrigger, GroupPopover } from "@/ui/cell-format-controls";
import {
  DASHES,
  dashArray,
  type Format,
  OUTLINE_POINTS,
  WRAP_MODES,
  type WrapMode,
} from "@/ui/editor/nodes/format-state";
import { Input } from "@/ui/input";
import { colorCss } from "@/ui/lib/colors";
import { numberFormat } from "@/ui/lib/intl";
import { Sheet, SheetContent, SheetHeader, SheetTitle } from "@/ui/sheet";
import { Slider } from "@/ui/slider";
import { Switch } from "@/ui/switch";
import { Textarea } from "@/ui/textarea";
import { Toggle } from "@/ui/toggle";
import { ToggleGroup, ToggleGroupItem } from "@/ui/toggle-group";

/** A change to a shape's or a picture's format, its size with it. With
 *  `commit` false it is only shown, as a slider is dragged; with it, it is
 *  one step to undo. */
export type FormatChange = (
  patch: Partial<Format & { width: number; height: number }>,
  commit?: boolean
) => void;

/** Asks the picture or shape with this key for its alt text, as the
 *  right-click menu's Edit Alt Text does. */
export const EDIT_ALT_TEXT_COMMAND: LexicalCommand<NodeKey> =
  createCommand("EDIT_ALT_TEXT_COMMAND");

/** Selects the picture or shape `nodeKey` and calls `open`, to open its
 *  Format panel at its alt text, when `EDIT_ALT_TEXT_COMMAND` asks for it. */
export function useEditAltText(nodeKey: NodeKey, open: () => void) {
  const [editor] = useLexicalComposerContext();
  const onAsked = useEffectEvent(open);
  useEffect(
    () =>
      editor.registerCommand(
        EDIT_ALT_TEXT_COMMAND,
        (key) => {
          if (key !== nodeKey) return false;
          // Its panel is for it while it is the one selected.
          const selection = $createNodeSelection();
          selection.add(nodeKey);
          $setSelection(selection);
          onAsked();
          return true;
        },
        COMMAND_PRIORITY_LOW
      ),
    [editor, nodeKey]
  );
}

/** A line as long as an option, `width` px wide, dashed as `dash` is. Its
 *  toggle leaves it this size (`[&_svg]:size-auto`) rather than an icon's. */
const LineSample = ({ width, dash = "solid" }: { width: number; dash?: Format["dash"] }) => (
  <svg aria-hidden width={48} height={10} className="overflow-visible">
    <line
      x1={0}
      y1={5}
      x2={48}
      y2={5}
      stroke="currentColor"
      strokeWidth={width}
      strokeDasharray={dashArray(dash, width)}
    />
  </svg>
);

/** The heading over a group of the outline's options, as the shape gallery
 *  heads its groups; the group is labelled by its `id`. */
export const GroupHeading = ({ id, children }: { id: string; children: ReactNode }) => (
  <p id={id} className="font-medium text-muted-foreground text-xs">
    {children}
  </p>
);

/**
 * The outline of a shape or the border of a picture: its color, its weight
 * and its dashes, each weight and dash drawn as the line it makes. What else
 * the outline has, a line's arrowheads, comes as `children`.
 */
export function OutlinePopover({
  label,
  format,
  outlined,
  onChange,
  children,
}: {
  label: string;
  format: Format;
  /** Drawn as the outlined buttons beside it are (`GroupPopover`). */
  outlined?: boolean;
  onChange: FormatChange;
  children?: ReactNode;
}) {
  const { t } = useTranslation("editor");
  const id = useId();
  const points = (width: number) => Math.round(width * 0.75 * 100) / 100;
  return (
    <GroupPopover
      label={label}
      outlined={outlined}
      icon={
        <span className="flex flex-col items-center gap-0.5">
          <SquareIcon className="size-4" />
          <span
            aria-hidden
            className="h-1 w-4 rounded-full border border-border"
            style={{ backgroundColor: colorCss(format.outline) }}
          />
        </span>
      }
    >
      <div className="grid gap-3">
        <div className="flex items-center gap-2 text-sm">
          <ColorTrigger
            icon={<SquareIcon className="size-4" />}
            label={t("outlineColor")}
            value={format.outline}
            active={Boolean(format.outline)}
            onPick={(outline) => onChange({ outline })}
          />
          {t("outlineColor")}
        </div>
        <div className="grid gap-1">
          <GroupHeading id={`${id}-weight`}>{t("outlineWeight")}</GroupHeading>
          <ToggleGroup
            type="single"
            aria-labelledby={`${id}-weight`}
            className="grid justify-stretch"
            value={String(points(format.outlineWidth))}
            onValueChange={(value) => value && onChange({ outlineWidth: (Number(value) * 4) / 3 })}
          >
            {OUTLINE_POINTS.map((point) => (
              <ToggleGroupItem
                key={point}
                value={String(point)}
                size="sm"
                className="justify-between gap-3 [&_svg]:size-auto"
              >
                <LineSample width={(point * 4) / 3} />
                <span className="text-xs tabular-nums">
                  {t("outlinePoints", { points: numberFormat().format(point) })}
                </span>
              </ToggleGroupItem>
            ))}
          </ToggleGroup>
        </div>
        <div className="grid gap-1">
          <GroupHeading id={`${id}-dashes`}>{t("outlineDashes")}</GroupHeading>
          <ToggleGroup
            type="single"
            aria-labelledby={`${id}-dashes`}
            className="grid grid-cols-2"
            value={format.dash}
            onValueChange={(dash) => dash && onChange({ dash: dash as Format["dash"] })}
          >
            {DASHES.map((dash) => (
              <ToggleGroupItem
                key={dash}
                value={dash}
                size="sm"
                aria-label={t(`dashes.${dash}`)}
                className="[&_svg]:size-auto"
              >
                <LineSample width={2} dash={dash} />
              </ToggleGroupItem>
            ))}
          </ToggleGroup>
        </div>
        {children}
      </div>
    </GroupPopover>
  );
}

/** Each layout as a word processor's menu draws it: lines of text and the
 *  picture among them, beside them, under them or over them. */
const WRAP_DRAWINGS: Record<WrapMode, ReactNode> = {
  inline: (
    <>
      <path d="M3 4h18M14 16h7M3 20h18" />
      <rect x="3" y="8" width="8" height="8" rx="1" />
    </>
  ),
  left: (
    <>
      <rect x="3" y="4" width="8" height="8" rx="1" />
      <path d="M14 4h7M14 8h7M14 12h7M3 16h18M3 20h18" />
    </>
  ),
  right: (
    <>
      <rect x="13" y="4" width="8" height="8" rx="1" />
      <path d="M3 4h7M3 8h7M3 12h7M3 16h18M3 20h18" />
    </>
  ),
  behind: (
    <>
      <rect x="6" y="6" width="12" height="12" rx="1" fill="currentColor" opacity={0.3} />
      <path d="M3 4h18M3 9h18M3 14h18M3 19h18" />
    </>
  ),
  front: (
    <>
      <path d="M3 4h18M3 9h18M3 14h18M3 19h18" />
      <rect x="6" y="6" width="12" height="12" rx="1" fill="currentColor" />
    </>
  ),
};

/** How text wraps around a picture or a shape, drawn as an icon. */
export const WrapIcon = ({ mode }: { mode: WrapMode }) => (
  <svg
    aria-hidden
    viewBox="0 0 24 24"
    className="size-4"
    fill="none"
    stroke="currentColor"
    strokeWidth={2}
    strokeLinecap="round"
  >
    {WRAP_DRAWINGS[mode]}
  </svg>
);

/** The ways text can wrap around a picture or a shape, the one in force
 *  checked; greyed out, saying why, where it can only be in line. */
export function WrapChoices({
  value,
  canWrap,
  onChange,
}: {
  value: WrapMode;
  canWrap: boolean;
  onChange: (mode: WrapMode) => void;
}) {
  const { t } = useTranslation("editor");
  const id = useId();
  return (
    <div className="grid gap-2">
      {canWrap ? null : (
        <p id={id} className="max-w-60 text-muted-foreground text-xs">
          {t("wrap.nested")}
        </p>
      )}
      <ToggleGroup
        type="single"
        aria-label={t("wrap.label")}
        aria-describedby={canWrap ? undefined : id}
        disabled={!canWrap}
        className="grid justify-stretch"
        value={value}
        onValueChange={(mode) => mode && onChange(mode as WrapMode)}
      >
        {WRAP_MODES.map((mode) => (
          <ToggleGroupItem key={mode} value={mode} size="sm" className="justify-start">
            <WrapIcon mode={mode} />
            {t(`wrap.${mode}`)}
          </ToggleGroupItem>
        ))}
      </ToggleGroup>
    </div>
  );
}

/** The floating bar's button for how text wraps around what it is over. */
export const WrapPopover = ({
  value,
  outlined,
  ...choices
}: Parameters<typeof WrapChoices>[0] & { outlined?: boolean }) => {
  const { t } = useTranslation("editor");
  return (
    <GroupPopover label={t("wrap.label")} outlined={outlined} icon={<WrapIcon mode={value} />}>
      <WrapChoices value={value} {...choices} />
    </GroupPopover>
  );
};

/** A number typed in, kept when it is left or Enter is pressed, its `unit`
 *  after it. */
const NumberField = ({
  label,
  value,
  min,
  unit,
  onCommit,
}: {
  label: string;
  value: number;
  min?: number;
  unit?: string;
  onCommit: (value: number) => void;
}) => {
  const id = useId();
  const [draft, setDraft] = useState<string | null>(null);
  const commit = () => {
    const typed = Number(draft);
    setDraft(null);
    if (draft?.trim() && Number.isFinite(typed) && (min === undefined || typed >= min)) {
      onCommit(typed);
    }
  };
  return (
    <div className="grid gap-1.5">
      <label htmlFor={id} className="font-medium text-sm">
        {label}
      </label>
      {/* On the number's baseline, so a degree sits as it does after one. */}
      <div className="flex items-baseline gap-1.5">
        <Input
          id={id}
          type="number"
          inputMode="decimal"
          min={min}
          aria-describedby={unit ? `${id}-unit` : undefined}
          value={draft ?? String(Math.round(value * 100) / 100)}
          onChange={(event) => setDraft(event.target.value)}
          onBlur={commit}
          onKeyDown={(event) => {
            if (event.key === "Enter") commit();
          }}
        />
        {unit ? (
          <span id={`${id}-unit`} className="text-muted-foreground text-sm">
            {unit}
          </span>
        ) : null}
      </div>
    </div>
  );
};

/**
 * The Format panel of a shape or a picture: its exact size, which can keep
 * its proportions; how it is turned and flipped; how text wraps around it,
 * and where one behind or in front of the text sits; how see-through it is;
 * its shadow; and its alt text. Each change is one step to undo; the
 * slider's is shown as it is dragged and kept when it is let go.
 */
export function FormatPanel({
  open,
  onOpenChange,
  format,
  width,
  height,
  transparencyLabel,
  proportional = false,
  canWrap,
  onWrap,
  onChange,
}: {
  /** Whether it shows; `"altText"` shows it with its alt text in focus. */
  open: boolean | "altText";
  onOpenChange: (open: boolean) => void;
  format: Format;
  width: number;
  height: number;
  /** What its transparency is called: a shape's fill's, or a picture's. */
  transparencyLabel: string;
  /** It always keeps its proportions, its lock on for good. */
  proportional?: boolean;
  /** Text can wrap around it where it is. */
  canWrap: boolean;
  /** Lays it out another way, where it is now. */
  onWrap: (mode: WrapMode) => void;
  onChange: FormatChange;
}) {
  const { t } = useTranslation("editor");
  const ids = useId();
  const [altText, setAltText] = useState<string | null>(null);
  const transparency = Math.round((1 - format.fillOpacity) * 100);
  const { wrap } = format;
  const layered = wrap && "x" in wrap ? wrap : null;
  const size = (side: "width" | "height", value: number) => {
    const ratio = width / height;
    // Each side stays at least 1 px, however thin the other makes it.
    const other = (length: number) => Math.max(1, Math.round(length));
    onChange(
      side === "width"
        ? { width: value, ...(format.lockAspect ? { height: other(value / ratio) } : {}) }
        : { height: value, ...(format.lockAspect ? { width: other(value * ratio) } : {}) }
    );
  };
  return (
    <Sheet modal={false} open={Boolean(open)} onOpenChange={onOpenChange}>
      <SheetContent
        aria-describedby={undefined}
        className="flex flex-col gap-5 overflow-y-auto"
        // It stays open while the shape is dragged or turned on the page.
        onInteractOutside={(event) => event.preventDefault()}
      >
        <SheetHeader>
          <SheetTitle>{t("format")}</SheetTitle>
        </SheetHeader>
        <section className="grid gap-2">
          <h3 className="font-semibold text-sm">{t("formatPanel.size")}</h3>
          <div className="flex items-end gap-2">
            <NumberField
              label={t("formatPanel.width")}
              value={width}
              min={1}
              onCommit={(value) => size("width", value)}
            />
            <NumberField
              label={t("formatPanel.height")}
              value={height}
              min={1}
              onCommit={(value) => size("height", value)}
            />
            <Toggle
              aria-label={t("formatPanel.lockAspect")}
              title={t("formatPanel.lockAspect")}
              pressed={format.lockAspect}
              disabled={proportional}
              onPressedChange={(lockAspect) => onChange({ lockAspect })}
            >
              {format.lockAspect ? <LockIcon /> : <UnlockIcon />}
            </Toggle>
          </div>
          <div className="flex items-end gap-2">
            <NumberField
              label={t("formatPanel.rotation")}
              value={format.rotation}
              unit={t("formatPanel.degrees")}
              onCommit={(rotation) => onChange({ rotation: ((rotation % 360) + 360) % 360 })}
            />
            <Toggle
              aria-label={t("formatPanel.flipHorizontal")}
              title={t("formatPanel.flipHorizontal")}
              pressed={format.flipHorizontal}
              onPressedChange={(flipHorizontal) => onChange({ flipHorizontal })}
            >
              <FlipHorizontal2 />
            </Toggle>
            <Toggle
              aria-label={t("formatPanel.flipVertical")}
              title={t("formatPanel.flipVertical")}
              pressed={format.flipVertical}
              onPressedChange={(flipVertical) => onChange({ flipVertical })}
            >
              <FlipVertical2 />
            </Toggle>
          </div>
        </section>
        <section className="grid gap-2">
          <h3 className="font-semibold text-sm">{t("wrap.label")}</h3>
          <WrapChoices value={wrap?.mode ?? "inline"} canWrap={canWrap} onChange={onWrap} />
          {layered ? (
            <div className="flex items-end gap-2">
              <NumberField
                label={t("wrap.fromLeft")}
                value={layered.x}
                min={0}
                unit={t("wrap.px")}
                onCommit={(x) =>
                  onChange({ wrap: { ...layered, x: Math.min(Math.round(x), 10_000) } })
                }
              />
              <NumberField
                label={t("wrap.fromLine")}
                value={layered.y}
                unit={t("wrap.px")}
                onCommit={(y) =>
                  onChange({
                    wrap: { ...layered, y: Math.min(Math.max(Math.round(y), -10_000), 10_000) },
                  })
                }
              />
            </div>
          ) : null}
        </section>
        <section className="grid gap-2">
          <div className="flex items-center justify-between text-sm">
            <span className="font-medium">{transparencyLabel}</span>
            <span className="text-muted-foreground tabular-nums">
              {numberFormat(undefined, { style: "percent" }).format(transparency / 100)}
            </span>
          </div>
          <Slider
            value={[transparency]}
            min={0}
            max={100}
            step={1}
            thumbLabel={transparencyLabel}
            onValueChange={([next]) => onChange({ fillOpacity: 1 - next / 100 }, false)}
            onValueCommit={([next]) => onChange({ fillOpacity: 1 - next / 100 })}
          />
        </section>
        <div className="flex items-center gap-2">
          <Switch
            id={`${ids}-shadow`}
            checked={format.shadow}
            onCheckedChange={(shadow) => onChange({ shadow })}
          />
          <label htmlFor={`${ids}-shadow`} className="font-medium text-sm">
            {t("formatPanel.shadow")}
          </label>
        </div>
        <div className="grid gap-1.5">
          <label htmlFor={`${ids}-alt`} className="font-medium text-sm">
            {t("formatPanel.altText")}
          </label>
          <Textarea
            id={`${ids}-alt`}
            autoFocus={open === "altText"}
            placeholder={t("formatPanel.altTextHint")}
            value={altText ?? format.altText}
            onChange={(event) => setAltText(event.target.value)}
            onBlur={() => {
              if (altText !== null && altText !== format.altText) onChange({ altText });
              setAltText(null);
            }}
          />
        </div>
      </SheetContent>
    </Sheet>
  );
}
