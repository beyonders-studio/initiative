"use client";

import * as Slider from "@radix-ui/react-slider";
import Color from "color";
import { PipetteIcon } from "lucide-react";
import {
  createContext,
  type KeyboardEvent,
  type ReactNode,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
} from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import { Input } from "@/ui/input";
import { cn } from "@/ui/lib/utils";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";

type ColorInput = Parameters<typeof Color>[0];

/** The color on screen as the field reads it: hue, saturation across,
 *  brightness down, and how much of it shows. Kept as HSV rather than read
 *  back from the hex, so black keeps the hue and saturation it was moved to. */
interface Hsva {
  hue: number;
  saturation: number;
  brightness: number;
  alpha: number;
}

interface ColorPickerContextValue extends Hsva {
  /** Whether it takes transparency: an opacity slider, and `#RRGGBBAA`. */
  translucent: boolean;
  /** No color is chosen yet: the value box shows none. */
  empty: boolean;
  /** Move to a color the person chose, and tell the picker's caller. */
  update: (next: Partial<Hsva>) => void;
}

const ColorPickerContext = createContext<ColorPickerContextValue | undefined>(undefined);

const useColorPicker = () => {
  const context = useContext(ColorPickerContext);
  if (!context) throw new Error("useColorPicker must be used within a ColorPicker");
  return context;
};

/**
 * A channel the color has, or the fallback. Zero is a real saturation and a
 * real brightness (black is 0,0,0), so only a missing one (a grey's hue) falls
 * back.
 */
const channel = (value: number, fallback: number) => (Number.isFinite(value) ? value : fallback);

const hsvaOf = (value: ColorInput): Hsva => {
  const color = Color(value);
  const [hue, saturation, brightness] = color.hsv().array();
  return {
    hue: channel(hue, 0),
    saturation: channel(saturation, 0),
    brightness: channel(brightness, 0),
    alpha: color.alpha() * 100,
  };
};

const colorOf = ({ hue, saturation, brightness, alpha }: Hsva) =>
  Color.hsv(hue, saturation, brightness).alpha(alpha / 100);

/** The hex a color is kept as: `#RRGGBB`, with its alpha byte only where the
 *  picker takes transparency and the color is not solid. */
const hexOf = (hsva: Hsva, translucent: boolean) => {
  const color = colorOf(hsva);
  return translucent && hsva.alpha < 100 ? color.hexa() : color.hex();
};

/** Whether a color handed in is the one on screen: what the picker reported
 *  comes back as its value, and reading it back would round the hue and move
 *  the cursor. */
const showing = (value: string, hsva: Hsva) => {
  try {
    return Color(value).hexa() === colorOf(hsva).hexa();
  } catch {
    return true;
  }
};

const clamp = (value: number) => Math.max(0, Math.min(100, value));

const ColorPicker = ({
  value,
  translucent,
  onChange,
  children,
}: {
  value: string;
  translucent: boolean;
  onChange: (hex: string) => void;
  children: ReactNode;
}) => {
  const [hsva, setHsva] = useState(() => hsvaOf(value || "#000000"));

  // A color handed in from outside replaces the one on screen, unless it is
  // the one on screen.
  const [prevValue, setPrevValue] = useState(value);
  if (prevValue !== value) {
    setPrevValue(value);
    if (value && !showing(value, hsva)) setHsva(hsvaOf(value));
  }

  // Several moves can land between renders (a drag reports every pointer
  // event), so each builds on the last one rather than on the last render.
  const latest = useRef(hsva);
  latest.current = hsva;
  const onChangeRef = useRef(onChange);
  onChangeRef.current = onChange;

  const update = useCallback(
    (next: Partial<Hsva>) => {
      const moved = { ...latest.current, ...next, ...(translucent ? null : { alpha: 100 }) };
      latest.current = moved;
      setHsva(moved);
      onChangeRef.current(hexOf(moved, translucent));
    },
    [translucent]
  );

  return (
    <ColorPickerContext.Provider value={{ ...hsva, translucent, empty: !value, update }}>
      {children}
    </ColorPickerContext.Provider>
  );
};

/** The arrow keys move the field's cursor a step, ten with Shift. */
const FIELD_MOVES: Record<string, [number, number]> = {
  ArrowLeft: [-1, 0],
  ArrowRight: [1, 0],
  ArrowUp: [0, 1],
  ArrowDown: [0, -1],
};

/** The field: saturation across, brightness down, at the hue. Dragged, or
 *  moved with the arrow keys. */
const ColorPickerSelection = ({ className }: { className?: string }) => {
  const { t } = useTranslation("ui");
  const containerRef = useRef<HTMLDivElement>(null);
  const [isDragging, setIsDragging] = useState(false);
  const { hue, saturation, brightness, update } = useColorPicker();

  const handlePointerMove = useCallback(
    (event: PointerEvent) => {
      const rect = containerRef.current?.getBoundingClientRect();
      if (!rect) return;
      update({
        saturation: clamp(((event.clientX - rect.left) / rect.width) * 100),
        brightness: clamp((1 - (event.clientY - rect.top) / rect.height) * 100),
      });
    },
    [update]
  );

  useEffect(() => {
    const handlePointerUp = () => setIsDragging(false);
    if (isDragging) {
      window.addEventListener("pointermove", handlePointerMove);
      window.addEventListener("pointerup", handlePointerUp);
    }
    return () => {
      window.removeEventListener("pointermove", handlePointerMove);
      window.removeEventListener("pointerup", handlePointerUp);
    };
  }, [isDragging, handlePointerMove]);

  const handleKeyDown = (event: KeyboardEvent) => {
    const move = FIELD_MOVES[event.key];
    if (!move) return;
    event.preventDefault();
    const step = event.shiftKey ? 10 : 1;
    update({
      saturation: clamp(saturation + move[0] * step),
      brightness: clamp(brightness + move[1] * step),
    });
  };

  const across = Math.round(saturation);
  const down = Math.round(brightness);

  return (
    <div
      ref={containerRef}
      role="slider"
      tabIndex={0}
      aria-label={t("colorPicker.field")}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={across}
      aria-valuetext={t("colorPicker.fieldValue", { saturation: across, brightness: down })}
      className={cn(
        "relative size-full cursor-crosshair touch-none rounded focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-popover",
        className
      )}
      onPointerDown={(event) => {
        event.preventDefault();
        event.currentTarget.focus();
        setIsDragging(true);
        handlePointerMove(event.nativeEvent);
      }}
      onKeyDown={handleKeyDown}
      style={{
        background: `linear-gradient(0deg, rgba(0,0,0,1), rgba(0,0,0,0)),
            linear-gradient(90deg, rgba(255,255,255,1), rgba(255,255,255,0)),
            hsl(${hue}, 100%, 50%)`,
      }}
    >
      <div
        className="pointer-events-none absolute size-4 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-white"
        style={{
          left: `${saturation}%`,
          top: `${100 - brightness}%`,
          boxShadow: "0 0 0 1px rgba(0,0,0,0.5)",
        }}
      />
    </div>
  );
};

const thumbClass =
  "block size-5 rounded-full border-2 border-white shadow-[0_0_0_1px_rgba(0,0,0,0.5)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-popover";

const ColorPickerHue = () => {
  const { t } = useTranslation("ui");
  const { hue, saturation, brightness, update } = useColorPicker();

  return (
    <Slider.Root
      className="relative flex h-5 w-full touch-none items-center"
      max={360}
      step={1}
      value={[hue]}
      onValueChange={([next]) =>
        // A hue shows nothing on black, white or grey, so moving it brings
        // the color out at full strength.
        update(
          saturation === 0 || brightness === 0
            ? { hue: next, saturation: 100, brightness: 100 }
            : { hue: next }
        )
      }
    >
      <Slider.Track className="relative h-3 w-full grow rounded-full bg-[linear-gradient(90deg,#FF0000,#FFFF00,#00FF00,#00FFFF,#0000FF,#FF00FF,#FF0000)]">
        <Slider.Range className="absolute h-full" />
      </Slider.Track>
      <Slider.Thumb aria-label={t("colorPicker.hue")} className={thumbClass} />
    </Slider.Root>
  );
};

const ColorPickerAlpha = () => {
  const { t } = useTranslation("ui");
  const { hue, saturation, brightness, alpha, update } = useColorPicker();
  const solid = Color.hsv(hue, saturation, brightness).hex();

  return (
    <Slider.Root
      className="relative flex h-5 w-full touch-none items-center"
      max={100}
      step={1}
      value={[alpha]}
      onValueChange={([next]) => update({ alpha: next })}
    >
      <Slider.Track
        className="relative h-3 w-full grow overflow-hidden rounded-full"
        style={{
          background:
            'url("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAYAAAAf8/9hAAAAMUlEQVQ4T2NkYGAQYcAP3uCTZhw1gGGYhAGBZIA/nYDCgBDAm9BGDWAAJyRCgLaBCAAgXwixzAS0pgAAAABJRU5ErkJggg==") left center',
        }}
      >
        <div
          className="absolute inset-0"
          style={{ background: `linear-gradient(90deg, transparent, ${solid})` }}
        />
        <Slider.Range className="absolute h-full bg-transparent" />
      </Slider.Track>
      <Slider.Thumb aria-label={t("colorPicker.alpha")} className={thumbClass} />
    </Slider.Root>
  );
};

interface EyeDropperApi {
  open: () => Promise<{ sRGBHex: string }>;
}

/** The browser's eyedropper, where it has one. */
const eyeDropper = () => (window as unknown as { EyeDropper?: new () => EyeDropperApi }).EyeDropper;

const ColorPickerEyeDropper = () => {
  const { t } = useTranslation("ui");
  const { update } = useColorPicker();
  const EyeDropper = eyeDropper();
  if (!EyeDropper) return null;

  const pick = async () => {
    try {
      const { sRGBHex } = await new EyeDropper().open();
      update({ ...hsvaOf(sRGBHex), alpha: 100 });
    } catch {
      // Closed without a pick.
    }
  };

  return (
    <Button
      type="button"
      variant="outline"
      size="icon"
      className="size-8 shrink-0 text-muted-foreground"
      aria-label={t("colorPicker.eyedropper")}
      title={t("colorPicker.eyedropper")}
      onClick={pick}
    >
      <PipetteIcon className="size-4" />
    </Button>
  );
};

const FORMATS = ["hex", "rgb", "hsl"] as const;
type Format = (typeof FORMATS)[number];

/** A color written in a format, with its alpha where it has some to show. */
const formatted = (color: ReturnType<typeof Color>, format: Format, translucent: boolean) => {
  const alpha = translucent && color.alpha() < 1 ? Number(color.alpha().toFixed(2)) : null;
  if (format === "rgb") {
    const [r, g, b] = color.rgb().round().array();
    return alpha === null ? `rgb(${r}, ${g}, ${b})` : `rgba(${r}, ${g}, ${b}, ${alpha})`;
  }
  if (format === "hsl") {
    const [h, s, l] = color.hsl().round().array();
    return alpha === null ? `hsl(${h}, ${s}%, ${l}%)` : `hsla(${h}, ${s}%, ${l}%, ${alpha})`;
  }
  return alpha === null ? color.hex() : color.hexa();
};

const HEX_DIGITS = "0123456789abcdefABCDEF";

/** A color typed or pasted in any format: a hex with or without its `#`
 *  (3, 4, 6 or 8 digits), `rgb()`, `hsl()` or a CSS name. */
const parse = (text: string): Hsva | null => {
  const trimmed = text.trim();
  const bareHex =
    [3, 4, 6, 8].includes(trimmed.length) &&
    [...trimmed].every((digit) => HEX_DIGITS.includes(digit));
  try {
    return hsvaOf(bareHex ? `#${trimmed}` : trimmed);
  } catch {
    return null;
  }
};

/** The color's value in the format chosen, which takes any format typed or
 *  pasted; the format menu; and the eyedropper. */
const ColorPickerValue = () => {
  const { t } = useTranslation("ui");
  const picker = useColorPicker();
  const [format, setFormat] = useState<Format>("hex");
  const color = colorOf(picker);
  const shown = picker.empty ? "" : formatted(color, format, picker.translucent);
  const [text, setText] = useState(shown);
  const [prevShown, setPrevShown] = useState(shown);
  if (prevShown !== shown) {
    setPrevShown(shown);
    setText(shown);
  }

  const commit = () => {
    const parsed = parse(text);
    if (parsed) picker.update(parsed);
    else setText(shown);
  };

  return (
    <div className="flex items-center gap-2">
      <span
        aria-hidden="true"
        className="size-8 shrink-0 rounded-md border"
        style={{ backgroundColor: picker.empty ? undefined : color.hexa() }}
      />
      <Input
        aria-label={t("colorPicker.value")}
        className="h-8 min-w-0 px-2 font-mono text-xs"
        spellCheck={false}
        autoComplete="off"
        placeholder={t("colorPicker.none")}
        value={text}
        onChange={(event) => setText(event.target.value)}
        onBlur={commit}
        onKeyDown={(event) => {
          if (event.key === "Enter") event.currentTarget.blur();
        }}
      />
      <Select value={format} onValueChange={(next) => setFormat(next as Format)}>
        <SelectTrigger aria-label={t("colorPicker.format")} className="h-8 w-20 shrink-0 text-xs">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {FORMATS.map((option) => (
            <SelectItem className="text-xs" key={option} value={option}>
              {option.toUpperCase()}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      <ColorPickerEyeDropper />
    </div>
  );
};

/**
 * The Custom tab: the field, the hue (and opacity, where the picker takes
 * transparency) and the value, typed in HEX, RGB or HSL. `value` is a hex, or
 * empty for none; each move reports the hex it lands on. `ColorPickerPopover`
 * loads it when the tab first opens.
 */
export const ColorPickerPanel = ({
  value,
  alpha = false,
  onChange,
}: {
  value: string;
  alpha?: boolean;
  onChange: (hex: string) => void;
}) => (
  <ColorPicker value={value} translucent={alpha} onChange={onChange}>
    <div className="space-y-3">
      <ColorPickerSelection className="h-40 w-full rounded-md border" />
      <ColorPickerHue />
      {alpha ? <ColorPickerAlpha /> : null}
      <ColorPickerValue />
    </div>
  </ColorPicker>
);
