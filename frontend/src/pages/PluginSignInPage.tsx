import { Link, useLocation, useNavigate, useSearch } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import type {
  PluginSignInClientRead,
  ReadSignInClientParams,
} from "@/api/generated/initiativeAPI.schemas";
import {
  useAuthorizeSignIn,
  useReadSignInClient,
  useReadSignInPlaces,
} from "@/api/generated/plugin-platform/plugin-platform";
import { owedAccountStep } from "@/components/account/owedAccountStep";
import { ServerChip } from "@/components/auth/ServerChoice";
import { SignInFrame } from "@/components/auth/SignInFrame";
import { useAuth } from "@/hooks/useAuth";
import { useCommunities } from "@/hooks/useCommunities";
import { getErrorMessage } from "@/lib/errorMessage";
import { Button } from "@/ui/button";
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from "@/ui/card";
import { Input } from "@/ui/input";
import { listFormat } from "@/ui/lib/intl";
import { SkeletonRegion } from "@/ui/page-skeletons";
import { Skeleton } from "@/ui/skeleton";

/** The authorize request's parameters, as a plug-in sends them. */
export const SIGN_IN_PARAMS = [
  "client_id",
  "redirect_uri",
  "response_type",
  "scope",
  "state",
  "nonce",
  "code_challenge",
  "code_challenge_method",
  "resource",
  "mcp_client_name",
  "mcp_client_host",
] as const;

/** The request's parameters, each as the plug-in sent it. */
export type SignInSearch = Partial<Record<(typeof SIGN_IN_PARAMS)[number], string>>;

/** This page's own address, request and all: where signing in or up returns to. */
const useHere = () => useLocation({ select: (location) => location.href });

/**
 * Sign in with Initiative: a plug-in or an AI assistant sent somebody here to
 * sign in and allow it, and they go back with a code for their whole account.
 *
 * The client and its return address are checked before anything is shown;
 * a request that fails is answered here and never sent back. Signed out, the
 * page offers Initiative's own sign-in and sign-up, which return here. Signed
 * in, it asks them to allow the client. A plug-in with nowhere to open yet
 * offers instead to add it to a community the person runs, or to start one.
 */
export const PluginSignInPage = () => {
  const { t } = useTranslation(["auth", "common"]);
  const search = useSearch({ strict: false }) as SignInSearch;
  const params: ReadSignInClientParams = Object.fromEntries(
    SIGN_IN_PARAMS.map((name) => [name, search[name] ?? null])
  );
  const { user, loading } = useAuth();
  const clientQuery = useReadSignInClient(params, { query: { retry: false } });
  const client = clientQuery.data;

  // A malformed request from a known plug-in is the plug-in's to hear about.
  useEffect(() => {
    if (client?.refusal_redirect) window.location.replace(client.refusal_redirect);
  }, [client?.refusal_redirect]);

  if (clientQuery.isError) {
    return (
      <Frame title={t("pluginSignIn.unavailableTitle")}>
        <p className="text-center text-muted-foreground text-sm">
          {getErrorMessage(clientQuery.error, "auth:pluginSignIn.unavailable")}
        </p>
      </Frame>
    );
  }
  if (!client || client.refusal_redirect || loading) {
    return (
      <Frame title={t("pluginSignIn.title")}>
        <SkeletonRegion>
          <Skeleton className="h-10 w-full" />
        </SkeletonRegion>
      </Frame>
    );
  }
  if (!user) return <SignedOut client={client} />;
  return (
    owedAccountStep(user) ??
    (client.assistant ? (
      <AllowAssistant client={client} params={params} />
    ) : (
      <AllowPlugin client={client} params={params} />
    ))
  );
};

const Frame = ({
  title,
  description,
  children,
  footer,
}: {
  title: string;
  description?: string;
  children: React.ReactNode;
  footer?: React.ReactNode;
}) => (
  <SignInFrame>
    <Card className="w-full max-w-md shadow-lg">
      <CardHeader className="items-center text-center">
        <CardTitle>{title}</CardTitle>
        {description ? <CardDescription>{description}</CardDescription> : null}
      </CardHeader>
      <CardContent className="space-y-3">{children}</CardContent>
      {footer ? <CardFooter className="flex-col gap-2">{footer}</CardFooter> : null}
      <CardFooter>
        <ServerChip />
      </CardFooter>
    </Card>
  </SignInFrame>
);

const Cancel = ({ client }: { client: PluginSignInClientRead }) => {
  const { t } = useTranslation("auth");
  return (
    <Button variant="ghost" className="w-full" asChild>
      <a href={client.cancel_redirect}>{t("pluginSignIn.cancel")}</a>
    </Button>
  );
};

/** Initiative's own sign-in and sign-up, each coming back here. */
const SignedOut = ({ client }: { client: PluginSignInClientRead }) => {
  const { t } = useTranslation("auth");
  const next = useHere();
  return (
    <Frame
      title={t("pluginSignIn.signInTo", { name: client.name })}
      description={
        client.assistant
          ? t("pluginSignIn.assistantWants", { name: client.name })
          : t("pluginSignIn.whatItLearns", { name: client.name })
      }
      footer={<Cancel client={client} />}
    >
      <Button className="w-full" asChild>
        <Link to="/login" search={{ next }}>
          {t("pluginSignIn.signIn")}
        </Link>
      </Button>
      <Button variant="outline" className="w-full" asChild>
        <Link to="/start" search={{ next }}>
          {t("pluginSignIn.createAccount")}
        </Link>
      </Button>
    </Frame>
  );
};

/** Who is signed in, a way to change that, and a way back out. */
const Footer = ({ client }: { client: PluginSignInClientRead }) => {
  const { t } = useTranslation("auth");
  const { user, logout } = useAuth();
  return (
    <>
      <p className="text-center text-muted-foreground text-xs">
        {t("pluginSignIn.signedInAs", { handle: user?.username ?? "" })}{" "}
        <button
          type="button"
          className="text-primary underline-offset-4 hover:underline"
          onClick={() => void logout()}
        >
          {t("pluginSignIn.switchAccount")}
        </button>
      </p>
      <Cancel client={client} />
    </>
  );
};

/** Send the person back with a code for their whole account. */
const AllowButton = ({ params }: { params: ReadSignInClientParams }) => {
  const { t } = useTranslation("auth");
  const authorize = useAuthorizeSignIn();
  return (
    <>
      <Button
        className="w-full"
        disabled={authorize.isPending || authorize.isSuccess}
        onClick={() =>
          authorize.mutate(
            { data: params },
            { onSuccess: ({ redirect_to }) => window.location.assign(redirect_to) }
          )
        }
      >
        {t("pluginSignIn.allow")}
      </Button>
      {authorize.isError ? (
        <p className="text-destructive text-sm">
          {getErrorMessage(authorize.error, "auth:pluginSignIn.unavailable")}
        </p>
      ) : null}
    </>
  );
};

/**
 * An AI assistant asks for the account. The page names it by what it
 * registered as, and by where the person goes back to, since a registration
 * calls itself whatever it likes.
 */
const AllowAssistant = ({
  client,
  params,
}: {
  client: PluginSignInClientRead;
  params: ReadSignInClientParams;
}) => {
  const { t } = useTranslation("auth");
  return (
    <Frame
      title={t("pluginSignIn.assistantTitle", { name: client.name })}
      description={t("pluginSignIn.assistantReach", { name: client.name })}
      footer={<Footer client={client} />}
    >
      <p className="text-center text-muted-foreground text-sm">
        {t("pluginSignIn.returnsTo", { host: client.return_host })}
      </p>
      <AllowButton params={params} />
    </Frame>
  );
};

/**
 * A plug-in asks for the account. It opens in every place the person may
 * open it, and switches between them itself; the page names the communities
 * it will see. Signing somebody in for an MCP client, it names that client
 * and where it goes back to, as an assistant's page does. With nowhere to
 * open it yet, the page offers to add it.
 */
const AllowPlugin = ({
  client,
  params,
}: {
  client: PluginSignInClientRead;
  params: ReadSignInClientParams;
}) => {
  const { t, i18n } = useTranslation(["auth", "common"]);
  // Read afresh each time the page opens: somebody returning from adding the
  // plug-in to a community must see it there.
  const placesQuery = useReadSignInPlaces(params, {
    query: { retry: false, refetchOnMount: "always" },
  });
  // Only an answer read since the page opened counts, so a cached one never
  // offers to open a plug-in that is no longer anywhere.
  const read = placesQuery.isFetchedAfterMount && !placesQuery.isError;
  const places = read ? (placesQuery.data?.places ?? []) : [];
  const communities = [...new Set(places.map((place) => place.community_name))];
  const footer = <Footer client={client} />;

  // A read that failed says nothing about where the plug-in is.
  if (placesQuery.isError) {
    return (
      <Frame title={t("pluginSignIn.title")} footer={footer}>
        <p className="text-center text-destructive text-sm">
          {getErrorMessage(placesQuery.error, "auth:pluginSignIn.placesFailed")}
        </p>
        <Button className="w-full" onClick={() => void placesQuery.refetch()}>
          {t("common:tryAgain")}
        </Button>
      </Frame>
    );
  }

  if (!read) {
    return (
      <Frame title={t("pluginSignIn.title")} footer={footer}>
        <SkeletonRegion>
          <Skeleton className="h-10 w-full" />
        </SkeletonRegion>
      </Frame>
    );
  }

  if (places.length === 0) {
    return (
      <Frame title={t("pluginSignIn.nowhereTitle", { name: client.name })} footer={footer}>
        {client.listing_public_id ? (
          <AddToCommunity
            client={client}
            listing={client.listing_public_id}
            installed={placesQuery.data?.installed_community_ids ?? []}
          />
        ) : null}
      </Frame>
    );
  }

  const mcpClient = client.mcp_client_name;
  return (
    <Frame
      title={
        mcpClient
          ? t("pluginSignIn.mcpClientTitle", { client: mcpClient, name: client.name })
          : t("pluginSignIn.continueTo", { name: client.name })
      }
      description={
        mcpClient
          ? t("pluginSignIn.mcpClientReach", { client: mcpClient, name: client.name })
          : t("pluginSignIn.whatItLearns", { name: client.name })
      }
      footer={footer}
    >
      {mcpClient ? (
        <p className="text-center text-muted-foreground text-sm">
          {t("pluginSignIn.returnsTo", { host: client.mcp_client_host })}
        </p>
      ) : null}
      <p className="text-center text-muted-foreground text-sm">
        {t("pluginSignIn.itSees", {
          name: client.name,
          communities: listFormat(i18n.language).format(communities),
        })}
      </p>
      <AllowButton params={params} />
    </Frame>
  );
};

/**
 * No place to open the plug-in yet: add it to a community the person runs,
 * through the marketplace's own install (and checkout, for a paid one), or
 * start a community for it. Both come back here.
 */
const AddToCommunity = ({
  client,
  listing,
  installed,
}: {
  client: PluginSignInClientRead;
  listing: string;
  installed: number[];
}) => {
  const { t } = useTranslation(["auth", "communities"]);
  const navigate = useNavigate();
  const { communities, canCreateCommunities, createCommunity } = useCommunities();
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const next = useHere();

  const addTo = (communityId: number) =>
    navigate({
      to: "/c/$communityId/marketplace/$publicId",
      params: { communityId: String(communityId), publicId: listing },
      search: { next },
    });

  const runs = communities.filter(
    (community) => community.can.seat && !installed.includes(community.id)
  );

  const start = async () => {
    setBusy(true);
    setError(null);
    try {
      const made = await createCommunity({ name: name.trim() });
      await addTo(made.id);
    } catch (err) {
      setError(getErrorMessage(err, "communities:unableToCreateCommunity"));
      setBusy(false);
    }
  };

  return (
    <>
      <p className="text-center text-muted-foreground text-sm">
        {installed.length > 0
          ? t("pluginSignIn.notAllowed", { name: client.name })
          : t("pluginSignIn.notAdded", { name: client.name })}
      </p>
      {runs.map((community) => (
        <Button
          key={community.id}
          variant="outline"
          className="w-full justify-start"
          onClick={() => void addTo(community.id)}
        >
          {t("pluginSignIn.addTo", { name: client.name, community: community.name })}
        </Button>
      ))}
      {canCreateCommunities ? (
        <form
          className="space-y-2"
          onSubmit={(event) => {
            event.preventDefault();
            if (name.trim()) void start();
          }}
        >
          <Input
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder={t("pluginSignIn.communityName")}
            aria-label={t("pluginSignIn.communityName")}
          />
          <Button type="submit" className="w-full" disabled={busy || !name.trim()}>
            {t("pluginSignIn.startCommunity", { name: client.name })}
          </Button>
          {error ? <p className="text-destructive text-sm">{error}</p> : null}
        </form>
      ) : runs.length === 0 ? (
        <p className="text-center text-muted-foreground text-sm">
          {t("pluginSignIn.askAnAdmin", { name: client.name })}
        </p>
      ) : null}
    </>
  );
};
