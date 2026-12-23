import { useTranslation } from "react-i18next";

import { useMetric } from "@/ui/host";
import { numberFormat } from "@/ui/lib/intl";

/** Word's unit of length: a twentieth of a point. */
export const TWIPS_PER_INCH = 1440;

/** The editor's pixels in a twip: its 16px text is Word's 11pt. */
export const PX_PER_TWIP = 16 / 11 / 20;

/** The unit lengths are shown and typed in. */
export interface LengthUnit {
  /** How many twips make one. */
  twips: number;
  /** How many of the editor's pixels make one. */
  px: number;
  /** What a number box steps by. */
  step: number;
  /** A number of them, in words: `8.5″`, `21 cm`. */
  format: (value: number) => string;
}

/** The reader's unit of length: inches, or centimeters where they measure in
 *  metric. */
export const useLengthUnit = (): LengthUnit => {
  const { i18n } = useTranslation();
  const metric = useMetric();
  const twips = metric ? TWIPS_PER_INCH / 2.54 : TWIPS_PER_INCH;
  const words = numberFormat(i18n.resolvedLanguage ?? i18n.language, {
    style: "unit",
    unit: metric ? "centimeter" : "inch",
    unitDisplay: metric ? "short" : "narrow",
    maximumFractionDigits: 2,
  });
  return {
    twips,
    px: twips * PX_PER_TWIP,
    step: metric ? 0.25 : 0.1,
    format: (value) => words.format(value),
  };
};
