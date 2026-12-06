import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http, type JsonBodyType } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { buildIdea, buildIdeaStatus } from "@/__tests__/factories";
import { server } from "@/__tests__/helpers/msw-server";
import { renderPage } from "@/__tests__/helpers/render";
import type { BillingConfig } from "@/api/generated/initiativeAPI.schemas";
import { catalogUrl, portalPricingUrl } from "@/hooks/useBillingCatalog";
import { CLOUD_ORIGIN } from "@/lib/cloud";
import { androidApkUrl, DOCS_URL, desktopInstallerUrl, docsUrl, REPO_URL } from "@/lib/links";
import { TOOLS, toolCamelPlural } from "@/lib/tools";

import intake from "../../../public/locales/en/intake.json";
import landing from "../../../public/locales/en/landing.json";
import { DownloadPage } from "./DownloadPage";
import { EMBED_CTA, EMBED_HEIGHT, FRAME_TIMEOUT_MS } from "./pricing/PricingGridFrame";
import { PricingPage } from "./pricing/PricingPage";
import { WhatsNewPage, WhatsNewPostPage } from "./WhatsNewPage";
import { WelcomePage } from "./welcome/WelcomePage";

const PORTAL = "https://billing.example.com";
const NATIVE_FLOOR = "0.69.0";
const DESKTOP_FLOOR = "0.74.0";

const tier = (overrides: Record<string, unknown>) => ({
  tagline: "A tagline",
  audience: "Somebody",
  highlight: false,
  badge: null,
  price: { base_monthly: 0, display: "Free", sub_display: null },
  limits: { storage_display: "1 GB", automations_display: null },
  support: "Peer support",
  features: [],
  feature_keys: [],
  cta: { kind: "checkout", label: "Choose it", note: null },
  ...overrides,
});

/** A price book in the shape the portal serves. Names and numbers are
 *  invented here, because none of them live in this repository. */
const CATALOG = {
  catalog_version: 1,
  updated: "2026-01-01",
  currency: "USD",
  headline: "Where the club keeps its act together",
  subhead: "One community per group, all from the same login.",
  tiers: [
    tier({
      id: "self_hosted",
      name: "Self-Hosted",
      kind: "free_self_hosted",
      cta: { kind: "external", label: "Read the self-host guide", note: null },
    }),
    tier({
      id: "pewter",
      name: "Pewter",
      kind: "free_hosted",
      limits: { storage_display: "100 MB", members_display: "Just you" },
      cta: { kind: "signup", label: "Make your free community", note: "No card." },
    }),
    tier({
      id: "brass",
      name: "Brass",
      kind: "paid",
      highlight: true,
      badge: "Most groups land here",
      price: { base_monthly: 7, display: "$7", sub_display: "per month" },
      cta: { kind: "checkout", label: "Choose Brass", note: null },
    }),
    tier({
      id: "obsidian",
      name: "Obsidian",
      kind: "enterprise",
      price: { base_monthly: null, display: "Contact sales", sub_display: null },
      cta: { kind: "contact", label: "Talk to us", note: null },
    }),
  ],
  features: {},
  footnotes: {},
};

const stubConfig = (billing: BillingConfig | null, extra: Record<string, unknown> = {}) =>
  http.get("/api/v1/config", () =>
    HttpResponse.json({
      captcha: null,
      billing,
      max_upload_bytes: 1024,
      community_directory_enabled: false,
      community_age_gate_enabled: true,
      login_methods: ["password"],
      min_native_version: NATIVE_FLOOR,
      min_desktop_version: DESKTOP_FLOOR,
      ...extra,
    })
  );

const stubBootstrap = (publicRegistrationEnabled: boolean, demo = false) =>
  http.get("/api/v1/auth/bootstrap", () =>
    HttpResponse.json({
      has_users: true,
      public_registration_enabled: publicRegistrationEnabled,
      demo,
    })
  );

const stubCatalog = (body: JsonBodyType = CATALOG, status = 200) =>
  http.get(catalogUrl(PORTAL), () => HttpResponse.json(body, { status }));

/** Nobody signed in: the pages' whole audience. */
const signedOut = { auth: { token: null, user: null, loading: false } };

const stubPush = (enabled: boolean) =>
  http.get("/api/v1/settings/fcm-config", () =>
    HttpResponse.json({
      enabled,
      project_id: null,
      application_id: null,
      api_key: null,
      sender_id: null,
    })
  );

beforeEach(() => {
  server.use(stubConfig(null), stubBootstrap(true), stubPush(false));
});

describe("WelcomePage", () => {
  const renderHome = () => renderPage(WelcomePage, signedOut);

  it("leads with signing up, keeps signing in a link away, and draws the rest of the front page", async () => {
    renderHome();

    expect(
      await screen.findByRole("heading", { level: 1, name: landing.hero.title })
    ).toBeInTheDocument();
    const signUp = screen.getAllByRole("link", { name: landing.hero.signUp });
    expect(signUp[0]).toHaveAttribute("href", "/start");
    expect(screen.getAllByRole("link", { name: landing.hero.signIn })[0]).toHaveAttribute(
      "href",
      "/login"
    );
    expect(screen.getAllByRole("link", { name: landing.closer.start })[0]).toHaveAttribute(
      "href",
      "/start"
    );

    // One card per tool in the registry, each with its blurb.
    await waitFor(() => {
      expect(document.querySelectorAll("[data-tool]")).toHaveLength(TOOLS.length);
    });
    const blurbs = landing.tools as Record<string, string>;
    for (const tool of TOOLS) {
      const key = toolCamelPlural(tool);
      expect(blurbs[key], `landing.json tools.${key}`).toBeTypeOf("string");
      expect(document.querySelector(`[data-tool="${tool}"]`)).toHaveTextContent(blurbs[key]);
    }

    // People working on the same page at once: Maya typing, Dev selecting,
    // Priya commenting.
    expect(
      await screen.findByRole("heading", {
        level: 2,
        name: `${landing.together.titleStart} ${landing.together.titleHighlight}`,
      })
    ).toBeInTheDocument();
    const drawing = screen.getByRole("img", { name: landing.together.drawingAria });
    expect(within(drawing).getByText(landing.together.people.maya)).toBeInTheDocument();
    expect(within(drawing).getByText(landing.together.people.dev)).toBeInTheDocument();
    expect(within(drawing).getByText(landing.together.comments.text)).toBeInTheDocument();

    // Accounts are free only where this deployment sells plans, and the
    // community directory shows only where the server runs one.
    expect(screen.queryByText(landing.hero.freeTitle)).not.toBeInTheDocument();
    expect(screen.queryByText(landing.directory.title)).not.toBeInTheDocument();

    // It names itself to the browser and search engines, and lets a keyboard
    // skip straight to the content.
    await waitFor(() => {
      expect(document.title).toBe(landing.meta.homeTitle);
    });
    expect(screen.getByRole("link", { name: landing.nav.skip })).toHaveAttribute(
      "href",
      "#landing-main"
    );

    // The scrolling communities can be paused.
    fireEvent.click(screen.getByRole("button", { name: landing.communities.pause }));
    expect(screen.getByRole("button", { name: landing.communities.play })).toHaveAttribute(
      "aria-pressed",
      "true"
    );

    // What's new stays in the app, GitHub under socials, and the docs are linked.
    expect(screen.getByRole("link", { name: landing.footer.changelog })).toHaveAttribute(
      "href",
      "/whats-new"
    );
    expect(screen.getByRole("heading", { name: landing.footer.socials })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "GitHub" })).toHaveAttribute("href", REPO_URL);
    expect(screen.getAllByRole("link", { name: landing.nav.docs })[0]).toHaveAttribute(
      "href",
      docsUrl()
    );
    expect(screen.getByRole("link", { name: landing.footer.faq })).toHaveAttribute(
      "href",
      docsUrl("faq/")
    );
  });

  it("offers only signing in when registration is closed", async () => {
    server.use(stubBootstrap(false));
    renderHome();

    await screen.findByRole("heading", { level: 1, name: landing.hero.title });
    // The bootstrap answer arrives asynchronously; the sign-up buttons leave with it.
    await waitFor(() => {
      expect(screen.queryAllByRole("link", { name: landing.hero.signUp })).toHaveLength(0);
      expect(screen.queryByRole("link", { name: landing.closer.start })).not.toBeInTheDocument();
    });
    expect(screen.getAllByRole("link", { name: landing.hero.signIn }).length).toBeGreaterThan(0);
  });

  it("sends somebody already signed in into the app", async () => {
    const { router } = renderPage(WelcomePage, { auth: { token: "test-token", loading: false } });

    // The app home is My Tasks; the front door is /welcome.
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/");
    });
  });

  it("says accounts are free, and offers Pricing in the header, where a billing portal has a price book", async () => {
    server.use(stubConfig({ url: PORTAL }), stubCatalog());
    renderHome();

    expect(await screen.findByText(landing.hero.freeTitle)).toBeInTheDocument();
    const pricing = await screen.findAllByRole("link", { name: landing.nav.pricing });
    expect(pricing[0]).toHaveAttribute("href", "/pricing");
  });

  it("says it's in beta, sells nothing, and takes requests for paid features while sales are paused", async () => {
    const user = userEvent.setup();
    let sent: unknown = null;
    server.use(
      stubConfig({ url: PORTAL, sales_paused: true, takes_plan_requests: true }),
      stubCatalog(),
      http.post("/api/v1/plan-requests", async ({ request }) => {
        sent = await request.json();
        return new HttpResponse(null, { status: 204 });
      })
    );
    renderHome();

    expect(await screen.findByText(landing.hero.betaTitle)).toBeInTheDocument();
    expect(screen.queryByText(landing.hero.freeTitle)).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: landing.nav.pricing })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: landing.planRequest.open }));
    await user.type(screen.getByLabelText(landing.planRequest.email), "pat@example.com");
    await user.type(screen.getByLabelText(landing.planRequest.message), "Gold for our club");
    await user.click(screen.getByRole("button", { name: landing.planRequest.send }));

    expect(await screen.findByText(landing.planRequest.sentTitle)).toBeInTheDocument();
    expect(sent).toEqual({ email: "pat@example.com", message: "Gold for our club" });
  });

  it("offers no Pricing link when the portal cannot be reached", async () => {
    server.use(stubConfig({ url: PORTAL }), stubCatalog({ detail: "down" }, 503));
    renderHome();

    await screen.findByRole("heading", { level: 1, name: landing.hero.title });
    await waitFor(() => {
      expect(screen.queryByRole("link", { name: landing.nav.pricing })).not.toBeInTheDocument();
    });
  });

  it("offers Suggestions and shows the med spa on Initiative Cloud, and neither on a server of somebody's own", async () => {
    const cloud = renderPage(WelcomePage, {
      ...signedOut,
      server: { getServerOrigin: () => CLOUD_ORIGIN },
    });
    expect(await screen.findByText(landing.communities.medSpa.pill)).toBeInTheDocument();
    const suggestions = await screen.findAllByRole("link", { name: landing.nav.suggestions });
    expect(suggestions[0]).toHaveAttribute("href", "/suggestions");
    // The phone's menu offers it too.
    fireEvent.click(screen.getByRole("button", { name: landing.nav.menu }));
    expect(
      within(screen.getAllByRole("navigation", { name: landing.nav.mainAria })[1]).getByRole(
        "link",
        { name: landing.nav.suggestions }
      )
    ).toHaveAttribute("href", "/suggestions");
    cloud.unmount();

    renderHome();
    await screen.findByRole("heading", { level: 1, name: landing.hero.title });
    expect(screen.queryByRole("link", { name: landing.nav.suggestions })).not.toBeInTheDocument();
    expect(screen.queryByText(landing.communities.medSpa.name)).not.toBeInTheDocument();
  });

  it("shows the med spa on the demo", async () => {
    server.use(stubBootstrap(true, true));
    renderHome();
    expect(await screen.findByText(landing.communities.medSpa.name)).toBeInTheDocument();
  });

  it("brings a category's community to the front of the deck", async () => {
    server.use(stubConfig(null, { community_directory_enabled: true }));
    renderHome();

    const music = await screen.findByRole("button", { name: landing.directory.producers.category });
    expect(music).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(music);
    expect(music).toHaveAttribute("aria-pressed", "true");
    // Only the card in front is read out.
    const deck = screen.getByRole("list", { name: landing.directory.deckAria });
    expect(within(deck).getByText(landing.directory.producers.name)).toBeVisible();
    expect(screen.getByRole("link", { name: landing.directory.signUp })).toHaveAttribute(
      "href",
      "/start"
    );
  });
});

describe("DownloadPage", () => {
  const renderDownload = () => renderPage(DownloadPage, signedOut);

  it("leads with the visitor's own device, then every computer and phone", async () => {
    renderDownload();

    // The Android app from the release this server's floor names.
    const apk = await screen.findByTestId("android-apk");
    expect(apk).toHaveAttribute("href", androidApkUrl(NATIVE_FLOOR));
    expect(apk).toHaveAttribute("download");

    // jsdom is a Linux computer: the hero offers its installer.
    await screen.findAllByTestId("desktop-installer");
    const hero = screen.getByRole("region", { name: /Download Initiative/ });
    expect(within(hero).getByRole("link", { name: landing.download.linuxButton })).toHaveAttribute(
      "href",
      desktopInstallerUrl(DESKTOP_FLOOR, "linux")
    );
    const computer = screen.getByRole("region", { name: landing.download.computer.title });
    for (const os of ["windows", "mac", "linux"] as const) {
      expect(within(computer).getByRole("link", { name: landing.download.os[os] })).toHaveAttribute(
        "href",
        desktopInstallerUrl(DESKTOP_FLOOR, os)
      );
    }
    expect(screen.getByRole("region", { name: landing.download.phone.title })).toBeInTheDocument();
  });

  it("promises push notifications only where the server sends them", async () => {
    renderDownload();
    expect(await screen.findByText(landing.download.phone.body)).toBeInTheDocument();

    server.use(stubPush(true));
    renderDownload();
    expect(await screen.findByText(landing.download.phone.bodyPush)).toBeInTheDocument();
  });
});

describe("PricingPage", () => {
  const renderPricing = () => renderPage(PricingPage, { ...signedOut, initialRoute: "/pricing" });

  it("sends the visitor to the front page where no plans are sold", async () => {
    const { router } = renderPricing();

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/welcome");
    });
  });

  const frameOf = async () =>
    (await screen.findByTitle(landing.pricing.tierListAria)) as HTMLIFrameElement;

  const fromFrame = (frame: HTMLIFrameElement, data: unknown, origin = PORTAL) =>
    act(() => {
      window.dispatchEvent(
        new MessageEvent("message", { data, origin, source: frame.contentWindow })
      );
    });

  it("frames the portal's grid in the reader's language and theme", async () => {
    const asked: string[] = [];
    server.use(
      stubConfig({ url: PORTAL }),
      http.get(catalogUrl(PORTAL), ({ request }) => {
        asked.push(request.url);
        return HttpResponse.json(CATALOG);
      })
    );
    renderPricing();

    expect(await screen.findByRole("heading", { name: CATALOG.headline })).toBeInTheDocument();
    const frame = await frameOf();
    const src = new URL(frame.src);
    expect(`${src.origin}${src.pathname}`).toBe(`${PORTAL}/embed/pricing`);
    expect(src.searchParams.get("lang")).toBe("en");
    expect(["light", "dark"]).toContain(src.searchParams.get("theme"));
    expect(new URL(asked[0]).searchParams.get("lang")).toBe("en");
  });

  it("sends each plan's button where it belongs", async () => {
    server.use(stubConfig({ url: PORTAL }), stubCatalog());
    const tab = { opener: {} as unknown };
    const open = vi.spyOn(window, "open").mockReturnValue(tab as unknown as Window);
    const before = window.location.href;
    const { router } = renderPricing();

    const frame = await frameOf();
    // Buying goes to the portal; running it yourself goes to the install
    // guide; signing up is this app's own door.
    fromFrame(frame, { type: EMBED_CTA, tier: "brass", kind: "checkout" });
    expect(open).toHaveBeenLastCalledWith(portalPricingUrl(PORTAL), "_blank");
    // A new tab, cut loose from this page, and this page stays put.
    expect(tab.opener).toBeNull();
    expect(window.location.href).toBe(before);
    fromFrame(frame, { type: EMBED_CTA, tier: "self_hosted", kind: "external" });
    expect(open).toHaveBeenLastCalledWith(docsUrl("running-a-server/installation/"), "_blank");
    fromFrame(frame, { type: EMBED_CTA, tier: "pewter", kind: "signup" });
    await waitFor(() => expect(router.state.location.pathname).toBe("/start"));
    open.mockRestore();
  });

  it("offers a link to the plans when the grid never arrives", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      server.use(stubConfig({ url: PORTAL }), stubCatalog());
      renderPricing();

      await frameOf();
      act(() => {
        vi.advanceTimersByTime(FRAME_TIMEOUT_MS);
      });
      const fallback = await screen.findByRole("status");
      expect(within(fallback).getByText(landing.pricing.unavailableTitle)).toBeInTheDocument();
      expect(within(fallback).getByRole("link", { name: /See every plan/ })).toHaveAttribute(
        "href",
        portalPricingUrl(PORTAL)
      );
      expect(screen.queryByTitle(landing.pricing.tierListAria)).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it("fits the frame to the grid, and keeps the grid once it has arrived", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      server.use(stubConfig({ url: PORTAL }), stubCatalog());
      renderPricing();

      const frame = await frameOf();
      fromFrame(frame, { type: EMBED_HEIGHT, height: 1834.4 });
      await waitFor(() => expect(frame.style.height).toBe("1835px"));
      act(() => {
        vi.advanceTimersByTime(FRAME_TIMEOUT_MS * 2);
      });
      expect(screen.getByTitle(landing.pricing.tierListAria)).toBe(frame);
    } finally {
      vi.useRealTimers();
    }
  });

  it("sends a free plan's sign-up to the login page when registration is closed", async () => {
    server.use(stubConfig({ url: PORTAL }), stubCatalog(), stubBootstrap(false));
    const { router } = renderPricing();

    const frame = await frameOf();
    await waitFor(async () => {
      fromFrame(frame, { type: EMBED_CTA, tier: "pewter", kind: "signup" });
      expect(router.state.location.pathname).toBe("/login");
    });
  });

  it("ignores messages from anywhere but the portal's frame", async () => {
    server.use(stubConfig({ url: PORTAL }), stubCatalog());
    const open = vi.spyOn(window, "open").mockReturnValue({} as Window);
    const { router } = renderPricing();

    const frame = await frameOf();
    fromFrame(frame, { type: EMBED_CTA, kind: "checkout" }, "https://elsewhere.example.com");
    fromFrame(frame, { type: EMBED_HEIGHT, height: 50 }, "https://elsewhere.example.com");
    act(() => {
      window.dispatchEvent(
        new MessageEvent("message", {
          data: { type: EMBED_CTA, kind: "signup" },
          origin: PORTAL,
          source: window,
        })
      );
    });
    expect(open).not.toHaveBeenCalled();
    expect(frame.style.height).not.toBe("50px");
    expect(router.state.location.pathname).toBe("/pricing");
    open.mockRestore();
  });

  // The cards reach straight through to a tier's price, cta, limits and name,
  // so a tier arriving without one would throw mid-render and take the page
  // down with it.
  const broken = (field: Record<string, unknown>) =>
    stubCatalog({ ...CATALOG, tiers: [CATALOG.tiers[1], { ...CATALOG.tiers[2], ...field }] });
  it.each([
    ["is unreadable", stubCatalog({ detail: "down" }, 503)],
    ["has a tier missing its price", broken({ price: undefined })],
    ["has a tier missing its cta", broken({ cta: undefined })],
    ["has a tier missing its limits", broken({ limits: undefined })],
    ["has a tier missing its name", broken({ name: 7 })],
  ])("says so when the price book %s", async (_case, catalog) => {
    server.use(stubConfig({ url: PORTAL }), catalog);
    renderPricing();

    expect(await screen.findByText(landing.pricing.unavailableTitle)).toBeInTheDocument();
  });
});

const RELEASES = [
  {
    version: "0.73.2",
    date: "2026-09-29",
    changes:
      "### Added\n\n- **Pause an upload.** Hold it for later.\n\n  ![The upload bar, paused](docs/images/releases/upload-pause.webp)\n\n### Fixed\n\n- **Uploads resume after a dropped connection.** See [Installation](docs/en/running-a-server/installation.md#checking-an-image-is-ours).\n- **Calendars load faster.**",
  },
  {
    version: "0.73.1",
    date: "2026-09-28",
    changes: "### Fixed\n\n- **Search finds archived wikis.**",
  },
];

const stubChangelog = () =>
  http.get("/api/v1/changelog", ({ request }) => {
    const version = new URL(request.url).searchParams.get("version");
    return HttpResponse.json({
      items: version ? RELEASES.filter((entry) => entry.version === version) : RELEASES,
    });
  });

describe("WhatsNewPage", () => {
  it("features the latest release, its picture as the cover, over the earlier posts", async () => {
    server.use(stubChangelog());
    renderPage(WhatsNewPage, signedOut);

    const latest = await screen.findByRole("heading", {
      level: 2,
      name: landing.whatsNew.postTitle.replace("{{version}}", "0.73.2"),
    });
    expect(within(latest).getByRole("link")).toHaveAttribute("href", "/whats-new/0.73.2");
    expect(screen.getByText(landing.whatsNew.latest)).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "The upload bar, paused" })).toBeInTheDocument();
    expect(screen.getByText("1 new")).toBeInTheDocument();
    expect(screen.getByText("2 fixed")).toBeInTheDocument();
    expect(screen.getByText("Hold it for later.")).toBeInTheDocument();
    expect(screen.getByText("Uploads resume after a dropped connection")).toBeInTheDocument();

    const earlier = screen.getByRole("region", { name: landing.whatsNew.earlier });
    expect(
      within(earlier).getByRole("heading", {
        level: 3,
        name: landing.whatsNew.postTitle.replace("{{version}}", "0.73.1"),
      })
    ).toBeInTheDocument();
    expect(within(earlier).getByText("Search finds archived wikis")).toBeInTheDocument();
  });

  it("shows older posts a page at a time, until the last", async () => {
    const releases = Array.from({ length: 13 }, (_, index) => ({
      version: `0.50.${12 - index}`,
      date: "2026-09-01",
      changes: "### Fixed\n\n- **Something small.**",
    }));
    const asked: Array<{ page: string | null; page_size: string | null }> = [];
    server.use(
      http.get("/api/v1/changelog", ({ request }) => {
        const params = new URL(request.url).searchParams;
        asked.push({ page: params.get("page"), page_size: params.get("page_size") });
        const page = Number(params.get("page"));
        const size = Number(params.get("page_size"));
        return HttpResponse.json({
          items: releases.slice((page - 1) * size, page * size),
          page,
          has_next: page * size < releases.length,
        });
      })
    );
    renderPage(WhatsNewPage, signedOut);

    fireEvent.click(await screen.findByRole("button", { name: landing.whatsNew.older }));

    const earlier = screen.getByRole("region", { name: landing.whatsNew.earlier });
    expect(
      await within(earlier).findByRole("heading", {
        level: 3,
        name: landing.whatsNew.postTitle.replace("{{version}}", "0.50.0"),
      })
    ).toBeInTheDocument();
    expect(within(earlier).getAllByRole("article")).toHaveLength(12);
    expect(screen.queryByRole("button", { name: landing.whatsNew.older })).toBeNull();
    expect(asked).toEqual([
      { page: "1", page_size: "10" },
      { page: "2", page_size: "10" },
    ]);
  });

  it("says so when the changelog can't be read", async () => {
    server.use(http.get("/api/v1/changelog", () => HttpResponse.json({}, { status: 500 })));
    renderPage(WhatsNewPage, signedOut);

    expect(await screen.findByRole("alert")).toBeInTheDocument();
  });

  it("shows a whole release, with its docs links pointing at the docs site", async () => {
    server.use(stubChangelog());
    renderPage(WhatsNewPostPage, {
      ...signedOut,
      initialRoute: "/whats-new/$version",
      routeParams: { version: "0.73.2" },
    });

    expect(await screen.findByRole("link", { name: "Installation" })).toHaveAttribute(
      "href",
      `${DOCS_URL}running-a-server/installation/#checking-an-image-is-ours`
    );
    expect(
      screen.getByRole("heading", { level: 2, name: landing.whatsNew.sections.fixed })
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { level: 3, name: "Uploads resume after a dropped connection" })
    ).toBeInTheDocument();
  });

  const renderPost = (origin?: string) =>
    renderPage(WhatsNewPostPage, {
      ...signedOut,
      initialRoute: "/whats-new/$version",
      routeParams: { version: "0.73.2" },
      ...(origin ? { server: { getServerOrigin: () => origin } } : {}),
    });

  it("lists the suggestions that shipped in a release, on Initiative Cloud", async () => {
    const shipped = buildIdeaStatus({ name: "Shipped", category: "done" });
    const asked: (string | null)[] = [];
    server.use(
      stubChangelog(),
      http.get("/api/v1/ideas/shipped", ({ request }) => {
        asked.push(new URL(request.url).searchParams.get("release"));
        return HttpResponse.json([
          buildIdea({ title: "Resumable uploads", status: shipped, votes: 12, release: "0.73.2" }),
        ]);
      })
    );
    renderPost(CLOUD_ORIGIN);

    expect(
      await screen.findByRole("heading", {
        level: 2,
        name: landing.whatsNew.shippedHeadline_one,
      })
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Resumable uploads" })).toHaveAttribute(
      "href",
      "/suggestions/2"
    );
    expect(screen.getByText("12 votes")).toBeInTheDocument();
    expect(asked).toEqual(["0.73.2"]);
  });

  it("adds nothing to a post where none shipped, or off Initiative Cloud", async () => {
    let asked = 0;
    server.use(
      stubChangelog(),
      http.get("/api/v1/ideas/shipped", () => {
        asked += 1;
        return HttpResponse.json([]);
      })
    );
    const cloud = renderPost(CLOUD_ORIGIN);
    await screen.findByRole("heading", { level: 2, name: "Fixed" });
    await waitFor(() => expect(asked).toBe(1));
    expect(screen.queryByText(intake.ideas.shippedTitle)).not.toBeInTheDocument();
    cloud.unmount();

    renderPost();
    await screen.findByRole("heading", { level: 2, name: "Fixed" });
    expect(screen.queryByText(intake.ideas.shippedTitle)).not.toBeInTheDocument();
    expect(asked).toBe(1);
  });
});
