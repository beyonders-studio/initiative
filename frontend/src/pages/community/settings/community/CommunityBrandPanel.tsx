/**
 * The community's brand: three colors, Primary, Secondary and Accent, which
 * start as defaults, and two fonts, Heading and Body, which start as the
 * app's own.
 *
 * The colors come first in every color picker in the community and the fonts
 * first in its font menus; the community home sets its titles in the Heading
 * font and the rest in the Body font. Each font is one the font menu offers
 * or a file uploaded here, and each change saves the moment it is made, as
 * the artwork above does. The app's own font is a role the brand leaves unset.
 *
 * Where the community's plan does not include branding, its brand is shown as
 * it is and its fonts can only go back to the app's own.
 */

import { X } from "lucide-react";
import { type ChangeEvent, useRef, useState } from "react";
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
import { DEFAULT_FONT_NAME } from "@/ui/fonts";
import {
  BRAND_COLOR_ROLES,
  BRAND_FONT_ROLES,
  type BrandColorRole,
  type BrandFontRole,
  brandFamily,
} from "@/ui/host";
import { Input } from "@/ui/input";
import { Label } from "@/ui/label";
import { SelectItem } from "@/ui/select";
import { Skeleton } from "@/ui/skeleton";
import { FontSelect, ThemeColorField } from "@/ui/theme-fields";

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

  const setColor = (role: BrandColorRole, value: string) =>
    put({ fonts, colors: { ...colors, [role]: value } });
  const setFont = (role: BrandFontRole, name: string) => {
    const { [role]: _, ...rest } = fonts;
    put({ colors, fonts: name === DEFAULT_FONT_NAME ? rest : { ...rest, [role]: { name } } });
  };
  const renameFont = (role: BrandFontRole, name: string) => {
    const font = fonts[role];
    if (!font || !name.trim() || name === font.name) return;
    put({ colors, fonts: { ...fonts, [role]: { ...font, name } } });
  };

  const setColors = BRAND_COLOR_ROLES.filter((role) => colors[role]);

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
        {[...setColors, ...BRAND_FONT_ROLES].map((role) => {
          const label = t(`ui:brandRole.${role}`);
          const color = role in colors ? colors[role as BrandColorRole] : undefined;
          const font = color ? undefined : fonts[role as BrandFontRole];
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
                {color ?? font?.name ?? DEFAULT_FONT_NAME}
              </span>
              {font ? (
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  aria-label={t("communities:settings.brand.remove", { role: label })}
                  disabled={save.isPending}
                  onClick={() => setFont(role as BrandFontRole, DEFAULT_FONT_NAME)}
                >
                  <X />
                </Button>
              ) : null}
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
          {BRAND_COLOR_ROLES.map((role) => (
            <ThemeColorField
              key={role}
              id={`brand-color-${role}`}
              label={t(`ui:brandRole.${role}`)}
              value={colors[role] ?? ""}
              disabled={save.isPending}
              onChange={(hex) => setColor(role, hex)}
            />
          ))}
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
}

/** One role's font: the app's own, one of the menu's or uploaded, its name,
 *  and the community's name set in it. */
const BrandFontRow = ({
  role,
  font,
  sample,
  busy,
  onPick,
  onRename,
  onUpload,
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
        <FontSelect
          id={`brand-font-${role}`}
          value={font ? (font.url ? UPLOADED : font.name) : DEFAULT_FONT_NAME}
          disabled={busy}
          onValueChange={(value) => value !== UPLOADED && onPick(value)}
        >
          {font?.url ? <SelectItem value={UPLOADED}>{font.name}</SelectItem> : null}
        </FontSelect>
        <Button type="button" variant="outline" disabled={busy} onClick={onUpload}>
          {t("communities:settings.brand.upload")}
        </Button>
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
      <p className="text-2xl" style={{ fontFamily: brandFamily(role) }}>
        {sample}
      </p>
    </div>
  );
};
