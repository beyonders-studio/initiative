/**
 * A picture's editor: crop it, to an aspect ratio or a shape, turn, flip and
 * straighten it, set its light and color, and lay a filter over it.
 *
 * The edits are a recipe kept apart from the picture, so a caller that keeps
 * them with the picture it started from opens the editor again where it was
 * left. Saving paints a new picture from the recipe: pixels, which every place
 * that shows a picture can show, and which carry nothing else the file did.
 */

import { Eye, FlipHorizontal2, Loader2, Redo2, RotateCcw, Undo2 } from "lucide-react";
import {
  type KeyboardEvent,
  type PointerEvent,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/ui/dialog";
import { cn } from "@/ui/lib/utils";
import { Popover, PopoverContent, PopoverTrigger } from "@/ui/popover";
import { drawPreset, isOpenPresetShape, isPresetShape, type PresetShape } from "@/ui/preset-shapes";
import { ShapeGallery, ShapeIcon } from "@/ui/shape-gallery";
import { Slider } from "@/ui/slider";
import { Switch } from "@/ui/switch";
import { Tabs, TabsBar, TabsContent, TabsTrigger } from "@/ui/tabs";
import { ToggleGroup, ToggleGroupItem } from "@/ui/toggle-group";

/** A part of the picture, in fractions of its width and height. */
export interface Crop {
  x: number;
  y: number;
  w: number;
  h: number;
}

const LIGHTS = ["brightness", "contrast", "saturation", "warmth"] as const;
const FILTERS = ["vivid", "warm", "cool", "faded", "mono", "sepia"] as const;
export type Filter = (typeof FILTERS)[number];

export interface PhotoEdits {
  /** Quarter turns clockwise. */
  turns: number;
  /** Mirrored left to right, once turned. */
  flipped: boolean;
  /** Degrees clockwise, from -45 to 45. */
  straighten: number;
  /** The part kept, of the picture turned and straightened. */
  crop: Crop;
  /** The shape the part kept is cut to; none for all of it. */
  shape: PresetShape | null;
  /** Each from -100 to 100; 0 leaves the picture as it was. */
  brightness: number;
  contrast: number;
  saturation: number;
  warmth: number;
  filter: Filter | null;
  /** How much of the filter is laid over, from 0 to 100. */
  filterStrength: number;
}

const WHOLE: Crop = { x: 0, y: 0, w: 1, h: 1 };

export const NO_EDITS: PhotoEdits = {
  turns: 0,
  flipped: false,
  straighten: 0,
  crop: WHOLE,
  shape: null,
  brightness: 0,
  contrast: 0,
  saturation: 0,
  warmth: 0,
  filter: null,
  filterStrength: 100,
};

/** The smallest a crop is, as a share of the picture's side. */
const SMALLEST = 0.05;

const clamp = (value: number, min: number, max: number) => Math.min(max, Math.max(min, value));

const numberIn = (value: unknown, min: number, max: number, fallback: number) =>
  typeof value === "number" && Number.isFinite(value) ? clamp(value, min, max) : fallback;

/** Edits as stored, which anybody who could write the document wrote, made
 *  ones the editor can paint. */
export const readEdits = (value: unknown): PhotoEdits => {
  const stored = (value ?? {}) as Partial<Record<keyof PhotoEdits, unknown>>;
  const crop = (stored.crop ?? {}) as Partial<Record<keyof Crop, unknown>>;
  const x = numberIn(crop.x, 0, 1 - SMALLEST, 0);
  const y = numberIn(crop.y, 0, 1 - SMALLEST, 0);
  return {
    turns: Math.round(numberIn(stored.turns, 0, 3, 0)),
    flipped: stored.flipped === true,
    straighten: numberIn(stored.straighten, -45, 45, 0),
    crop: {
      x,
      y,
      w: numberIn(crop.w, SMALLEST, 1 - x, 1 - x),
      h: numberIn(crop.h, SMALLEST, 1 - y, 1 - y),
    },
    // A rectangle is the crop itself.
    shape:
      isPresetShape(stored.shape) && !isOpenPresetShape(stored.shape) && stored.shape !== "rect"
        ? stored.shape
        : null,
    brightness: numberIn(stored.brightness, -100, 100, 0),
    contrast: numberIn(stored.contrast, -100, 100, 0),
    saturation: numberIn(stored.saturation, -100, 100, 0),
    warmth: numberIn(stored.warmth, -100, 100, 0),
    filter: FILTERS.includes(stored.filter as Filter) ? (stored.filter as Filter) : null,
    filterStrength: numberIn(stored.filterStrength, 0, 100, 100),
  };
};

export const sameEdits = (a: PhotoEdits, b: PhotoEdits) =>
  (Object.keys(NO_EDITS) as (keyof PhotoEdits)[]).every((key) =>
    key === "crop"
      ? (Object.keys(WHOLE) as (keyof Crop)[]).every((side) => a.crop[side] === b.crop[side])
      : a[key] === b[key]
  );

// ── Painting ──────────────────────────────────────────────────────────────

interface Picture {
  image: CanvasImageSource;
  width: number;
  height: number;
}

/** The picture's size once turned. */
const frameOf = (picture: Picture, turns: number) =>
  turns % 2 ? { w: picture.height, h: picture.width } : { w: picture.width, h: picture.height };

/** How much a picture straightened by `degrees` grows so no corner is left
 *  empty, and a pixel more so its edge does not show. */
const coverFor = (frame: { w: number; h: number }, degrees: number) => {
  if (!degrees) return 1;
  const angle = Math.abs((degrees * Math.PI) / 180);
  const cos = Math.cos(angle);
  const sin = Math.sin(angle);
  return (
    Math.max(cos + (frame.h / frame.w) * sin, cos + (frame.w / frame.h) * sin) +
    2 / Math.min(frame.w, frame.h)
  );
};

/** A color change: rows for red, green and blue, each its share of the three
 *  and a constant, on 0–255. */
type Matrix = number[];

/** A matrix from its rows. */
const rows = (...matrix: number[][]): Matrix => matrix.flat();

const IDENTITY = rows([1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]);
const scaled = (r: number, g: number, b: number, add = 0) =>
  rows([r, 0, 0, add], [0, g, 0, add], [0, 0, b, add]);
const contrasted = (k: number) => scaled(k, k, k, 127.5 * (1 - k));
const warmed = (w: number) => scaled(1 + 0.15 * w, 1, 1 - 0.15 * w);
// The Filter Effects spec's saturate().
const saturated = (s: number) =>
  rows(
    [0.213 + 0.787 * s, 0.715 - 0.715 * s, 0.072 - 0.072 * s, 0],
    [0.213 - 0.213 * s, 0.715 + 0.285 * s, 0.072 - 0.072 * s, 0],
    [0.213 - 0.213 * s, 0.715 - 0.715 * s, 0.072 + 0.928 * s, 0]
  );

/** `a`, then `b`. */
const andThen = (a: Matrix, b: Matrix): Matrix =>
  b.map((_, at) => {
    const row = at - (at % 4);
    const col = at % 4;
    return (
      b[row] * a[col] +
      b[row + 1] * a[4 + col] +
      b[row + 2] * a[8 + col] +
      (col === 3 ? b[row + 3] : 0)
    );
  });

const FILTER_MATRICES: Record<Filter, Matrix> = {
  vivid: andThen(saturated(1.35), contrasted(1.1)),
  warm: andThen(warmed(0.5), saturated(1.1)),
  cool: warmed(-0.5),
  faded: [saturated(0.7), contrasted(0.8), scaled(1, 1, 1, 18)].reduce(andThen),
  mono: andThen(saturated(0), contrasted(1.1)),
  // The Filter Effects spec's sepia().
  sepia: rows([0.393, 0.769, 0.189, 0], [0.349, 0.686, 0.168, 0], [0.272, 0.534, 0.131, 0]),
};

/** The color change the edits make: the filter, then the sliders over it.
 *  None when they make none. */
export const colorOf = (edits: PhotoEdits): Matrix | null => {
  const { filter, filterStrength, brightness, contrast, saturation, warmth } = edits;
  if (!(filter && filterStrength) && !brightness && !contrast && !saturation && !warmth) {
    return null;
  }
  const strength = filterStrength / 100;
  const base = filter
    ? FILTER_MATRICES[filter].map((value, at) => IDENTITY[at] + (value - IDENTITY[at]) * strength)
    : IDENTITY;
  const light = 1 + brightness / 150;
  return [
    scaled(light, light, light),
    contrasted(1 + contrast / 150),
    saturated(1 + saturation / 100),
    warmed(warmth / 100),
  ].reduce(andThen, base);
};

/** Paint `picture` with `edits` into `canvas`, at `scale` of its own pixels. */
const paint = (canvas: HTMLCanvasElement, picture: Picture, edits: PhotoEdits, scale: number) => {
  const frame = frameOf(picture, edits.turns);
  const { crop } = edits;
  canvas.width = Math.max(1, Math.round(crop.w * frame.w * scale));
  canvas.height = Math.max(1, Math.round(crop.h * frame.h * scale));
  const context = canvas.getContext("2d", { willReadFrequently: true });
  if (!context) throw new Error("No canvas to paint on.");
  context.imageSmoothingQuality = "high";
  context.scale(scale, scale);
  context.translate(frame.w * (0.5 - crop.x), frame.h * (0.5 - crop.y));
  context.rotate((edits.straighten * Math.PI) / 180);
  const cover = coverFor(frame, edits.straighten);
  context.scale(edits.flipped ? -cover : cover, cover);
  context.rotate((edits.turns * Math.PI) / 2);
  context.drawImage(
    picture.image,
    -picture.width / 2,
    -picture.height / 2,
    picture.width,
    picture.height
  );
  const m = colorOf(edits);
  if (m) recolor(context, m);
  if (edits.shape) {
    // Everything outside the shape's filled paths is cleared.
    const mask = document.createElement("canvas");
    mask.width = canvas.width;
    mask.height = canvas.height;
    const masking = mask.getContext("2d");
    if (!masking) throw new Error("No canvas to paint on.");
    const drawn = drawPreset(edits.shape, canvas.width, canvas.height);
    for (const path of drawn.paths) if (path.fill !== "none") masking.fill(new Path2D(path.d));
    context.setTransform(1, 0, 0, 1, 0, 0);
    context.globalCompositeOperation = "destination-in";
    context.drawImage(mask, 0, 0);
    context.globalCompositeOperation = "source-over";
  }
};

/** Change the color of what `context` holds by matrix `m`. */
const recolor = (context: CanvasRenderingContext2D, m: Matrix) => {
  const { width, height } = context.canvas;
  const pixels = context.getImageData(0, 0, width, height);
  const d = pixels.data;
  for (let i = 0; i < d.length; i += 4) {
    const r = d[i];
    const g = d[i + 1];
    const b = d[i + 2];
    d[i] = m[0] * r + m[1] * g + m[2] * b + m[3];
    d[i + 1] = m[4] * r + m[5] * g + m[6] * b + m[7];
    d[i + 2] = m[8] * r + m[9] * g + m[10] * b + m[11];
  }
  context.putImageData(pixels, 0, 0);
};

/** The most pixels a picture is painted with, which every browser's canvas
 *  holds. */
const MOST_PIXELS = 16_000_000;

/** The longest side the editor works on while it shows the picture. */
const PREVIEW_SIDE = 1600;

/** Types a picture keeps when saved; anything else becomes a PNG. One cut to
 *  a shape is a WebP, which keeps the part cut away clear in a few bytes. */
const KEPT_TYPES = ["image/jpeg", "image/png", "image/webp"];

/** The picture at `src`, read from its own bytes so it can be painted from. */
const load = async (src: string) => {
  const response = await fetch(src);
  if (!response.ok) throw new Error(`The picture could not be read: ${response.status}`);
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  try {
    const image = new Image();
    image.src = url;
    await image.decode();
    const full: Picture = { image, width: image.naturalWidth, height: image.naturalHeight };
    if (!full.width || !full.height) throw new Error("The picture has no size to paint.");
    const k = Math.min(1, PREVIEW_SIDE / Math.max(full.width, full.height));
    if (k === 1) return { full, preview: full, type: blob.type };
    const canvas = document.createElement("canvas");
    paint(canvas, full, NO_EDITS, k);
    return {
      full,
      preview: { image: canvas, width: canvas.width, height: canvas.height },
      type: blob.type,
    };
  } finally {
    URL.revokeObjectURL(url);
  }
};

/** The picture the edits make, full size, named `name` with its type's
 *  extension. */
export const bake = async (picture: Picture, edits: PhotoEdits, type: string, name: string) => {
  const frame = frameOf(picture, edits.turns);
  const area = edits.crop.w * frame.w * edits.crop.h * frame.h;
  const canvas = document.createElement("canvas");
  paint(canvas, picture, edits, Math.min(1, Math.sqrt(MOST_PIXELS / area)));
  const blob = await new Promise<Blob | null>((resolve) =>
    canvas.toBlob(
      resolve,
      edits.shape ? "image/webp" : KEPT_TYPES.includes(type) ? type : "image/png",
      0.92
    )
  );
  if (!blob) throw new Error("The picture could not be made.");
  // A browser that cannot write the type asked for writes a PNG instead.
  const stem = name.replace(/\.[^.]*$/, "") || "picture";
  return new File([blob], `${stem}.${blob.type.slice("image/".length)}`, { type: blob.type });
};

// ── Cropping ──────────────────────────────────────────────────────────────

/** Which edges of the crop a grip moves: -1 the left or top, 1 the right or
 *  bottom; none of either moves the whole crop. */
interface Grip {
  x: -1 | 0 | 1;
  y: -1 | 0 | 1;
}

const MOVE: Grip = { x: 0, y: 0 };

const GRIPS: Grip[] = [
  { x: -1, y: -1 },
  { x: 0, y: -1 },
  { x: 1, y: -1 },
  { x: 1, y: 0 },
  { x: 1, y: 1 },
  { x: 0, y: 1 },
  { x: -1, y: 1 },
  { x: -1, y: 0 },
];

const GRIP_CURSORS: Record<string, string> = {
  "-1,-1": "cursor-nwse-resize",
  "1,1": "cursor-nwse-resize",
  "1,-1": "cursor-nesw-resize",
  "-1,1": "cursor-nesw-resize",
  "0,-1": "cursor-ns-resize",
  "0,1": "cursor-ns-resize",
  "-1,0": "cursor-ew-resize",
  "1,0": "cursor-ew-resize",
};

/** The crop once `grip` is dragged by `dx` and `dy`, fractions of the
 *  picture. With a `ratio` (its width over its height, in fractions) a corner
 *  is dragged and the opposite one stays. */
export const reshape = (
  crop: Crop,
  grip: Grip,
  dx: number,
  dy: number,
  ratio: number | null
): Crop => {
  if (!grip.x && !grip.y) {
    return { ...crop, x: clamp(crop.x + dx, 0, 1 - crop.w), y: clamp(crop.y + dy, 0, 1 - crop.h) };
  }
  let left = crop.x;
  let top = crop.y;
  let right = crop.x + crop.w;
  let bottom = crop.y + crop.h;
  if (grip.x < 0) left = clamp(left + dx, 0, right - SMALLEST);
  if (grip.x > 0) right = clamp(right + dx, left + SMALLEST, 1);
  if (grip.y < 0) top = clamp(top + dy, 0, bottom - SMALLEST);
  if (grip.y > 0) bottom = clamp(bottom + dy, top + SMALLEST, 1);
  if (ratio === null) return { x: left, y: top, w: right - left, h: bottom - top };
  const anchorX = grip.x < 0 ? crop.x + crop.w : crop.x;
  const anchorY = grip.y < 0 ? crop.y + crop.h : crop.y;
  const roomW = grip.x < 0 ? anchorX : 1 - anchorX;
  const roomH = grip.y < 0 ? anchorY : 1 - anchorY;
  // The way the pointer went furthest sets the size.
  const w = clamp(
    Math.abs(dx) >= Math.abs(dy * ratio) ? right - left : (bottom - top) * ratio,
    // Neither side smaller than the smallest crop.
    SMALLEST * Math.max(1, ratio),
    Math.min(roomW, roomH * ratio)
  );
  const h = w / ratio;
  return { x: grip.x < 0 ? anchorX - w : anchorX, y: grip.y < 0 ? anchorY - h : anchorY, w, h };
};

/** The view turned a quarter to the left: the picture, and the crop with it. */
export const turnedLeft = (edits: PhotoEdits): PhotoEdits => {
  const { crop } = edits;
  return {
    ...edits,
    turns: (edits.turns + (edits.flipped ? 1 : 3)) % 4,
    crop: { x: crop.y, y: 1 - crop.x - crop.w, w: crop.h, h: crop.w },
  };
};

/** The view mirrored left to right: the picture, its tilt and the crop. */
export const flipped = (edits: PhotoEdits): PhotoEdits => ({
  ...edits,
  flipped: !edits.flipped,
  straighten: -edits.straighten || 0,
  crop: { ...edits.crop, x: 1 - edits.crop.x - edits.crop.w },
});

/** The crop's aspect ratios: none, the picture's own, and set ones, each the
 *  long side over the short, laid the way the picture lies. */
const RATIOS = [
  ["free", null],
  ["original", null],
  ["square", 1],
  ["16:9", 16 / 9],
  ["4:3", 4 / 3],
  ["3:2", 3 / 2],
] as const;
type Ratio = (typeof RATIOS)[number][0];

const KEY_STEP = 0.01;

// ── The editor ────────────────────────────────────────────────────────────

type Tab = "crop" | "adjust" | "filters";

export interface PhotoEditorSave {
  edits: PhotoEdits;
  /** The edited picture; none when the edits are all undone and the picture
   *  is the one the editor started from. */
  file: File | null;
  /** Whether the picture it started from stays beside it, where the editor
   *  offers to let it go. */
  keepOriginal: boolean;
  /** The saved picture's width over its height, where the edits changed its
   *  proportions; none where it keeps those it had. */
  ratio: number | null;
}

interface PhotoEditorProps {
  /** The address of the picture the edits start from. */
  src: string;
  /** What it is called: the picture saved takes the name. */
  name: string;
  /** The edits it was left with, to change them. */
  edits?: unknown;
  /** Where the picture it started from is kept beside the edited one, as a
   *  page keeps it: whether it is kept now, and the switch to let it go. */
  keepOriginal?: boolean;
  /** Offers Turn and Flip. A page's picture turns and flips on the page
   *  instead, so its editor leaves them out; one turned and flipped here
   *  before still is. */
  turns?: boolean;
  /** Keep what was made; a failure leaves the editor open saying so. */
  onSave: (saved: PhotoEditorSave) => Promise<unknown>;
  onClose: () => void;
}

export const PhotoEditor = ({
  src,
  name,
  edits: startingEdits = null,
  keepOriginal: startingKeep,
  turns = true,
  onSave,
  onClose,
}: PhotoEditorProps) => {
  const { t } = useTranslation("ui");
  const ids = useId();
  const [start] = useState(() => readEdits(startingEdits ?? NO_EDITS));
  const [edits, setEdits] = useState(start);
  const [past, setPast] = useState<PhotoEdits[]>([]);
  const [future, setFuture] = useState<PhotoEdits[]>([]);
  // The edits as last committed to the history; the shown ones run ahead of
  // them while a slider or the crop is dragged.
  const committed = useRef(start);
  const latest = useRef(start);
  const [keepOriginal, setKeepOriginal] = useState(startingKeep ?? true);
  const [tab, setTab] = useState<Tab>("crop");
  const [ratio, setRatio] = useState<Ratio>("free");
  const [pickingShape, setPickingShape] = useState(false);
  const [comparing, setComparing] = useState(false);
  const [picture, setPicture] = useState<Awaited<ReturnType<typeof load>> | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [stage, setStage] = useState<HTMLDivElement | null>(null);
  const [room, setRoom] = useState({ w: 0, h: 0 });
  const canvas = useRef<HTMLCanvasElement>(null);
  const drag = useRef<{ grip: Grip; x: number; y: number; from: Crop } | null>(null);

  useEffect(() => {
    let live = true;
    load(src)
      .then((loaded) => live && setPicture(loaded))
      .catch(() => live && setFailed(t("photoEditor.loadFailed")));
    return () => {
      live = false;
    };
  }, [src, t]);

  // The picture fits the room the stage has, less the grips' reach.
  useLayoutEffect(() => {
    if (!stage) return;
    const measure = () => setRoom({ w: stage.clientWidth - 48, h: stage.clientHeight - 48 });
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(stage);
    return () => observer.disconnect();
  }, [stage]);

  /** Show `next`, and keep it in the history unless more of the same is to
   *  follow (a drag), which keeps it when it ends. */
  const change = (next: PhotoEdits, commit = true) => {
    setEdits(next);
    latest.current = next;
    if (!commit) return;
    if (!sameEdits(next, committed.current)) {
      setPast((before) => [...before, committed.current]);
      setFuture([]);
    }
    committed.current = next;
  };
  const restore = (next: PhotoEdits, before: PhotoEdits[], after: PhotoEdits[]) => {
    setPast(before);
    setFuture(after);
    committed.current = next;
    latest.current = next;
    setEdits(next);
  };
  const undo = () => {
    const previous = past.at(-1);
    if (previous) restore(previous, past.slice(0, -1), [committed.current, ...future]);
  };
  const redo = () => {
    const [next, ...after] = future;
    if (next) restore(next, [...past, committed.current], after);
  };

  // Being cropped, the whole picture shows, and the crop and its shape over it.
  const shown = useMemo(
    () => (comparing ? NO_EDITS : tab === "crop" ? { ...edits, crop: WHOLE, shape: null } : edits),
    [comparing, tab, edits]
  );
  const frame = picture ? frameOf(picture.preview, shown.turns) : null;
  const fit =
    frame && room.w > 0 && room.h > 0
      ? Math.min(room.w / (shown.crop.w * frame.w), room.h / (shown.crop.h * frame.h))
      : 0;
  const view = frame ? { w: shown.crop.w * frame.w * fit, h: shown.crop.h * frame.h * fit } : null;

  useEffect(() => {
    const element = canvas.current;
    if (!picture || !element || !fit) return;
    const frameId = requestAnimationFrame(() =>
      paint(element, picture.preview, shown, fit * Math.min(window.devicePixelRatio || 1, 2))
    );
    return () => cancelAnimationFrame(frameId);
  }, [picture, shown, fit]);

  /** The crop's set ratio as its width over its height in fractions of the
   *  picture, laid the way the picture lies; none when it is free. */
  const ratioOf = (chosen: Ratio, turns: number): number | null => {
    if (!picture || chosen === "free") return null;
    if (chosen === "original") return 1;
    const whole = frameOf(picture.full, turns);
    const long = RATIOS.find(([key]) => key === chosen)?.[1] ?? 1;
    const pixels = whole.w >= whole.h ? long : 1 / long;
    return (pixels * whole.h) / whole.w;
  };
  const locked = ratioOf(ratio, edits.turns);

  const pickRatio = (chosen: Ratio) => {
    setRatio(chosen);
    const set = ratioOf(chosen, edits.turns);
    if (set === null) return;
    // The biggest crop of the ratio, centered where the crop is.
    const w = Math.min(1, set);
    const h = w / set;
    const { crop } = edits;
    change({
      ...edits,
      crop: {
        x: clamp(crop.x + crop.w / 2 - w / 2, 0, 1 - w),
        y: clamp(crop.y + crop.h / 2 - h / 2, 0, 1 - h),
        w,
        h,
      },
    });
  };

  const grab = (grip: Grip) => (event: PointerEvent<HTMLElement>) => {
    event.preventDefault();
    event.stopPropagation();
    event.currentTarget.setPointerCapture(event.pointerId);
    drag.current = { grip, x: event.clientX, y: event.clientY, from: edits.crop };
  };
  const dragged = (event: PointerEvent<HTMLElement>) => {
    const held = drag.current;
    if (!held || !view) return;
    const crop = reshape(
      held.from,
      held.grip,
      (event.clientX - held.x) / view.w,
      (event.clientY - held.y) / view.h,
      locked
    );
    change({ ...latest.current, crop }, false);
  };
  const dropped = () => {
    if (!drag.current) return;
    drag.current = null;
    change(latest.current);
  };
  // Arrow keys move the crop, and with Shift move its far corner.
  const cropKey = (event: KeyboardEvent<HTMLElement>) => {
    const arrows: Record<string, [number, number]> = {
      ArrowLeft: [-KEY_STEP, 0],
      ArrowRight: [KEY_STEP, 0],
      ArrowUp: [0, -KEY_STEP],
      ArrowDown: [0, KEY_STEP],
    };
    const by = arrows[event.key];
    if (!by) return;
    event.preventDefault();
    const grip: Grip = event.shiftKey ? { x: 1, y: 1 } : MOVE;
    change({ ...edits, crop: reshape(edits.crop, grip, by[0], by[1], locked) });
  };

  const unchanged = sameEdits(edits, start) && keepOriginal === (startingKeep ?? true);
  const save = async () => {
    if (!picture) return;
    setSaving(true);
    setFailed(null);
    try {
      const untouched = sameEdits(edits, NO_EDITS);
      // Its proportions are its crop's, of the frame its turns give it.
      const proportionsOf = ({ crop, turns }: PhotoEdits) => {
        const frame = frameOf(picture.full, turns);
        return (crop.w * frame.w) / (crop.h * frame.h);
      };
      const proportions = proportionsOf(edits);
      await onSave({
        edits,
        file: untouched ? null : await bake(picture.full, edits, picture.type, name),
        keepOriginal,
        ratio: proportions === proportionsOf(start) ? null : proportions,
      });
      onClose();
    } catch {
      setFailed(t("photoEditor.saveFailed"));
      setSaving(false);
    }
  };

  const filterEdits = useMemo(
    () => [null, ...FILTERS].map((filter) => ({ ...edits, filter, filterStrength: 100 })),
    [edits]
  );
  const crop = edits.crop;
  const cropping = tab === "crop" && !comparing && view;
  const compare = {
    onPointerDown: () => setComparing(true),
    onPointerUp: () => setComparing(false),
    onPointerLeave: () => setComparing(false),
    onPointerCancel: () => setComparing(false),
    onKeyDown: (event: KeyboardEvent) => {
      if (event.key === " " || event.key === "Enter") setComparing(true);
    },
    onKeyUp: () => setComparing(false),
  };

  return (
    <Dialog open onOpenChange={(open) => !open && !saving && onClose()}>
      <DialogContent
        className="h-[calc(100%-2rem)] w-[calc(100vw-2rem)] gap-0 p-0 sm:max-w-6xl"
        // A slip outside keeps what was done; Cancel and Escape let it go.
        onInteractOutside={(event) => event.preventDefault()}
        onKeyDown={(event) => {
          const key = event.key.toLowerCase();
          if (!(event.metaKey || event.ctrlKey) || (key !== "z" && key !== "y")) return;
          event.preventDefault();
          if (key === "y" || event.shiftKey) redo();
          else undo();
        }}
      >
        <DialogHeader className="border-b px-4 py-3 text-left">
          <DialogTitle>{t("photoEditor.title")}</DialogTitle>
          <DialogDescription className="sr-only">{t("photoEditor.description")}</DialogDescription>
        </DialogHeader>
        <div className="flex min-h-0 flex-1 flex-col md:flex-row">
          <div
            ref={setStage}
            className="relative grid min-h-48 flex-1 touch-none select-none place-items-center overflow-hidden bg-muted"
          >
            {failed && !picture ? (
              <p className="px-6 text-center text-muted-foreground text-sm" role="alert">
                {failed}
              </p>
            ) : !view ? (
              <Loader2 className="size-8 animate-spin text-muted-foreground" aria-hidden />
            ) : (
              <div className="relative" style={{ width: view.w, height: view.h }}>
                <canvas
                  ref={canvas}
                  className="block size-full"
                  role="img"
                  aria-label={comparing ? t("photoEditor.original") : t("photoEditor.preview")}
                />
                {cropping ? (
                  <div
                    className="absolute inset-0"
                    onPointerMove={dragged}
                    onPointerUp={dropped}
                    onPointerCancel={dropped}
                  >
                    <div
                      role="application"
                      // biome-ignore lint/a11y/noNoninteractiveTabindex: the crop is worked from the keyboard too
                      tabIndex={0}
                      aria-label={t("photoEditor.cropArea")}
                      aria-describedby={`${ids}-keys`}
                      className="absolute cursor-move outline-offset-2 focus-visible:outline-2 focus-visible:outline-ring"
                      style={{
                        left: crop.x * view.w,
                        top: crop.y * view.h,
                        width: crop.w * view.w,
                        height: crop.h * view.h,
                        boxShadow: "0 0 0 9999px rgb(0 0 0 / 0.55)",
                      }}
                      onPointerDown={grab(MOVE)}
                      onKeyDown={cropKey}
                    >
                      <span id={`${ids}-keys`} className="sr-only">
                        {t("photoEditor.cropKeys")}
                      </span>
                      {edits.shape ? (
                        <ShapeOverlay
                          shape={edits.shape}
                          width={crop.w * view.w}
                          height={crop.h * view.h}
                        />
                      ) : null}
                      {/* Thirds, to frame by. */}
                      <div className="pointer-events-none absolute inset-0 grid grid-cols-3 grid-rows-3 border border-white/90">
                        {Array.from({ length: 9 }, (_, cell) => (
                          <span
                            key={cell}
                            className="border-white/40 border-r border-b [&:nth-child(3n)]:border-r-0 [&:nth-child(n+7)]:border-b-0"
                          />
                        ))}
                      </div>
                      {GRIPS.filter((grip) => locked === null || (grip.x && grip.y)).map((grip) => (
                        <span
                          key={`${grip.x},${grip.y}`}
                          aria-hidden
                          className={cn(
                            "absolute grid size-6 -translate-x-1/2 -translate-y-1/2 place-items-center",
                            GRIP_CURSORS[`${grip.x},${grip.y}`]
                          )}
                          style={{ left: `${(grip.x + 1) * 50}%`, top: `${(grip.y + 1) * 50}%` }}
                          onPointerDown={grab(grip)}
                        >
                          <span className="size-3 rounded-sm border border-foreground/40 bg-white shadow" />
                        </span>
                      ))}
                    </div>
                  </div>
                ) : null}
              </div>
            )}
          </div>

          <Tabs
            value={tab}
            onValueChange={(value) => setTab(value as Tab)}
            className="flex max-h-[45%] min-h-0 flex-col gap-3 overflow-y-auto border-t p-3 md:max-h-none md:w-72 md:border-t-0 md:border-l md:p-4"
          >
            <TabsBar>
              <TabsTrigger value="crop">{t("photoEditor.crop")}</TabsTrigger>
              <TabsTrigger value="adjust">{t("photoEditor.adjust")}</TabsTrigger>
              <TabsTrigger value="filters">{t("photoEditor.filters")}</TabsTrigger>
            </TabsBar>
            <TabsContent value="crop" className="mt-0 grid gap-4">
              <ToggleGroup
                type="single"
                variant="outline"
                size="sm"
                value={ratio}
                onValueChange={(value) => value && pickRatio(value as Ratio)}
                aria-label={t("photoEditor.aspectRatio")}
                className="grid grid-cols-3"
              >
                {RATIOS.map(([key]) => (
                  <ToggleGroupItem key={key} value={key}>
                    {key === "free" || key === "original" || key === "square"
                      ? t(`photoEditor.aspectRatios.${key}`)
                      : key}
                  </ToggleGroupItem>
                ))}
              </ToggleGroup>
              <Popover open={pickingShape} onOpenChange={setPickingShape}>
                <PopoverTrigger asChild>
                  <Button variant="outline" size="sm" disabled={!picture} className="justify-start">
                    <ShapeIcon shape={edits.shape ?? "rect"} width={16} height={12} />
                    {t("photoEditor.shapeNamed", {
                      name: t(`presetShapes.names.${edits.shape ?? "rect"}`),
                    })}
                  </Button>
                </PopoverTrigger>
                <PopoverContent align="start" className="w-80">
                  <ShapeGallery
                    value={edits.shape ?? "rect"}
                    onPick={(picked) => {
                      setPickingShape(false);
                      change({ ...edits, shape: picked === "rect" ? null : picked });
                    }}
                  />
                </PopoverContent>
              </Popover>
              {turns ? (
                <div className="flex gap-2">
                  <Button
                    variant="outline"
                    size="sm"
                    className="flex-1"
                    disabled={!picture}
                    onClick={() => change(turnedLeft(edits))}
                  >
                    <RotateCcw aria-hidden />
                    {t("photoEditor.turn")}
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    className="flex-1"
                    disabled={!picture}
                    onClick={() => change(flipped(edits))}
                  >
                    <FlipHorizontal2 aria-hidden />
                    {t("photoEditor.flip")}
                  </Button>
                </div>
              ) : null}
              <Setting
                label={t("photoEditor.straighten")}
                value={edits.straighten}
                min={-45}
                max={45}
                step={0.5}
                onChange={(straighten, commit) => change({ ...latest.current, straighten }, commit)}
              />
            </TabsContent>
            <TabsContent value="adjust" className="mt-0 grid gap-4">
              {LIGHTS.map((light) => (
                <Setting
                  key={light}
                  label={t(`photoEditor.lights.${light}`)}
                  value={edits[light]}
                  min={-100}
                  max={100}
                  onChange={(value, commit) =>
                    change({ ...latest.current, [light]: value }, commit)
                  }
                />
              ))}
            </TabsContent>
            <TabsContent value="filters" className="mt-0 grid gap-4">
              <div className="grid grid-cols-fill-20/3 gap-2">
                {picture
                  ? filterEdits.map((look) => (
                      <button
                        key={look.filter ?? "none"}
                        type="button"
                        aria-pressed={edits.filter === look.filter}
                        onClick={() =>
                          change({ ...edits, filter: look.filter, filterStrength: 100 })
                        }
                        className={cn(
                          "grid gap-1 rounded-md p-1 text-center text-xs outline-none focus-visible:ring-2 focus-visible:ring-ring",
                          edits.filter === look.filter && "bg-accent ring-2 ring-primary"
                        )}
                      >
                        <FilterSample picture={picture.preview} edits={look} />
                        {t(`photoEditor.filterNames.${look.filter ?? "none"}`)}
                      </button>
                    ))
                  : null}
              </div>
              {edits.filter ? (
                <Setting
                  label={t("photoEditor.strength")}
                  value={edits.filterStrength}
                  min={0}
                  max={100}
                  onChange={(filterStrength, commit) =>
                    change({ ...latest.current, filterStrength }, commit)
                  }
                />
              ) : null}
            </TabsContent>
            {startingKeep !== undefined ? (
              <div className="mt-auto grid gap-1.5 border-t pt-3">
                <div className="flex items-center gap-2">
                  <Switch
                    id={`${ids}-keep`}
                    checked={keepOriginal}
                    onCheckedChange={setKeepOriginal}
                  />
                  <label htmlFor={`${ids}-keep`} className="font-medium text-sm">
                    {t("photoEditor.keepOriginal")}
                  </label>
                </div>
                <p className="text-muted-foreground text-xs">
                  {keepOriginal ? t("photoEditor.originalKept") : t("photoEditor.originalDropped")}
                </p>
              </div>
            ) : null}
            {failed && picture ? (
              <p className="text-destructive text-xs" role="alert">
                {failed}
              </p>
            ) : null}
          </Tabs>
        </div>
        <DialogFooter
          className="items-center border-t px-4 py-3"
          submitLabel={t("save")}
          onSubmit={save}
          pending={saving}
          disabled={!picture || unchanged}
        >
          <div className="flex flex-1 flex-wrap items-center gap-1">
            <Button
              variant="ghost"
              size="icon-sm"
              aria-label={t("photoEditor.undo")}
              title={t("photoEditor.undo")}
              disabled={past.length === 0}
              onClick={undo}
            >
              <Undo2 aria-hidden />
            </Button>
            <Button
              variant="ghost"
              size="icon-sm"
              aria-label={t("photoEditor.redo")}
              title={t("photoEditor.redo")}
              disabled={future.length === 0}
              onClick={redo}
            >
              <Redo2 aria-hidden />
            </Button>
            <Button
              variant="ghost"
              size="sm"
              disabled={!picture}
              aria-pressed={comparing}
              {...compare}
            >
              <Eye aria-hidden />
              {t("photoEditor.compare")}
            </Button>
            <Button
              variant="ghost"
              size="sm"
              disabled={sameEdits(edits, NO_EDITS)}
              onClick={() => {
                setRatio("free");
                change(NO_EDITS);
              }}
            >
              {t("photoEditor.reset")}
            </Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
};

/** One slider, its name and its value; `commit` is false while it is dragged. */
const Setting = ({
  label,
  value,
  min,
  max,
  step = 1,
  onChange,
}: {
  label: string;
  value: number;
  min: number;
  max: number;
  step?: number;
  onChange: (value: number, commit: boolean) => void;
}) => (
  <div className="grid gap-2">
    <div className="flex items-center justify-between text-sm">
      <span className="font-medium">{label}</span>
      <span className="text-muted-foreground tabular-nums">{value}</span>
    </div>
    <Slider
      value={[value]}
      min={min}
      max={max}
      step={step}
      thumbLabel={label}
      onValueChange={([next]) => onChange(next, false)}
      onValueCommit={([next]) => onChange(next, true)}
    />
  </div>
);

/** The shape a crop is cut to, over the crop: what is cut away darkened, and
 *  the shape's outline. */
const ShapeOverlay = ({
  shape,
  width,
  height,
}: {
  shape: PresetShape;
  width: number;
  height: number;
}) => {
  const mask = useId();
  const { paths } = drawPreset(shape, width, height);
  return (
    <svg aria-hidden className="pointer-events-none absolute inset-0 size-full overflow-visible">
      <mask id={mask}>
        <rect width={width} height={height} fill="white" />
        {paths.map((path, index) =>
          path.fill === "none" ? null : <path key={index} d={path.d} fill="black" />
        )}
      </mask>
      <rect width={width} height={height} fill="rgb(0 0 0 / 0.55)" mask={`url(#${mask})`} />
      {paths.map((path, index) =>
        path.stroke ? (
          <path key={index} d={path.d} fill="none" stroke="white" strokeWidth={1.5} />
        ) : null
      )}
    </svg>
  );
};

/** A filter's sample: the picture as it is, with the filter laid over. */
const FilterSample = ({ picture, edits }: { picture: Picture; edits: PhotoEdits }) => {
  const canvas = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    if (!canvas.current) return;
    const frame = frameOf(picture, edits.turns);
    paint(
      canvas.current,
      picture,
      edits,
      120 / Math.max(edits.crop.w * frame.w, edits.crop.h * frame.h)
    );
  }, [picture, edits]);
  return <canvas ref={canvas} aria-hidden className="aspect-square w-full rounded object-cover" />;
};
