import { Link2, Unlink } from "lucide-react";
import { type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";

import type { LinkedProvider, LoginProviderEntry } from "@/api/generated/initiativeAPI.schemas";
import {
  getReadSignInProvidersQueryKey,
  useBeginProviderLink,
  useDisconnectProvider,
  useReadSignInProviders,
} from "@/api/generated/users/users";
import { ProviderMark } from "@/components/auth/ProviderMark";
import { SettingsSection } from "@/components/settings/SettingsSection";
import { useProviderSignIn } from "@/hooks/useProviderSignIn";
import { getErrorMessage } from "@/lib/errorMessage";
import { toast } from "@/lib/mascotToast";
import { queryClient } from "@/lib/queryClient";
import { Button } from "@/ui/button";
import { ConfirmDialog } from "@/ui/confirm-dialog";
import { formatDateTime } from "@/ui/lib/formatDate";
import { ListSkeleton, SkeletonRegion } from "@/ui/page-skeletons";
import { StatusMessage } from "@/ui/status-message";

const ProviderRow = ({
  provider,
  detail,
  children,
}: {
  provider: LoginProviderEntry;
  detail?: string;
  children: ReactNode;
}) => (
  <li className="flex flex-wrap items-center justify-between gap-4 rounded-lg border p-4">
    <div className="flex min-w-0 items-center gap-3">
      <ProviderMark icon={provider.icon} />
      <div className="min-w-0">
        <p className="font-medium">{provider.display_name}</p>
        {detail ? <p className="text-muted-foreground text-sm">{detail}</p> : null}
      </div>
    </div>
    {children}
  </li>
);

/**
 * The identity providers the account signs in with, on its own security page.
 *
 * Connecting one is a trip to the provider: the server hands over a ticket,
 * the provider's sign-in runs with it, and the code it comes back with is
 * redeemed by `useFinishProviderLink` on the page it lands on. Connecting and
 * disconnecting both need a proof that it is the person, which the API client
 * asks for when the server refuses for want of one.
 *
 * Left off the page where the account has none and none can be connected.
 */
export const SignInProvidersSection = () => {
  const { t } = useTranslation(["settings", "errors"]);
  const query = useReadSignInProviders();
  const providerSignIn = useProviderSignIn();
  const [disconnecting, setDisconnecting] = useState<LinkedProvider | null>(null);

  const connect = useBeginProviderLink({
    mutation: {
      onError: (err) => toast.error(getErrorMessage(err, "settings:signInProviders.connectFailed")),
    },
  });

  const disconnect = useDisconnectProvider({
    mutation: {
      onSuccess: () => {
        toast.success(t("signInProviders.disconnected"));
        void queryClient.invalidateQueries({ queryKey: getReadSignInProvidersQueryKey() });
      },
      onError: (err) =>
        toast.error(getErrorMessage(err, "settings:signInProviders.disconnectFailed")),
      onSettled: () => setDisconnecting(null),
    },
  });

  const linked = query.data?.linked ?? [];
  const linkedIds = new Set(linked.map((link) => link.provider.id));
  const connectable = (query.data?.available ?? []).filter(
    (provider): provider is LoginProviderEntry & { id: number } =>
      provider.id !== null && !linkedIds.has(provider.id)
  );

  if (query.isSuccess && linked.length === 0 && connectable.length === 0) return null;

  const startConnect = (provider: LoginProviderEntry & { id: number }) =>
    connect.mutate(
      { providerId: provider.id },
      { onSuccess: ({ ticket }) => void providerSignIn(provider.login_url, { link: ticket }) }
    );

  return (
    <SettingsSection
      title={t("signInProviders.title")}
      description={t("signInProviders.description")}
    >
      {query.isLoading ? (
        <SkeletonRegion>
          <ListSkeleton rows={2} />
        </SkeletonRegion>
      ) : query.isError ? (
        <StatusMessage onRetry={query.refetch} />
      ) : (
        <ul className="space-y-3">
          {linked.map((link) => (
            <ProviderRow
              key={`linked-${link.id}`}
              provider={link.provider}
              detail={
                link.last_used_at
                  ? t("signInProviders.lastUsed", { date: formatDateTime(link.last_used_at) })
                  : t("signInProviders.neverUsed")
              }
            >
              <Button
                type="button"
                variant="outline"
                size="sm"
                aria-label={t("signInProviders.disconnectLabel", {
                  provider: link.provider.display_name,
                })}
                onClick={() => setDisconnecting(link)}
              >
                <Unlink className="h-4 w-4" />
                {t("signInProviders.disconnect")}
              </Button>
            </ProviderRow>
          ))}
          {connectable.map((provider) => (
            <ProviderRow key={`available-${provider.id}`} provider={provider}>
              <Button
                type="button"
                variant="outline"
                size="sm"
                aria-label={t("signInProviders.connectLabel", {
                  provider: provider.display_name,
                })}
                disabled={connect.isPending}
                onClick={() => startConnect(provider)}
              >
                <Link2 className="h-4 w-4" />
                {t("signInProviders.connect")}
              </Button>
            </ProviderRow>
          ))}
        </ul>
      )}

      <ConfirmDialog
        open={disconnecting !== null}
        onOpenChange={(open) => {
          if (!open) setDisconnecting(null);
        }}
        title={t("signInProviders.disconnectTitle", {
          provider: disconnecting?.provider.display_name ?? "",
        })}
        description={t("signInProviders.disconnectDescription", {
          provider: disconnecting?.provider.display_name ?? "",
        })}
        confirmLabel={t("signInProviders.disconnect")}
        loadingLabel={t("signInProviders.disconnecting")}
        isLoading={disconnect.isPending}
        destructive
        onConfirm={() => {
          if (disconnecting) disconnect.mutate({ identityId: disconnecting.id });
        }}
      />
    </SettingsSection>
  );
};
