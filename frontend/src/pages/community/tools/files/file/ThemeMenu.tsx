/**
 * A document's or a spreadsheet's Design tab: Brand, the built-in themes and
 * the reader's own, a click putting the file on one; the same themes' colors
 * and fonts, taken on their own; and Customize, which edits the file's theme
 * in place.
 *
 * Pointing at a theme, or moving to it with the keyboard, shows the file in
 * it; leaving it puts the file's own back.
 *
 * A file keeps a copy of its theme, so it looks the same to everybody however
 * its maker's themes change later. A theme the list does not hold (somebody
 * else's, or one from the marketplace) is listed first, with Save to my themes.
 */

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
import { PRIMARY_TEXT } from "@/ui/lib/theme-colors";
import { cn } from "@/ui/lib/utils";
import {
  RibbonButton,
  type RibbonChoice,
  RibbonChoices,
  RibbonGallery,
  type RibbonGroup,
  RibbonMenu,
} from "@/ui/ribbon";
import { RibbonIcon } from "@/ui/ribbon-icons";
import {
  BUILT_IN_THEMES,
  brandTheme,
  sameColors,
  sameFonts,
  sameTheme,
  themeFamily,
} from "@/ui/theme";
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

/** One theme as the tab lists it. */
interface Row {
  key: string;
  theme: Theme;
  name: string;
  /** The brand's own, which the file follows rather than copies. */
  isBrand?: boolean;
  /** The reader's own, which they can take out of the list. */
  isMine?: boolean;
}

/** A theme's three colors, as swatches. */
const Swatches = ({ theme }: { theme: Theme }) => (
  <span className="flex shrink-0 gap-0.5" aria-hidden="true">
    {BRAND_COLOR_ROLES.map((role) => (
      <span
        key={role}
        className="size-3.5 rounded-sm border border-foreground/15"
        style={{ backgroundColor: theme.colors[role] }}
      />
    ))}
  </span>
);

/**
 * The file's Design tab, and the Customize dialog it opens. The page draws
 * the dialog, and draws the file in `shown`: the theme pointed at, then the one being
 * saved until the file comes back with it, then the file's own.
 */
export const useThemeMenu = (file: FileRead | undefined) => {
  const { t } = useTranslation("files");
  const brand = useBrand();
  const updateFile = useUpdateFile(file?.id ?? 0, {
    onError: (error) => toast.error(getErrorMessage(error, "files:theme.changeFailed")),
  });
  const mine = useCustomThemes();
  const [customizing, setCustomizing] = useState(false);
  // Null in `theme` is Brand.
  const [pointedAt, setPointedAt] = useState<{ theme: Theme | null } | null>(null);

  if (!file?.can.edit) return { design: [], dialog: null, shown: file?.theme };

  const brandName = t("theme.brand");
  const onBrand = brandTheme(brand, brandName);
  const current = file.theme ?? null;
  const builtInName = (theme: Theme) =>
    BUILT_IN_THEMES.some((builtIn) => sameTheme(builtIn, theme))
      ? t(`theme.builtIn.${theme.name.toLowerCase()}` as never, { defaultValue: theme.name })
      : theme.name;
  const listed = [...BUILT_IN_THEMES, ...mine.themes];
  const unlisted = current && !listed.some((theme) => sameTheme(theme, current)) ? current : null;

  const rows = (themes: readonly Theme[], prefix: string): Row[] =>
    themes.map((theme, index) => ({
      key: `${prefix}-${index}`,
      theme,
      name: builtInName(theme),
    }));
  const all: Row[] = [
    ...(unlisted ? rows([unlisted], "file") : []),
    ...(onBrand ? [{ key: "brand", theme: onBrand, name: brandName, isBrand: true }] : []),
    ...rows(BUILT_IN_THEMES, "builtIn"),
    ...rows(mine.themes, "mine").map((row) => ({ ...row, isMine: true })),
  ];
  const chosen = all.find((row) =>
    row.isBrand ? current === null : current !== null && sameTheme(row.theme, current)
  );

  const setTheme = (theme: Theme | null) => {
    if (updateFile.isPending || theme === current) return;
    if (theme && current && sameTheme(theme, current)) return;
    updateFile.mutate({ theme });
  };
  // A change starts from the theme the file has. Brand or a built-in one
  // changed is no longer itself, so it goes by a name of its own.
  const starting = current ?? onBrand ?? BUILT_IN_THEMES[0];
  const startingPoint = offeredFonts(
    current && !BUILT_IN_THEMES.some((theme) => sameTheme(theme, current))
      ? starting
      : { ...starting, name: t("theme.custom") }
  );
  const saveToMine = (theme: Theme) =>
    mine.add(theme).then(() => toast.success(t("theme.saved", { name: theme.name })));

  const onTry = (theme: Theme | null) => (trying: boolean) =>
    setPointedAt(trying ? { theme } : null);
  // One part of each theme, put on the file's own.
  const part = (
    isSame: (a: Theme, b: Theme) => boolean,
    changed: (theme: Theme) => Theme,
    drawn: (row: Row) => Omit<RibbonChoice, "id" | "run">
  ) =>
    all
      .filter((row, at) => all.findIndex((other) => isSame(other.theme, row.theme)) === at)
      .map((row) => {
        const theme = changed(row.theme);
        return {
          id: row.key,
          active: isSame(row.theme, starting),
          run: () => setTheme(theme),
          onTry: onTry(theme),
          ...drawn(row),
        };
      });
  const leaveMenu = (open: boolean) => (open ? undefined : setPointedAt(null));

  const design: RibbonGroup[] = [
    {
      id: "themes",
      label: t("theme.themes"),
      node: (
        <RibbonGallery
          label={t("theme.themes")}
          beside={4}
          current={chosen?.name ?? brandName}
          tiles={all.map((row) => ({
            id: row.key,
            label: row.name,
            active: row === chosen,
            run: () => setTheme(row.isBrand ? null : row.theme),
            onTry: onTry(row.isBrand ? null : row.theme),
            remove: row.isMine
              ? {
                  label: t("theme.remove", { name: row.name }),
                  run: () => void mine.remove(row.theme),
                }
              : undefined,
            node: (
              <>
                <span
                  className={cn("text-lg leading-tight", PRIMARY_TEXT)}
                  style={{
                    ["--theme-primary" as string]: row.theme.colors.primary,
                    fontFamily: themeFamily(
                      { theme: row.theme, brand: Boolean(row.isBrand) },
                      "heading"
                    ),
                  }}
                  aria-hidden="true"
                >
                  Aa
                </span>
                <Swatches theme={row.theme} />
                <span className="max-w-full truncate text-xs">{row.name}</span>
              </>
            ),
          }))}
        />
      ),
    },
    {
      id: "theme",
      label: t("theme.thisTheme"),
      node: (
        <>
          <RibbonMenu
            icon={<RibbonIcon name="colors" />}
            label={t("theme.colors")}
            onOpenChange={leaveMenu}
          >
            <RibbonChoices
              choices={part(
                sameColors,
                ({ colors }) => ({ ...startingPoint, colors }),
                ({ name, theme }) => ({ label: name, icon: <Swatches theme={theme} /> })
              )}
            />
          </RibbonMenu>
          <RibbonMenu
            icon={<RibbonIcon name="fonts" />}
            label={t("theme.fonts")}
            onOpenChange={leaveMenu}
          >
            <RibbonChoices
              choices={part(
                sameFonts,
                (theme) => ({ ...startingPoint, fonts: offeredFonts(theme).fonts }),
                ({ theme, isBrand }) => {
                  const family = (role: "heading" | "body") =>
                    themeFamily({ theme, brand: Boolean(isBrand) }, role);
                  return {
                    label: theme.fonts.heading,
                    style: { fontFamily: family("heading") },
                    note: <span style={{ fontFamily: family("body") }}>{theme.fonts.body}</span>,
                  };
                }
              )}
            />
          </RibbonMenu>
          <RibbonButton
            icon={<RibbonIcon name="customize" />}
            label={t("theme.customize")}
            onClick={() => setCustomizing(true)}
          />
          <RibbonButton
            icon={<RibbonIcon name="save" />}
            label={t("theme.saveToMine")}
            disabled={!unlisted || mine.isPending}
            onClick={() => unlisted && void saveToMine(unlisted)}
          />
        </>
      ),
    },
  ];

  const sending = updateFile.isPending ? updateFile.variables : undefined;
  const trying =
    pointedAt ?? (sending && "theme" in sending ? { theme: sending.theme ?? null } : null);

  return {
    shown: trying ? trying.theme : current,
    design,
    dialog: (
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
    ),
  };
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
            />
          </div>
        ))}
      </fieldset>
      <Button type="button" variant="outline" disabled={saving} onClick={() => onSave(theme)}>
        {t("theme.saveToMine")}
      </Button>
    </div>
  );
};
