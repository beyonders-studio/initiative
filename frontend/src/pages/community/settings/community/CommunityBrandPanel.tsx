/**
 * The community's brand: five named colors and two fonts, Heading and Body.
 *
 * The colors come first in every color picker in the community and the fonts
 * first in its font menus; the community home sets its name in the Heading
 * font. Each font is one the font menu offers or a file uploaded here, and
 * each change saves the moment it is made, as the artwork above does.
 *
 * Where the community's plan does not include branding, what it already has
 * is listed and can be removed; nothing can be added.
 */

import { X } from "lucide-react";
import { type ChangeEvent, type ReactNode, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  getReadCommunityBrandQueryKey,
  setCommunityBrand,
  setCommunityBrandFont,
  useReadCommunityBrand,
  useReadCommunityEntitlements,
} from "@/api/generated/communities/communities";
import type { Brand, BrandFont, CommunityRead } from "@/api/generated/initiativeAPI.schemas";
import { SettingsSection } from "@/components/settings/SettingsSection";
import { useApiMutation } from "@/hooks/useApiMutation";
import { getErrorMessage } from "@/lib/errorMessage";
import { toast } from "@/lib/mascotToast";
import { queryClient } from "@/lib/queryClient";
import { Button } from "@/ui/button";
import { ColorPickerPopover } from "@/ui/color-picker-popover";
import { FONTS } from "@/ui/fonts";
import {
  BRAND_COLOR_ROLES,
  BRAND_FONT_ROLES,
  type BrandColorRole,
  type BrandFontRole,
  brandFamily,
} from "@/ui/host";
import { Input } from "@/ui/input";
import { Label } from "@/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";
import { Skeleton } from "@/ui/skeleton";

/** Where an unset color's picker opens. */
const START_COLOR = "#808080";
/** The Select's value for a role's uploaded font. */
const UPLOADED = "uploaded";
const FONT_FILES = ".woff2,.woff,.ttf,.otf";

export const CommunityBrandPanel = ({ community }: { community: CommunityRead }) => {
  const { t } = useTranslation(["communities", "ui", "common"]);
  const brandQuery = useReadCommunityBrand(community.id);
  const brand = brandQuery.data;
  const entitlements = useReadCommunityEntitlements(community.id);
  const mayBrand = entitlements.data?.branding_enabled ?? true;
  const colors = brand?.colors ?? {};
  const fonts = brand?.fonts ?? {};

  const save = useApiMutation(
    {
      mutationFn: async (write: () => Promise<Brand>) =>
        queryClient.setQueryData(getReadCommunityBrandQueryKey(community.id), await write()),
    },
    {
      onSuccess: () => toast.success(t("communities:settings.brand.saved")),
      onError: (error) => toast.error(getErrorMessage(error, "communities:settings.brand.failed")),
    }
  );
  const put = (next: Brand) => save.mutate(() => setCommunityBrand(community.id, next));

  const uploadRole = useRef<BrandFontRole>("heading");
  const fileInput = useRef<HTMLInputElement>(null);
  const upload = (role: BrandFontRole) => {
    uploadRole.current = role;
    fileInput.current?.click();
  };
  const pickFile = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    const name = file.name.replace(/\.[^.]+$/, "").slice(0, 64);
    save.mutate(() =>
      setCommunityBrandFont(community.id, uploadRole.current, { file, name: name || file.name })
    );
  };

  const setColor = (role: BrandColorRole, value: string | null) => {
    const { [role]: _, ...rest } = colors;
    put({ fonts, colors: value ? { ...rest, [role]: value } : rest });
  };
  const setFont = (role: BrandFontRole, name: string | null) => {
    const { [role]: _, ...rest } = fonts;
    put({ colors, fonts: name ? { ...rest, [role]: { name } } : rest });
  };
  const renameFont = (role: BrandFontRole, name: string) => {
    const font = fonts[role];
    if (!font || !name.trim() || name === font.name) return;
    put({ colors, fonts: { ...fonts, [role]: { ...font, name } } });
  };

  const setColors = BRAND_COLOR_ROLES.filter((role) => colors[role]);
  const setFonts = BRAND_FONT_ROLES.filter((role) => fonts[role]);
  const removeButton = (label: string, onClick: () => void) => (
    <Button
      type="button"
      variant="ghost"
      size="icon"
      aria-label={label}
      disabled={save.isPending}
      onClick={onClick}
    >
      <X />
    </Button>
  );

  // Every save sends the whole brand, so nothing is offered until it is known.
  if (!brand) {
    return (
      <SettingsSection title={t("communities:settings.brand.title")} contentClassName="space-y-3">
        {brandQuery.isError ? (
          <>
            <p className="text-muted-foreground text-sm">
              {t("communities:settings.brand.loadFailed")}
            </p>
            <Button type="button" variant="outline" onClick={() => brandQuery.refetch()}>
              {t("common:tryAgain")}
            </Button>
          </>
        ) : (
          <Skeleton className="h-24 w-full" />
        )}
      </SettingsSection>
    );
  }

  if (!mayBrand) {
    return (
      <SettingsSection title={t("communities:settings.brand.title")} contentClassName="space-y-3">
        <p className="text-muted-foreground text-sm">
          {t("communities:settings.brand.notIncluded")}
        </p>
        {[...setColors, ...setFonts].map((role) => {
          const label = t(`ui:brandRole.${role}`);
          const color = role in colors ? colors[role as BrandColorRole] : undefined;
          return (
            <div key={role} className="flex items-center gap-3 text-sm">
              {color ? (
                <span
                  aria-hidden="true"
                  className="size-6 rounded-md border"
                  style={{ backgroundColor: color }}
                />
              ) : null}
              <span className="font-medium">{label}</span>
              <span className="text-muted-foreground">
                {color ?? fonts[role as BrandFontRole]?.name}
              </span>
              {removeButton(t("communities:settings.brand.remove", { role: label }), () =>
                color
                  ? setColor(role as BrandColorRole, null)
                  : setFont(role as BrandFontRole, null)
              )}
            </div>
          );
        })}
      </SettingsSection>
    );
  }

  return (
    <SettingsSection
      title={t("communities:settings.brand.title")}
      description={t("communities:settings.brand.description")}
      contentClassName="space-y-6"
    >
      <fieldset className="space-y-3">
        <legend className="pb-2 font-medium text-sm">
          {t("communities:settings.brand.colors")}
        </legend>
        <div className="flex flex-wrap gap-x-6 gap-y-4">
          {BRAND_COLOR_ROLES.map((role) => {
            const label = t(`ui:brandRole.${role}`);
            const color = colors[role];
            return (
              <div key={role} className="space-y-1.5">
                <Label htmlFor={`brand-color-${role}`}>{label}</Label>
                <div className="flex items-center gap-1">
                  <ColorPickerPopover
                    id={`brand-color-${role}`}
                    value={color ?? START_COLOR}
                    opaque
                    disabled={save.isPending}
                    onChangeComplete={(next) => setColor(role, next)}
                    triggerLabel={label}
                    className={color ? undefined : "text-muted-foreground"}
                  />
                  {color
                    ? removeButton(t("communities:settings.brand.remove", { role: label }), () =>
                        setColor(role, null)
                      )
                    : null}
                </div>
              </div>
            );
          })}
        </div>
      </fieldset>

      <fieldset className="space-y-4">
        <legend className="pb-2 font-medium text-sm">
          {t("communities:settings.brand.fonts")}
        </legend>
        <input
          ref={fileInput}
          type="file"
          accept={FONT_FILES}
          className="hidden"
          onChange={pickFile}
        />
        {BRAND_FONT_ROLES.map((role) => (
          <BrandFontRow
            key={role}
            role={role}
            font={fonts[role]}
            sample={community.name}
            busy={save.isPending}
            onPick={(name) => setFont(role, name)}
            onRename={(name) => renameFont(role, name)}
            onUpload={() => upload(role)}
            remove={removeButton(
              t("communities:settings.brand.remove", { role: t(`ui:brandRole.${role}`) }),
              () => setFont(role, null)
            )}
          />
        ))}
        <p className="text-muted-foreground text-sm">
          {t("communities:settings.brand.uploadHint")}
        </p>
      </fieldset>
    </SettingsSection>
  );
};

interface BrandFontRowProps {
  role: BrandFontRole;
  font: BrandFont | undefined;
  sample: string;
  busy: boolean;
  onPick: (name: string) => void;
  onRename: (name: string) => void;
  onUpload: () => void;
  remove: ReactNode;
}

/** One role's font: picked from the menu's fonts or uploaded, its name, and
 *  the community's name set in it. */
const BrandFontRow = ({
  role,
  font,
  sample,
  busy,
  onPick,
  onRename,
  onUpload,
  remove,
}: BrandFontRowProps) => {
  const { t } = useTranslation(["communities", "ui"]);
  const label = t(`ui:brandRole.${role}`);
  const [name, setName] = useState(font?.name ?? "");
  const [shown, setShown] = useState(font);
  if (shown !== font) {
    setShown(font);
    setName(font?.name ?? "");
  }

  return (
    <div className="space-y-2">
      <Label htmlFor={`brand-font-${role}`}>{label}</Label>
      <div className="flex flex-wrap items-center gap-2">
        <Select
          value={font ? (font.url ? UPLOADED : font.name) : ""}
          onValueChange={(value) => value !== UPLOADED && onPick(value)}
          disabled={busy}
        >
          <SelectTrigger id={`brand-font-${role}`} className="w-56">
            <SelectValue placeholder={t("communities:settings.brand.fontNone")} />
          </SelectTrigger>
          <SelectContent>
            {font?.url ? <SelectItem value={UPLOADED}>{font.name}</SelectItem> : null}
            {FONTS.map((offered) => (
              <SelectItem
                key={offered.name}
                value={offered.name}
                style={{ fontFamily: offered.family }}
              >
                {offered.name}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Button type="button" variant="outline" disabled={busy} onClick={onUpload}>
          {t("communities:settings.brand.upload")}
        </Button>
        {font ? remove : null}
      </div>
      {font?.url ? (
        <Input
          aria-label={t("communities:settings.brand.fontName", { role: label })}
          className="w-56"
          value={name}
          maxLength={64}
          disabled={busy}
          onChange={(event) => setName(event.target.value)}
          onBlur={() => onRename(name.trim())}
        />
      ) : null}
      {font ? (
        <p className="text-2xl" style={{ fontFamily: brandFamily(role) }}>
          {sample}
        </p>
      ) : null}
    </div>
  );
};
