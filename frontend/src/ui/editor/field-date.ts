import { format as formatWith } from "date-fns";

import { dateLocale } from "@/ui/lib/useDateLocale";

/** How a date that updates by itself is written: in one of Word's date
 *  pictures (`dddd, MMMM d, yyyy`), in the language it was put in in. */
export interface DateLook {
  format: string;
  lang: string;
}

const EVERYWHERE = ["yyyy-MM-dd", "HH:mm"];

const FORMATS: Record<string, readonly string[]> = {
  en: [
    "M/d/yyyy",
    "dd/MM/yyyy",
    "MMMM d, yyyy",
    "d MMMM yyyy",
    "dddd, MMMM d, yyyy",
    "MMM d, yyyy",
    "h:mm AM/PM",
    "M/d/yyyy h:mm AM/PM",
  ],
  de: ["dd.MM.yyyy", "d. MMMM yyyy", "dddd, d. MMMM yyyy", "d. MMM yyyy", "dd.MM.yyyy HH:mm"],
  es: [
    "dd/MM/yyyy",
    "d 'de' MMMM 'de' yyyy",
    "dddd, d 'de' MMMM 'de' yyyy",
    "d MMM yyyy",
    "dd/MM/yyyy HH:mm",
  ],
  fr: ["dd/MM/yyyy", "d MMMM yyyy", "dddd d MMMM yyyy", "d MMM yyyy", "dd/MM/yyyy HH:mm"],
};

/** The ways to write a date in a language. */
export const dateFormats = (lang: string): readonly string[] => [
  ...(FORMATS[lang] ?? FORMATS.en),
  ...EVERYWHERE,
];

/** Word's picture in date-fns' letters: words of its own quoted, as is any
 *  letter Word gives no meaning. */
const PIECES = /'[^']*'|AM\/PM|([dMyHhms])\1*|[A-Za-z]+|[^A-Za-z']+/gi;

const inDateFns = (picture: string): string =>
  (picture.match(PIECES) ?? [])
    .map((piece) => {
      if (/^am\/pm$/i.test(piece)) return "a";
      if (/^d{3,}$/.test(piece)) return piece.length === 3 ? "EEE" : "EEEE";
      if (/^y+$/.test(piece)) return piece.length > 2 ? "yyyy" : "yy";
      if (/^M+$/.test(piece)) return piece.slice(0, 4);
      if (/^(d+|H+|h+|m+|s+)$/.test(piece)) return piece.slice(0, 2);
      return /^[A-Za-z]/.test(piece) ? `'${piece}'` : piece;
    })
    .join("");

export const writeDate = ({ format, lang }: DateLook, at: Date = new Date()): string =>
  formatWith(at, inDateFns(format), { locale: dateLocale(lang) });
