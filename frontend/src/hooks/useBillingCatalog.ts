/**
 * The public pricing catalog, read straight from the billing portal.
 *
 * Billing is the source of truth for plans: this repository holds no tier
 * names, no prices and no limits, only the shape of what the portal serves.
 * The portal's catalog endpoint is public and revalidates on a content hash,
 * so a landing page anywhere renders the same price book the portal does.
 *
 * Nothing is asked until the deployment names a portal (`useAppConfig().billing`),
 * and a portal that cannot be reached simply leaves the pricing section out —
 * a visitor is not owed an error about somebody else's service.
 */

import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

// ---------------------------------------------------------------------------
// Shape (mirrors the portal's catalog schema; fields the landing page reads)
// ---------------------------------------------------------------------------

export interface CatalogTierPrice {
  base_monthly: number | null;
  display: string;
  /** The price before the early rate, shown struck through beside `display`.
   *  Absent or null on a plan that is not on it. */
  regular_display?: string | null;
  sub_display: string | null;
}

/** The launch discount behind every `regular_display` in the price book. */
export interface CatalogEarlyRate {
  percent_off: number;
  label: string;
  note: string;
}

export interface CatalogTierLimits {
  storage_display?: string | null;
  automations_display?: string | null;
  members_display?: string | null;
}

export interface CatalogTierCta {
  kind: "signup" | "checkout" | "contact" | "external";
  label: string;
  note: string | null;
}

export interface CatalogTier {
  id: string;
  name: string;
  kind: "free_self_hosted" | "free_hosted" | "paid" | "enterprise";
  tagline: string;
  audience: string;
  highlight: boolean;
  badge: string | null;
  price: CatalogTierPrice;
  limits: CatalogTierLimits;
  support: string;
  features: string[];
  cta: CatalogTierCta;
}

export interface BillingCatalog {
  catalog_version: number;
  currency: string;
  headline: string;
  subhead: string;
  tiers: CatalogTier[];
  early_rate?: CatalogEarlyRate | null;
  footnotes: Record<string, string>;
}

// ---------------------------------------------------------------------------
// Portal addresses
// ---------------------------------------------------------------------------

const trimSlash = (url: string) => url.replace(/\/+$/, "");

/** The portal's catalog endpoint, next to the portal itself, in `lang` when
 *  given (the portal answers in English for a language it has no words for). */
export const catalogUrl = (portalUrl: string, lang?: string | null) =>
  `${trimSlash(portalUrl)}/api/v1/catalog${lang ? `?lang=${encodeURIComponent(lang)}` : ""}`;

/** The portal's own pricing page, where every plan is laid out in full. */
export const portalPricingUrl = (portalUrl: string) => `${trimSlash(portalUrl)}/upgrade`;

/** The portal's pricing grid on its own, for the front door to frame. The
 *  portal draws it, prices it in the reader's currency and words it in their
 *  language; this app never asks billing about prices. */
export const pricingEmbedUrl = (
  portalUrl: string,
  { lang, theme }: { lang: string; theme: "light" | "dark" }
) => `${trimSlash(portalUrl)}/embed/pricing?${new URLSearchParams({ lang, theme }).toString()}`;

// ---------------------------------------------------------------------------
// Fetch + hook
// ---------------------------------------------------------------------------

const isObject = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null;

const isString = (value: unknown): value is string => typeof value === "string";

/**
 * Every field the pricing section reads without a guard of its own.
 *
 * The nested ones are the point: the renderer reaches straight through to
 * `price.display` and `cta.label`, so a tier that arrives without them would
 * throw mid-render and take the whole landing page down with it. A catalog
 * that does not answer for all of them is treated as no catalog at all, which
 * is the same quiet outcome as a portal that cannot be reached.
 */
const isTier = (value: unknown): value is CatalogTier => {
  if (!isObject(value)) return false;
  const { price, limits, cta } = value;
  return (
    isString(value.id) &&
    isString(value.name) &&
    isString(value.tagline) &&
    isString(value.audience) &&
    isString(value.support) &&
    typeof value.highlight === "boolean" &&
    isObject(price) &&
    isString(price.display) &&
    isObject(limits) &&
    isObject(cta) &&
    isString(cta.kind) &&
    isString(cta.label)
  );
};

const isCatalog = (value: unknown): value is BillingCatalog =>
  isObject(value) &&
  isString(value.headline) &&
  Array.isArray(value.tiers) &&
  value.tiers.length > 0 &&
  value.tiers.every(isTier);

export async function fetchBillingCatalog(
  portalUrl: string,
  lang?: string | null
): Promise<BillingCatalog> {
  const response = await fetch(catalogUrl(portalUrl, lang), {
    headers: { Accept: "application/json" },
  });
  if (!response.ok) {
    throw new Error(`catalog responded ${response.status}`);
  }
  const body: unknown = await response.json();
  if (!isCatalog(body)) {
    throw new Error("response is not a pricing catalog");
  }
  return body;
}

/** How long a price book is trusted before the page asks again. Edits to it
 *  are rare and a reload is the ordinary way to see one. */
const CATALOG_STALE_MS = 10 * 60 * 1000;

/** Where the price book is kept: by portal and language. */
export const billingCatalogKey = (portalUrl: string | null | undefined, lang: string | null) =>
  ["billing-catalog", portalUrl ?? null, lang] as const;

/** The price book in the reader's language. */
export const useBillingCatalog = (portalUrl: string | null | undefined) => {
  const { i18n } = useTranslation();
  const lang = i18n.resolvedLanguage ?? i18n.language ?? null;
  return useQuery<BillingCatalog>({
    queryKey: billingCatalogKey(portalUrl, lang),
    queryFn: () => fetchBillingCatalog(portalUrl as string, lang),
    enabled: Boolean(portalUrl),
    staleTime: CATALOG_STALE_MS,
    retry: false,
  });
};
