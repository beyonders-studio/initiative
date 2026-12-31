/**
 * Puts the community's brand on the page while somebody is in it: its colors
 * for the kit's pickers (`setBrand`), and each brand font as the page's
 * `--brand-<role>` variable, which text set in that font is drawn from.
 *
 * An uploaded font is fetched as bytes, as a picture is, and registered with
 * the browser under a name unique to the file, so two communities' fonts never
 * meet. Bytes rather than a URL because the device apps' upload address only
 * lasts minutes, and a face is first drawn whenever text needs it. Leaving the
 * community takes all of it away again.
 */

import { Capacitor } from "@capacitor/core";
import { useEffect } from "react";

import { useReadCommunityBrand } from "@/api/generated/communities/communities";
import { refreshUploadToken } from "@/lib/uploadToken";
import { resolveUploadUrl } from "@/lib/uploadUrl";
import { fontOf } from "@/ui/fonts";
import { BRAND_COLOR_ROLES, BRAND_FONT_ROLES, setBrand } from "@/ui/host";

/** What a brand font falls back to: the app's own font. */
const APP_FONT = '"Outfit Variable", system-ui, sans-serif';

export function CommunityBrand({ communityId }: { communityId: number }) {
  const { data: brand } = useReadCommunityBrand(communityId);

  useEffect(() => {
    if (!brand) return;
    const colors = brand.colors ?? {};
    const fonts = brand.fonts ?? {};
    setBrand({
      colors: BRAND_COLOR_ROLES.flatMap((role) => {
        const value = colors[role];
        return value ? [{ role, value }] : [];
      }),
      fonts: BRAND_FONT_ROLES.flatMap((role) => {
        const font = fonts[role];
        return font ? [{ role, name: font.name }] : [];
      }),
    });

    const root = document.documentElement.style;
    const faces: FontFace[] = [];
    let left = false;
    const place = async (role: (typeof BRAND_FONT_ROLES)[number]) => {
      const font = fonts[role];
      if (!font) return;
      let family: string;
      if (font.url) {
        const name = `brand-${font.url.split("/").pop()}`;
        const url = font.url;
        let response = await fetch(resolveUploadUrl(url) ?? url);
        // A device's upload token may have lapsed: fetch a fresh one and ask
        // once more.
        if (!response.ok && Capacitor.isNativePlatform() && (await refreshUploadToken())) {
          response = await fetch(resolveUploadUrl(url) ?? url);
        }
        if (!response.ok) return;
        const data = await response.arrayBuffer();
        // Under its own name too, which text picked from the font list is set in,
        // unless the menus offer another font by that name.
        const names = fontOf(font.name) ? [name] : [name, font.name];
        const loaded = names.map((each) => new FontFace(each, data));
        await Promise.all(loaded.map((face) => face.load()));
        if (left) return;
        for (const face of loaded) document.fonts.add(face);
        faces.push(...loaded);
        family = `"${name}", ${APP_FONT}`;
      } else {
        // The menu's fonts, with the look-alikes it bundles for devices
        // without them, loaded only for a community that uses one.
        await import("@/ui/font-faces");
        family = `${fontOf(font.name)?.family ?? `"${font.name}"`}, ${APP_FONT}`;
      }
      if (!left) root.setProperty(`--brand-${role}`, family);
    };
    for (const role of BRAND_FONT_ROLES) {
      // A font that cannot be had leaves its text in the app's font.
      place(role).catch(() => undefined);
    }

    return () => {
      left = true;
      setBrand(null);
      for (const role of BRAND_FONT_ROLES) root.removeProperty(`--brand-${role}`);
      for (const face of faces) document.fonts.delete(face);
    };
  }, [brand]);

  return null;
}
