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
import { DASHES, dashArray, type Format, OUTLINE_POINTS } from "@/ui/editor/nodes/format-state";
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
 * its proportions; how it is turned and flipped; how see-through it is; its
 * shadow; and its alt text. Each change is one step to undo; the slider's is
 * shown as it is dragged and kept when it is let go.
 */
export function FormatPanel({
  open,
  onOpenChange,
  format,
  width,
  height,
  transparencyLabel,
  proportional = false,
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
  onChange: FormatChange;
}) {
  const { t } = useTranslation("editor");
  const ids = useId();
  const [altText, setAltText] = useState<string | null>(null);
  const transparency = Math.round((1 - format.fillOpacity) * 100);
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
