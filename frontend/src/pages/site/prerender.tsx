/**
 * The front door's pages as HTML, for whatever reads them without running
 * JavaScript: AI crawlers, research tools, link previews. Each page is rendered
 * signed out and in English, as a server with no plans to sell shows it
 * (`plain`) and as one with a billing portal does (`plans`), where Pricing is
 * linked and has a page of its own.
 *
 * `scripts/build-prerender.mjs` bundles this file and runs it in Node. The
 * backend serves each page's markup in the document for its path (`serve_spa`
 * in backend/app/main.py), and index.html hides it from a browser, where the
 * app replaces it as it mounts.
 */

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  Outlet,
  type RouteComponent,
  RouterProvider,
} from "@tanstack/react-router";
import { createInstance, type ResourceLanguage } from "i18next";
import type { ContextType } from "react";
import { prerenderToNodeStream } from "react-dom/static";
import { I18nextProvider } from "react-i18next";

import { getGetAppConfigQueryKey } from "@/api/generated/config/config";
import { AuthContext } from "@/hooks/useAuth";
import { type BillingCatalog, billingCatalogKey } from "@/hooks/useBillingCatalog";
import { ServerContext } from "@/hooks/useServer";
import { ThemeProvider } from "@/hooks/useTheme";
import { DownloadPage } from "@/pages/site/DownloadPage";
import { PricingPage } from "@/pages/site/pricing/PricingPage";
import { PageMetaReport } from "@/pages/site/usePageMeta";
import { WelcomePage } from "@/pages/site/welcome/WelcomePage";

/** Stands in for the billing portal's address, which only the server knows:
 *  it writes its own over this one (backend/app/main.py). */
const PORTAL_PLACEHOLDER = "https://billing.invalid";

const PAGES: { path: string; component: RouteComponent; plansOnly?: boolean }[] = [
  { path: "/welcome", component: WelcomePage },
  { path: "/download", component: DownloadPage },
  { path: "/pricing", component: PricingPage, plansOnly: true },
];

// A render ahead runs no handler, so none of these is ever called.
const never = () => Promise.reject(new Error("Not while rendering a page ahead."));

const SIGNED_OUT: NonNullable<ContextType<typeof AuthContext>> = {
  user: null,
  token: null,
  loading: false,
  sessionUnverified: false,
  login: never,
  completeSecondFactor: never,
  applySignIn: never,
  stepUpWithFactor: never,
  stepUpWithPasskey: never,
  stepUpWithEmailCode: never,
  stepUpWithPassword: never,
  register: never,
  completeOidcLogin: never,
  logout: never,
  refreshUser: never,
  acceptUser: () => {},
};

// A server that is not Initiative Cloud, so no page names Cloud's own places.
const SERVER: NonNullable<ContextType<typeof ServerContext>> = {
  serverUrl: null,
  isNativePlatform: false,
  isServerConfigured: true,
  loading: false,
  setServerUrl: never,
  clearServerUrl: never,
  testServerConnection: never,
  getServerHostname: () => null,
  getServerOrigin: () => null,
};

export interface RenderedPage {
  title: string;
  description: string;
  markup: string;
}

export type Variant = "plain" | "plans";

const renderPage = async (
  path: string,
  Page: RouteComponent,
  queryClient: QueryClient,
  i18n: ReturnType<typeof createInstance>
): Promise<RenderedPage> => {
  const rootRoute = createRootRoute({ component: Outlet });
  const pageRoute = createRoute({ getParentRoute: () => rootRoute, path, component: Page });
  const router = createRouter({
    routeTree: rootRoute.addChildren([pageRoute]),
    history: createMemoryHistory({ initialEntries: [path] }),
    isServer: true,
  });
  await router.load();

  const meta = { title: "", description: "" };
  const report = (title: string, description: string) => {
    meta.title = title;
    meta.description = description;
  };
  const { prelude } = await prerenderToNodeStream(
    <PageMetaReport.Provider value={report}>
      <I18nextProvider i18n={i18n}>
        <QueryClientProvider client={queryClient}>
          <ServerContext.Provider value={SERVER}>
            <AuthContext.Provider value={SIGNED_OUT}>
              <ThemeProvider>
                <RouterProvider router={router} />
              </ThemeProvider>
            </AuthContext.Provider>
          </ServerContext.Provider>
        </QueryClientProvider>
      </I18nextProvider>
    </PageMetaReport.Provider>
  );
  const chunks: Buffer[] = [];
  for await (const chunk of prelude) chunks.push(Buffer.from(chunk));
  return { ...meta, markup: Buffer.concat(chunks).toString("utf8") };
};

/** Every page in both variants, by path. `resources` is the English locale
 *  files, by namespace. */
export const render = async (
  resources: ResourceLanguage
): Promise<Record<Variant, Record<string, RenderedPage>>> => {
  const i18n = createInstance();
  await i18n.init({
    lng: "en",
    resources: { en: resources },
    ns: Object.keys(resources),
    defaultNS: "common",
    fallbackNS: "common",
    returnEmptyString: true,
    interpolation: { escapeValue: false },
    react: { useSuspense: false },
  });

  const pages: Record<Variant, Record<string, RenderedPage>> = { plain: {}, plans: {} };
  for (const variant of ["plain", "plans"] as const) {
    for (const { path, component, plansOnly } of PAGES) {
      if (plansOnly && variant === "plain") continue;
      const queryClient = new QueryClient();
      if (variant === "plans") {
        // What a server with a portal answers, as far as these pages read it.
        queryClient.setQueryData(getGetAppConfigQueryKey(), {
          billing: { url: PORTAL_PLACEHOLDER },
        });
        // A price book is there to show; its words are the portal's own,
        // which the pages read only once the app runs.
        queryClient.setQueryData(billingCatalogKey(PORTAL_PLACEHOLDER, "en"), {} as BillingCatalog);
      }
      pages[variant][path] = await renderPage(path, component, queryClient, i18n);
    }
  }
  return pages;
};
