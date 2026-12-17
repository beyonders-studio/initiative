import { SunMoon } from "lucide-react";
import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { useAuth } from "@/hooks/useAuth";
import { effectiveThemeColors } from "@/hooks/useColorTheme";
import { getItem, removeItem, setItem } from "@/lib/storage";
import { DEFAULT_THEME } from "@/lib/themes";
import { type PageMenus, RibbonChoices, RibbonSubmenu } from "@/ui/ribbon";

const MODES = ["light", "dark"] as const;
type Mode = (typeof MODES)[number];

/**
 * Whether one document's page is light or dark: the reader's app until they
 * pick for this document, which this device remembers. `paper` is how the
 * page is then drawn.
 */
export const useLightOrDark = (communityId: number, fileId: number) => {
  const { t } = useTranslation(["files", "nav"]);
  const { user } = useAuth();
  const key = `initiative-page-mode:${communityId}:${fileId}`;
  // Kept with its key: the page is the same component for the next file.
  const [picked, setPicked] = useState<{ key: string; mode: Mode | undefined } | null>(null);
  const stored = useMemo(() => MODES.find((mode) => mode === getItem(key)), [key]);
  const mode = picked?.key === key ? picked.mode : stored;
  const colorTheme = user?.color_theme ?? DEFAULT_THEME;
  const paper = useMemo<PageMenus["paper"]>(
    () => mode && { className: mode, style: effectiveThemeColors(colorTheme, mode) },
    [mode, colorTheme]
  );

  const choice = (value: Mode | undefined, label: string) => ({
    id: value ?? "app",
    label,
    active: value === mode,
    run: () => {
      setPicked({ key, mode: value });
      void (value ? setItem(key, value) : removeItem(key));
    },
  });
  const choices = [
    choice(undefined, t("detail.matchInitiative")),
    choice("light", t("nav:themeLight")),
    choice("dark", t("nav:themeDark")),
  ];
  return {
    paper,
    item: (
      <RibbonSubmenu
        icon={<SunMoon />}
        label={t("detail.lightOrDark")}
        value={choices.find(({ active }) => active)?.label}
      >
        <RibbonChoices choices={choices} />
      </RibbonSubmenu>
    ),
  };
};
