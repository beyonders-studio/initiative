/**
 * A vendor's link to connect one of a plug-in's connections, as Shopify's
 * opens from a store's admin: the install's settings it fills in, each as
 * `settings.<key>` in its query. The page it opens shows each one before
 * anything is written.
 */
export interface PluginLinkSearch {
  /** Each setting the link fills in, by its key. */
  settings?: Record<string, string>;
}

const PREFIX = "settings.";

/** A value as the link wrote it: one the router read as a number is a store
 *  named in digits. */
const text = (value: unknown): string | null =>
  typeof value === "string" ? value : typeof value === "number" ? String(value) : null;

/** The link's settings, from its `settings.<key>` values, or from the
 *  `settings` this app's own navigation carries; nothing else of its query. */
export const linkSearch = (search: Record<string, unknown>): PluginLinkSearch => {
  const settings: Record<string, string> = {};
  const carried = search.settings;
  const entries = [
    ...(carried && typeof carried === "object" ? Object.entries(carried) : []),
    ...Object.entries(search).flatMap(([key, value]) =>
      key.startsWith(PREFIX) && key.length > PREFIX.length
        ? [[key.slice(PREFIX.length), value] as const]
        : []
    ),
  ];
  for (const [key, value] of entries) {
    const kept = text(value);
    if (kept !== null) settings[key] = kept;
  }
  return Object.keys(settings).length > 0 ? { settings } : {};
};
