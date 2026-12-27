import type { Locale } from "date-fns";
import { de, enUS, es, fr } from "date-fns/locale";
import { useMemo } from "react";
import { useTranslation } from "react-i18next";

const LOCALE_MAP: Record<string, Locale> = {
  en: enUS,
  es: es,
  fr: fr,
  de: de,
};

/** The date-fns Locale of a language, `enUS` for one it has none for. */
export const dateLocale = (language: string): Locale => LOCALE_MAP[language] ?? enUS;

/**
 * Returns the date-fns Locale matching the current i18n language.
 * Falls back to `enUS` for unknown languages.
 */
export const useDateLocale = (): Locale => {
  const { i18n } = useTranslation();
  return useMemo(() => dateLocale(i18n.language), [i18n.language]);
};
