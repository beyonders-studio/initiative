import { createCommand, type LexicalCommand, type NodeKey } from "lexical";
import {
  AlignCenterHorizontal,
  AlignCenterVertical,
  AlignEndHorizontal,
  AlignEndVertical,
  AlignStartHorizontal,
  AlignStartVertical,
  ArrowDown,
  ArrowLeft,
  ArrowRight,
  ArrowUp,
  FlipHorizontal2,
  FlipVertical2,
  LockIcon,
  RotateCw,
  SquareIcon,
  UnlockIcon,
} from "lucide-react";
import { type ReactNode, useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import { ButtonGroup } from "@/ui/button-group";
import { ColorTrigger, GroupPopover } from "@/ui/cell-format-controls";
import { ColorSwatches } from "@/ui/color-picker-popover";
import { EDGES, type Edge, type ObjectFormat } from "@/ui/editor/layers";
import {
  DASHES,
  DISTANCE_LIMIT,
  DISTANCES,
  dashArray,
  type Format,
  LINE_END_TYPES,
  type LineEnd,
  OUTLINE_POINTS,
  type WrapMode,
} from "@/ui/editor/nodes/format-state";
import { type EditorAction, useWrapActions } from "@/ui/editor/plugins/toolbar/toolbar-actions";
import { Input } from "@/ui/input";
import { colorCss } from "@/ui/lib/colors";
import { numberFormat } from "@/ui/lib/intl";
import { useLengthUnit } from "@/ui/lib/length";
import { cn } from "@/ui/lib/utils";
import { drawPreset } from "@/ui/preset-shapes";
import { Slider } from "@/ui/slider";
import { Textarea } from "@/ui/textarea";
import { Toggle } from "@/ui/toggle";
import { ToggleGroup, ToggleGroupItem } from "@/ui/toggle-group";

/** A change to a shape's or a picture's format, its size with it. With
 *  `commit` false it is only shown, as a slider is dragged; with it, it is
 *  one step to undo. */
export type FormatChange = (patch: Partial<ObjectFormat>, commit?: boolean) => void;

/** Opens the photo editor on the picture with this key. */
export const EDIT_PICTURE_COMMAND: LexicalCommand<NodeKey> = createCommand("EDIT_PICTURE_COMMAND");

/** A line as long as an option, `width` px wide, dashed as `dash` is. Its
 *  toggle leaves it this size (`[&_svg]:size-auto`) rather than an icon's. */
const LineSample = ({
  width,
  dash = "solid",
  length = 48,
}: {
  width: number;
  dash?: Format["dash"];
  length?: number;
}) => (
  <svg aria-hidden width={length} height={10} className="overflow-visible">
    <line
      x1={0}
      y1={5}
      x2={length}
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

/** The dashes an outline can have, each drawn as the line it makes. */
const DashChoices = ({
  labelledBy,
  dash: now,
  onChange,
}: {
  labelledBy: string;
  /** None where what is selected has different ones. */
  dash: Format["dash"] | null;
  onChange: FormatChange;
}) => {
  const { t } = useTranslation("editor");
  return (
    <ToggleGroup
      type="single"
      aria-labelledby={labelledBy}
      className="grid grid-cols-2"
      value={now ?? ""}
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
  );
};

/** A line's arrowheads, at its start and at its end side by side, each drawn
 *  on a short line as it would end. */
export const LineEnds = ({
  format,
  varies = [],
  onChange,
}: {
  format: Format;
  varies?: Formatted["varies"];
  onChange: FormatChange;
}) => {
  const { t } = useTranslation("editor");
  const id = useId();
  const ends = (["headEnd", "tailEnd"] as const).map((end) => (
    <div key={end} className="grid content-start gap-1">
      <GroupHeading id={`${id}-${end}`}>
        {t(end === "headEnd" ? "arrowStart" : "arrowEnd")}
      </GroupHeading>
      <ToggleGroup
        type="single"
        aria-labelledby={`${id}-${end}`}
        className="grid grid-cols-2"
        value={varies.includes(end) ? "" : (format[end]?.type ?? "none")}
        onValueChange={(type) =>
          type &&
          onChange({
            [end]:
              type === "none"
                ? null
                : { width: "med", length: "med", ...format[end], type: type as LineEnd["type"] },
          })
        }
      >
        {(["none", ...LINE_END_TYPES] as const).map((type) => {
          const sample = drawPreset("line", 40, 0, {
            [end]: type === "none" ? null : { type, width: "med", length: "med" },
          });
          const { x, width } = sample.bounds;
          return (
            <ToggleGroupItem
              key={type}
              value={type}
              size="sm"
              aria-label={t(`lineEnds.${type}`)}
              className="[&_svg]:size-auto"
            >
              <svg aria-hidden width={40} height={12} viewBox={`${x} -6 ${width} 12`}>
                <path d={sample.paths[0].d} stroke="currentColor" strokeWidth={1.5} />
                {sample.markers.map((marker, index) => (
                  <path
                    key={index}
                    d={marker.d}
                    fill={marker.paint === "fill" ? "currentColor" : "none"}
                    stroke={marker.paint === "stroke" ? "currentColor" : "none"}
                    strokeWidth={1.5}
                  />
                ))}
              </svg>
            </ToggleGroupItem>
          );
        })}
      </ToggleGroup>
    </div>
  ));
  return <div className="grid grid-cols-2 gap-3">{ends}</div>;
};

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
          <DashChoices labelledBy={`${id}-dashes`} dash={format.dash} onChange={onChange} />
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
  topAndBottom: (
    <>
      <path d="M3 3h18M3 21h18" />
      <rect x="7" y="7" width="10" height="10" rx="1" />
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

const DISTANCE_SIGNS = {
  distT: <ArrowUp />,
  distR: <ArrowRight />,
  distB: <ArrowDown />,
  distL: <ArrowLeft />,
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

/** The ways text can wrap around what is selected, the one in force checked;
 *  greyed out, saying why, where it can only be in line. Each is a row, or
 *  with `tiles` a tile under its drawing. */
export function WrapChoices({
  actions,
  tiles = false,
}: {
  actions: readonly EditorAction[];
  tiles?: boolean;
}) {
  const { t } = useTranslation("editor");
  const id = useId();
  const closed = actions.some(({ disabled }) => disabled);
  return (
    <div className="grid gap-2">
      {closed ? (
        <p id={id} className="max-w-60 text-muted-foreground text-xs">
          {t("wrap.nested")}
        </p>
      ) : null}
      <ToggleGroup
        type="single"
        aria-label={t("wrap.label")}
        aria-describedby={closed ? id : undefined}
        disabled={closed}
        className={cn("grid items-stretch justify-stretch", tiles && "grid-cols-3")}
        value={actions.find(({ active }) => active)?.id ?? ""}
        onValueChange={(id) => actions.find((action) => action.id === id)?.run()}
      >
        {actions.map(({ id, label, icon }) => (
          <ToggleGroupItem
            key={id}
            value={id}
            size="sm"
            className={
              tiles
                ? "h-auto flex-col gap-1 whitespace-normal border px-1 py-2 text-center text-xs leading-tight [&_svg]:size-6"
                : "justify-start"
            }
          >
            {icon}
            {label}
          </ToggleGroupItem>
        ))}
      </ToggleGroup>
    </div>
  );
}

/** The bar's button for how text wraps around what is selected. */
export const WrapPopover = () => {
  const { t } = useTranslation("editor");
  const actions = useWrapActions();
  if (!actions) return null;
  const now = actions.find(({ active }) => active);
  return (
    <GroupPopover label={t("wrap.label")} icon={now?.icon ?? <WrapIcon mode="inline" />}>
      <WrapChoices actions={actions} />
    </GroupPopover>
  );
};

/** A number typed in, kept when it is left or Enter is pressed, its `unit`
 *  after it and `sign` before it. */
const NumberField = ({
  label,
  sign,
  value,
  min,
  step = 1,
  unit,
  disabled,
  onCommit,
}: {
  label: string;
  /** What stands for its name in the box: a letter or an icon. */
  sign: ReactNode;
  value: number;
  min?: number;
  step?: number;
  unit: string;
  disabled?: boolean;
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
    <div
      title={label}
      className="flex h-9 min-w-0 flex-1 items-center gap-1 rounded-md border bg-background px-2 text-sm focus-within:ring-2 focus-within:ring-ring"
    >
      <span aria-hidden className="text-muted-foreground text-xs [&_svg]:size-3.5">
        {sign}
      </span>
      <Input
        id={id}
        type="number"
        inputMode="decimal"
        aria-label={label}
        aria-describedby={`${id}-unit`}
        min={min}
        step={step}
        disabled={disabled}
        className="h-full min-w-0 flex-1 border-0 bg-transparent px-1 shadow-none [appearance:textfield] focus-visible:ring-0 [&::-webkit-inner-spin-button]:appearance-none"
        value={draft ?? String(Math.round(value * 100) / 100)}
        onChange={(event) => setDraft(event.target.value)}
        onBlur={commit}
        onKeyDown={(event) => {
          if (event.key === "Enter") commit();
        }}
      />
      <span id={`${id}-unit`} className="text-muted-foreground text-xs">
        {unit}
      </span>
    </div>
  );
};

const EDGE_ICONS = {
  left: AlignStartVertical,
  center: AlignCenterVertical,
  right: AlignEndVertical,
  top: AlignStartHorizontal,
  middle: AlignCenterHorizontal,
  bottom: AlignEndHorizontal,
};

/** Buttons that line things up along `edges`. */
const EdgeButtons = ({
  label,
  edges,
  words,
  onPick,
}: {
  label: string;
  edges: readonly Edge[];
  words: "edges" | "onPage";
  onPick: (edge: Edge) => void;
}) => {
  const { t } = useTranslation("editor");
  return (
    <ButtonGroup aria-label={label} className="w-full">
      {edges.map((edge) => {
        const Icon = EDGE_ICONS[edge];
        const name = t(`formatPanel.${words}.${edge}` as "formatPanel.edges.left");
        return (
          <Button
            key={edge}
            type="button"
            variant="outline"
            size="sm"
            className="flex-1 px-0"
            aria-label={name}
            title={name}
            onClick={() => onPick(edge)}
          >
            <Icon className="size-4" />
          </Button>
        );
      })}
    </ButtonGroup>
  );
};

const Section = ({ title, children }: { title: string; children: ReactNode }) => {
  const id = useId();
  return (
    <section aria-labelledby={id} className="grid gap-2">
      <h3 id={id} className="font-semibold text-sm">
        {title}
      </h3>
      {children}
    </section>
  );
};

/** What the Format tab is about. */
export interface Formatted {
  /** How the first of them is formatted, which what is picked changes on all
   *  of them. */
  format: ObjectFormat;
  /** What of it is not the same on all of them. */
  varies: readonly (keyof ObjectFormat)[];
  /** How many there are. */
  count: number;
  /** Any of them has an outline. */
  outlined: boolean;
  /** Among them, shapes a fill shows in, a line or a connector, and pictures. */
  filled: boolean;
  lines: boolean;
  pictures: boolean;
  /** Where one alone behind or in front of the text is. */
  place: { x: number; y?: number } | null;
  /** Several, or a group, all out of the text: they line up together. */
  together: boolean;
  /** Its drawing, small, `shadowed` or not. */
  sample: (shadowed: boolean) => ReactNode;
}

/**
 * The Format tab: the fill and outline of what is selected, how text wraps
 * around it, its size and place, its effects and its alt text, each shown as
 * what it does. Each change is one step to undo; the slider's is shown as it
 * is dragged and kept when it is let go.
 */
export function FormatPanel({
  about: { format, varies, count, outlined, filled, lines, pictures, place, together, sample },
  wraps,
  arrange,
  altTextFocused,
  onLineUp,
  onChange,
}: {
  about: Formatted;
  wraps: readonly EditorAction[];
  /** Group and Ungroup, where either can be used. */
  arrange: readonly EditorAction[];
  /** Opened to write the alt text. */
  altTextFocused?: boolean;
  onLineUp: (edge: Edge) => void;
  onChange: FormatChange;
}) {
  const { t } = useTranslation("editor");
  const id = useId();
  const unit = useLengthUnit();
  const [altText, setAltText] = useState<string | null>(null);
  const transparency = Math.round((1 - format.fillOpacity) * 100);
  const points = Math.round(format.outlineWidth * 0.75 * 100) / 100;
  // The unit alone, as a number is shown with it.
  const sign = unit.format(0).replace(/[\d\s]/g, "");
  const only = count === 1;
  const size = (side: "width" | "height", value: number) => {
    const ratio = format.width / format.height;
    const px = value * unit.px;
    onChange(
      side === "width"
        ? { width: px, ...(format.lockAspect ? { height: px / ratio } : {}) }
        : { height: px, ...(format.lockAspect ? { width: px * ratio } : {}) }
    );
  };
  const put = (at: Partial<{ x: number; y: number }>) => {
    const { wrap } = format;
    if (!wrap || !("x" in wrap)) return;
    const x = Math.round(at.x === undefined ? wrap.x : at.x * unit.px);
    const across = { ...wrap, x: Math.min(Math.max(x, 0), 10_000) };
    if (!("y" in across)) return onChange({ wrap: across });
    const y = Math.round(at.y === undefined ? across.y : at.y * unit.px);
    onChange({ wrap: { ...across, y: Math.min(Math.max(y, -10_000), 10_000) } });
  };
  const { wrap } = format;
  // The sides text is on: at an edge, one side alone.
  const near =
    only && wrap && !("y" in wrap) && !wraps.some(({ disabled }) => disabled)
      ? { ...DISTANCES, ...wrap }
      : null;
  const sides =
    near &&
    {
      left: ["distT", "distR", "distB"] as const,
      right: ["distT", "distB", "distL"] as const,
      topAndBottom: ["distT", "distB"] as const,
    }[near.mode];
  const keepAway = (side: keyof typeof DISTANCES, value: number) => {
    if (!wrap || "y" in wrap) return;
    const px = Math.min(Math.round(value * unit.px), DISTANCE_LIMIT);
    // Beside it, the same whichever edge it goes to.
    const beside = side === "distL" || side === "distR";
    onChange({ wrap: { ...wrap, ...(beside ? { distL: px, distR: px } : { [side]: px }) } });
  };
  return (
    <div className="flex flex-col gap-5">
      {arrange.length ? (
        <div className="flex gap-2">
          {arrange.map(({ id, icon, label, run }) => (
            <Button
              key={id}
              type="button"
              variant="outline"
              size="sm"
              className="flex-1"
              onClick={run}
            >
              {icon}
              {label}
            </Button>
          ))}
        </div>
      ) : null}
      {together ? (
        <Section title={t("formatPanel.lineUp")}>
          <EdgeButtons
            label={t("formatPanel.lineUp")}
            edges={EDGES}
            words="edges"
            onPick={onLineUp}
          />
        </Section>
      ) : null}
      {filled ? (
        <Section title={t("shapeFill")}>
          <ColorSwatches
            label={t("shapeFill")}
            value={format.fill}
            onPick={(fill) => onChange({ fill })}
          />
        </Section>
      ) : null}
      <Section title={t(pictures ? "pictureBorder" : "shapeOutline")}>
        <ColorSwatches
          label={t("outlineColor")}
          value={format.outline}
          onPick={(outline) => onChange({ outline })}
        />
        {outlined || lines ? (
          <>
            <ToggleGroup
              type="single"
              aria-label={t("outlineWeight")}
              className="grid grid-cols-7"
              value={varies.includes("outlineWidth") ? "" : String(points)}
              onValueChange={(value) =>
                value && onChange({ outlineWidth: (Number(value) * 4) / 3 })
              }
            >
              {OUTLINE_POINTS.map((point) => {
                const name = t("outlinePoints", { points: numberFormat().format(point) });
                return (
                  <ToggleGroupItem
                    key={point}
                    value={String(point)}
                    size="sm"
                    aria-label={name}
                    title={name}
                    className="min-w-0 px-0 [&_svg]:size-auto"
                  >
                    <LineSample width={(point * 4) / 3} length={20} />
                  </ToggleGroupItem>
                );
              })}
            </ToggleGroup>
            <span id={`${id}-dashes`} className="sr-only">
              {t("outlineDashes")}
            </span>
            <DashChoices
              labelledBy={`${id}-dashes`}
              dash={varies.includes("dash") ? null : format.dash}
              onChange={onChange}
            />
          </>
        ) : null}
        {lines ? <LineEnds format={format} varies={varies} onChange={onChange} /> : null}
      </Section>
      <Section title={t("wrap.label")}>
        <WrapChoices tiles actions={wraps} />
        {near && sides ? (
          <fieldset className="grid gap-1">
            <legend className="mb-1 text-sm">{t("wrap.distance")}</legend>
            <div className="flex items-center gap-2">
              {sides.map((side) => (
                <NumberField
                  key={side}
                  label={t(`wrap.${side}`)}
                  sign={DISTANCE_SIGNS[side]}
                  value={near[side] / unit.px}
                  min={0}
                  step={unit.step}
                  unit={sign}
                  onCommit={(value) => keepAway(side, value)}
                />
              ))}
            </div>
          </fieldset>
        ) : null}
      </Section>
      {only ? (
        <Section title={t("formatPanel.sizeAndPosition")}>
          <div className="flex items-center gap-2">
            <NumberField
              label={t("formatPanel.width")}
              sign={t("formatPanel.widthSign")}
              value={format.width / unit.px}
              min={0.01}
              step={unit.step}
              unit={sign}
              onCommit={(value) => size("width", value)}
            />
            <NumberField
              label={t("formatPanel.height")}
              sign={t("formatPanel.heightSign")}
              value={format.height / unit.px}
              min={0.01}
              step={unit.step}
              unit={sign}
              onCommit={(value) => size("height", value)}
            />
            <Toggle
              aria-label={t("formatPanel.lockAspect")}
              title={t("formatPanel.lockAspect")}
              pressed={format.lockAspect === true}
              onPressedChange={(lockAspect) => onChange({ lockAspect })}
            >
              {format.lockAspect ? <LockIcon /> : <UnlockIcon />}
            </Toggle>
          </div>
          {place ? (
            <>
              <div className="flex items-center gap-2">
                <NumberField
                  label={t("wrap.fromLeft")}
                  sign={t("formatPanel.leftSign")}
                  value={place.x / unit.px}
                  min={0}
                  step={unit.step}
                  unit={sign}
                  onCommit={(x) => put({ x })}
                />
                {place.y === undefined ? null : (
                  <NumberField
                    label={t("wrap.fromLine")}
                    sign={t("formatPanel.lineSign")}
                    value={place.y / unit.px}
                    step={unit.step}
                    unit={sign}
                    onCommit={(y) => put({ y })}
                  />
                )}
              </div>
              <EdgeButtons
                label={t("formatPanel.onPageLabel")}
                edges={["left", "center", "right"]}
                words="onPage"
                onPick={onLineUp}
              />
            </>
          ) : null}
          <div className="flex items-center gap-2">
            <NumberField
              label={t("formatPanel.rotation")}
              sign={<RotateCw />}
              value={format.rotation}
              unit={t("formatPanel.degrees")}
              onCommit={(rotation) => onChange({ rotation: ((rotation % 360) + 360) % 360 })}
            />
            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              aria-label={t("formatPanel.quarterTurn")}
              title={t("formatPanel.quarterTurn")}
              onClick={() => onChange({ rotation: (format.rotation + 90) % 360 })}
            >
              <RotateCw />
            </Button>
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
        </Section>
      ) : null}
      <Section title={t("formatPanel.effects")}>
        <div className="flex items-center gap-3 text-sm">
          <span>{t("formatPanel.transparency")}</span>
          <Slider
            className="flex-1"
            value={[transparency]}
            min={0}
            max={100}
            step={1}
            thumbLabel={t("formatPanel.transparency")}
            onValueChange={([next]) => onChange({ fillOpacity: 1 - next / 100 }, false)}
            onValueCommit={([next]) => onChange({ fillOpacity: 1 - next / 100 })}
          />
          <span className="w-10 text-right text-muted-foreground tabular-nums">
            {numberFormat(undefined, { style: "percent" }).format(transparency / 100)}
          </span>
        </div>
        <ToggleGroup
          type="single"
          aria-label={t("formatPanel.shadow")}
          className="grid grid-cols-2"
          value={varies.includes("shadow") ? "" : format.shadow ? "shadow" : "none"}
          onValueChange={(value) => value && onChange({ shadow: value === "shadow" })}
        >
          {([false, true] as const).map((shadowed) => (
            <ToggleGroupItem
              key={String(shadowed)}
              value={shadowed ? "shadow" : "none"}
              className="h-auto flex-col gap-1 border py-2 text-xs [&_svg]:size-auto"
            >
              {sample(shadowed)}
              {t(shadowed ? "formatPanel.shadow" : "formatPanel.noShadow")}
            </ToggleGroupItem>
          ))}
        </ToggleGroup>
      </Section>
      {only ? (
        <div className="grid gap-2">
          <label htmlFor={`${id}-alt`} className="font-semibold text-sm">
            {t("formatPanel.altText")}
          </label>
          <Textarea
            id={`${id}-alt`}
            autoFocus={altTextFocused}
            placeholder={t("formatPanel.altTextHint")}
            value={altText ?? format.altText}
            onChange={(event) => setAltText(event.target.value)}
            onBlur={() => {
              if (altText !== null && altText !== format.altText) onChange({ altText });
              setAltText(null);
            }}
          />
        </div>
      ) : null}
    </div>
  );
}
