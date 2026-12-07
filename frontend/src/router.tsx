import type { QueryClient } from "@tanstack/react-query";
import { createRouter } from "@tanstack/react-router";

import type { CommunityRead, UserRead, ViewSource } from "@/api/generated/initiativeAPI.schemas";
import { NotFoundPage, RouteErrorPage } from "@/components/errors/ErrorPages";
import type { NativeSession } from "@/lib/nativeSession";

import { routeTree } from "./routeTree.gen";

// Define the router context types
export interface AuthContextValue {
  user: UserRead | null;
  token: string | null;
  loading: boolean;
  login: (payload: { email: string; password: string; deviceName?: string }) => Promise<void>;
  register: (payload: {
    email: string;
    password: string;
    username: string;
    inviteCode?: string;
  }) => Promise<unknown>;
  completeOidcLogin: (credential?: NativeSession) => Promise<void>;
  logout: () => Promise<void>;
  refreshUser: () => Promise<void>;
}

export interface CommunityContextValue {
  communities: CommunityRead[];
  activeCommunityId: number | null;
  activeCommunity: CommunityRead | null;
  loading: boolean;
  error: string | null;
  refreshCommunities: () => Promise<CommunityRead[]>;
  switchCommunity: (communityId: number) => Promise<void>;
  /** Push the server-held community context + local state for a community URL.
   * Awaited in the /c/$communityId beforeLoad so child routes can't fetch
   * before the context lands. Idempotent. */
  syncCommunityFromUrl: (communityId: number) => Promise<void>;
  createCommunity: (input: { name: string; description?: string }) => Promise<unknown>;
  updateCommunityInState: (community: CommunityRead) => void;
  reorderCommunities: (communityIds: number[]) => void;
  canCreateCommunities: boolean;
}

export interface ServerContextValue {
  serverUrl: string | null;
  isNativePlatform: boolean;
  isServerConfigured: boolean;
  loading: boolean;
  setServerUrl: (url: string) => Promise<void>;
  clearServerUrl: () => Promise<void>;
  testServerConnection: (url: string) => Promise<{ valid: boolean; error?: string }>;
  getServerHostname: () => string | null;
}

export interface RouterContext {
  queryClient: QueryClient;
  auth: AuthContextValue | undefined;
  communities: CommunityContextValue | undefined;
  server: ServerContextValue | undefined;
}

// Create the router instance
export const router = createRouter({
  routeTree,
  context: {
    queryClient: undefined!,
    auth: undefined,
    communities: undefined,
    server: undefined,
  },
  defaultPreload: "intent",
  defaultPreloadStaleTime: 30_000,
  defaultStaleTime: 0,
  scrollRestoration: true,
  defaultViewTransition: true,
  defaultErrorComponent: RouteErrorPage,
  defaultNotFoundComponent: NotFoundPage,
});

// Register the router for type safety
declare module "@tanstack/react-router" {
  interface Register {
    router: typeof router;
  }

  interface StaticDataRouteOption {
    /**
     * Whether this route lays itself out against the window rather than inside
     * the app's reading container.
     *
     * Almost every screen here is a document in a centred column, and the shell
     * supplies that column. A few are a surface instead — a wiki or a plug-in's
     * page — where the chrome belongs against the edges and the page finds its
     * own measure inside. Declared on the route because the shell has to know
     * before the page renders.
     */
    fullBleed?: boolean;
    /**
     * Whether the floating create and message buttons stay off this route.
     *
     * A plug-in's page is an iframe filling the window, and the buttons sit
     * over its bottom corner, where its own controls are. The mobile nav pill
     * stays: it is the only way out of the page on a phone.
     */
    hideFloatingActions?: boolean;
  }

  interface HistoryState {
    /**
     * Where the person came from to open what this entry shows, when it was
     * somewhere that ordered it for them: a search. Kept in history rather
     * than the address, so a shared link never carries it.
     */
    viewSource?: ViewSource;
    /** Open what this entry shows with its version history beside it: an
     *  activity entry's See changes. */
    openHistory?: boolean;
  }
}
