/**
 * A document's or a spreadsheet's Theme button: Brand, the built-in themes
 * and the reader's own, a click putting the file on one; and Customize, which
 * edits the file's theme in place.
 *
 * A file keeps a copy of its theme, so it looks the same to everybody however
 * its maker's themes change later. A theme the list does not hold (somebody
 * else's, or one from the marketplace) is listed first, with Save to my themes.
 */

import { Check, Palette, X } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import type { FileRead, Theme } from "@/api/generated/initiativeAPI.schemas";
import { useUpdateFile } from "@/hooks/useFiles";
import { useCustomThemes } from "@/hooks/useUsers";
import { getErrorMessage } from "@/lib/errorMessage";
import { toast } from "@/lib/mascotToast";
import { Button } from "@/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/ui/dialog";
import { DEFAULT_FONT_NAME, fontOf } from "@/ui/fonts";
import { BRAND_COLOR_ROLES, BRAND_FONT_ROLES, useBrand } from "@/ui/host";
import { Input } from "@/ui/input";
import { Label } from "@/ui/label";
import { cn } from "@/ui/lib/utils";
import { Popover, PopoverContent, PopoverTrigger } from "@/ui/popover";
import { SelectItem } from "@/ui/select";
import { BUILT_IN_THEMES, brandTheme, sameTheme, themeFamily } from "@/ui/theme";
import { FontSelect, ThemeColorField } from "@/ui/theme-fields";

/** A theme's fonts as Customize offers them: the app's own and the menu's.
 *  A brand's uploaded font is the brand's alone, so a copy takes the app's. */
const offeredFonts = (theme: Theme): Theme => {
  const offered = (name: string) =>
    name === DEFAULT_FONT_NAME || fontOf(name) ? name : DEFAULT_FONT_NAME;
  return {
    ...theme,
    fonts: { heading: offered(theme.fonts.heading), body: offered(theme.fonts.body) },
  };
};

export const ThemeMenu = ({ file }: { file: FileRead }) => {
  const { t } = useTranslation("files");
  const brand = useBrand();
  const updateFile = useUpdateFile(file.id, {
    onError: (error) => toast.error(getErrorMessage(error, "files:theme.changeFailed")),
  });
  const mine = useCustomThemes();
  const [open, setOpen] = useState(false);
  const [customizing, setCustomizing] = useState(false);

  const brandName = t("theme.brand");
  const onBrand = brandTheme(brand, brandName);
  const current = file.theme ?? null;
  const builtInName = (theme: Theme) =>
    BUILT_IN_THEMES.some((builtIn) => sameTheme(builtIn, theme))
      ? t(`theme.builtIn.${theme.name.toLowerCase()}` as never, { defaultValue: theme.name })
      : theme.name;
  const listed = [...BUILT_IN_THEMES, ...mine.themes];
  const unlisted = current && !listed.some((theme) => sameTheme(theme, current)) ? current : null;

  const setTheme = (theme: Theme | null) => {
    if (theme === current || (theme && current && sameTheme(theme, current))) return;
    updateFile.mutate({ theme });
  };
  // Customize starts from the theme the file has. Brand or a built-in one
  // changed is no longer itself, so it goes by a name of its own.
  const starting = current ?? onBrand ?? BUILT_IN_THEMES[0];
  const startingPoint = offeredFonts(
    current && !BUILT_IN_THEMES.some((theme) => sameTheme(theme, current))
      ? starting
      : { ...starting, name: t("theme.custom") }
  );
  const saveToMine = (theme: Theme) =>
    mine.add(theme).then(() => toast.success(t("theme.saved", { name: theme.name })));

  if (!file.can.edit) return null;

  const row = (key: string, theme: Theme, { isBrand = false, removable = false } = {}) => {
    const name = isBrand ? brandName : builtInName(theme);
    const chosen = isBrand ? current === null : current !== null && sameTheme(theme, current);
    return (
      <li key={key} className="flex items-center gap-1">
        <button
          type="button"
          aria-pressed={chosen}
          className={cn(
            "flex min-w-0 flex-1 items-center gap-2 rounded-md px-2 py-1.5 text-left hover:bg-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
            chosen && "bg-accent"
          )}
          disabled={updateFile.isPending}
          onClick={() => setTheme(isBrand ? null : theme)}
        >
          <span className="flex shrink-0 gap-0.5" aria-hidden="true">
            {BRAND_COLOR_ROLES.map((role) => (
              <span
                key={role}
                className="size-3.5 rounded-sm border border-foreground/15"
                style={{ backgroundColor: theme.colors[role] }}
              />
            ))}
          </span>
          <span
            className="min-w-0 flex-1 truncate"
            style={{ fontFamily: themeFamily({ theme, brand: isBrand }, "heading") }}
          >
            {name}
          </span>
          {chosen ? <Check aria-hidden="true" className="size-4 shrink-0" /> : null}
        </button>
        {removable ? (
          <Button
            type="button"
            variant="ghost"
            size="icon"
            className="size-7 shrink-0"
            aria-label={t("theme.remove", { name })}
            disabled={mine.isPending}
            onClick={() => void mine.remove(theme)}
          >
            <X />
          </Button>
        ) : null}
      </li>
    );
  };

  return (
    <>
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger asChild>
          <Button type="button" variant="ghost" size="sm">
            <Palette className="h-4 w-4" />
            {t("theme.button")}
          </Button>
        </PopoverTrigger>
        <PopoverContent className="w-72 space-y-3 p-2" align="start">
          {unlisted ? (
            <section className="space-y-1">
              <ul>{row("file", unlisted)}</ul>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="w-full"
                disabled={mine.isPending}
                onClick={() => void saveToMine(unlisted)}
              >
                {t("theme.saveToMine")}
              </Button>
            </section>
          ) : null}
          <ul>
            {onBrand ? row("brand", onBrand, { isBrand: true }) : null}
            {BUILT_IN_THEMES.map((theme) => row(theme.name, theme))}
          </ul>
          {mine.themes.length ? (
            <section className="space-y-1">
              <h3 className="px-2 font-medium text-muted-foreground text-xs">{t("theme.yours")}</h3>
              <ul>
                {mine.themes.map((theme, index) =>
                  row(`mine-${index}`, theme, { removable: true })
                )}
              </ul>
            </section>
          ) : null}
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="w-full justify-start"
            onClick={() => {
              setOpen(false);
              setCustomizing(true);
            }}
          >
            {t("theme.customize")}
          </Button>
        </PopoverContent>
      </Popover>
      <Dialog open={customizing} onOpenChange={setCustomizing}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t("theme.customizeTitle")}</DialogTitle>
            <DialogDescription>{t("theme.customizeDescription")}</DialogDescription>
          </DialogHeader>
          {customizing ? (
            <CustomizeFields
              theme={startingPoint}
              busy={updateFile.isPending}
              onChange={(theme) => updateFile.mutate({ theme })}
              saving={mine.isPending}
              onSave={(theme) => void saveToMine(theme)}
            />
          ) : null}
        </DialogContent>
      </Dialog>
    </>
  );
};

/** The file's theme, each change saved to the file the moment it is made, as
 *  the brand settings save theirs. */
const CustomizeFields = ({
  theme,
  busy,
  onChange,
  saving,
  onSave,
}: {
  theme: Theme;
  busy: boolean;
  onChange: (theme: Theme) => void;
  saving: boolean;
  onSave: (theme: Theme) => void;
}) => {
  const { t } = useTranslation(["files", "ui"]);
  const [name, setName] = useState(theme.name);
  const rename = () => {
    const next = name.trim();
    if (next && next !== theme.name) onChange({ ...theme, name: next });
    else setName(theme.name);
  };

  return (
    <div className="space-y-5">
      <div className="space-y-1.5">
        <Label htmlFor="theme-name">{t("theme.name")}</Label>
        <Input
          id="theme-name"
          value={name}
          maxLength={64}
          disabled={busy}
          onChange={(event) => setName(event.target.value)}
          onBlur={rename}
        />
      </div>
      <fieldset className="space-y-2">
        <legend className="pb-1 font-medium text-sm">{t("theme.colors")}</legend>
        <div className="flex flex-wrap gap-x-6 gap-y-4">
          {BRAND_COLOR_ROLES.map((role) => (
            <ThemeColorField
              key={role}
              id={`theme-color-${role}`}
              role={role}
              value={theme.colors[role]}
              disabled={busy}
              onChange={(hex) => onChange({ ...theme, colors: { ...theme.colors, [role]: hex } })}
            />
          ))}
        </div>
      </fieldset>
      <fieldset className="space-y-3">
        <legend className="pb-1 font-medium text-sm">{t("theme.fonts")}</legend>
        {BRAND_FONT_ROLES.map((role) => (
          <div key={role} className="space-y-1.5">
            <Label htmlFor={`theme-font-${role}`}>{t(`ui:brandRole.${role}`)}</Label>
            <FontSelect
              id={`theme-font-${role}`}
              value={theme.fonts[role]}
              disabled={busy}
              onValueChange={(font) =>
                onChange({ ...theme, fonts: { ...theme.fonts, [role]: font } })
              }
            >
              <SelectItem value={DEFAULT_FONT_NAME}>{DEFAULT_FONT_NAME}</SelectItem>
            </FontSelect>
          </div>
        ))}
      </fieldset>
      <Button type="button" variant="outline" disabled={saving} onClick={() => onSave(theme)}>
        {t("theme.saveToMine")}
      </Button>
    </div>
  );
};
