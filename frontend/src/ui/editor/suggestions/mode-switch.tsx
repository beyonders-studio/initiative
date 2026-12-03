import { EyeIcon, type LucideIcon, PencilIcon, PencilLineIcon } from "lucide-react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";

import type { SuggestionMode } from "./suggestions-extension";

/** Each mode's icon, wherever the mode is shown. */
export const MODE_ICONS: Readonly<Record<SuggestionMode, LucideIcon>> = {
  editing: PencilIcon,
  suggesting: PencilLineIcon,
  viewing: EyeIcon,
};

/** Outlined in Editing, filled in a mode that limits what a click does, so
 *  that mode stands out. */
export const modeVariant = (mode: SuggestionMode) => (mode === "editing" ? "outline" : "secondary");

/**
 * The switch between Editing and Viewing on something that takes no
 * suggestions: the mode's icon and name at every width, since it is what
 * shows the mode. Suggesting, where a page has it, switches to Viewing.
 */
export function ModeSwitch({
  mode,
  onChange,
}: {
  mode: SuggestionMode;
  onChange: (next: SuggestionMode) => void;
}) {
  const { t } = useTranslation("editor");
  const next = mode === "viewing" ? "editing" : "viewing";
  const Icon = MODE_ICONS[mode];
  const name = t(`suggestions.modes.${mode}`);
  return (
    <Button
      type="button"
      variant={modeVariant(mode)}
      size="sm"
      onClick={() => onChange(next)}
      aria-label={t("suggestions.switch", { mode: name, next: t(`suggestions.modes.${next}`) })}
    >
      <Icon className="size-4" />
      {name}
    </Button>
  );
}
