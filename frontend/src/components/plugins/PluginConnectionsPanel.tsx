/**
 * A plug-in's settings, grouped by connection.
 *
 * The grouping is the point rather than a layout choice. A plug-in does not have
 * "settings" — it has connections, each of which reaches a different system
 * with different permissions, and each of which is supplied by a different
 * person. Showing them as one flat form would hide the distinction that
 * matters:
 *
 * - A **community connection** is one credential the whole community uses. A community
 *   admin fills it in; everyone else sees whether it is set, because whether an
 *   plug-in can do its job is not a secret. Some are typed and some are not: where
 *   the vendor authorizes an organization through a page of its own, the admin
 *   is sent there and Initiative records what came back, so the form has
 *   nothing in it and a button instead.
 * - A **personal connection** is each member's own account at a vendor that
 *   authorizes people rather than organizations. Every member sees their own
 *   state and only their own — the server answers per viewer, so there is
 *   nothing to filter here.
 *
 * A stored value never comes back. A secret field that already holds one shows
 * as set and renders empty, so typing into it replaces the value and leaving it
 * alone keeps it. That is why the form sends only the keys that were touched.
 *
 * Whoever sets a connection up reads how, in the plug-in's words: the
 * permissions to grant the credential, a line under each field, and when the
 * plug-in turns what was typed down, what to fix. Its steps are the plug-in's
 * help, which the body around this panel shows above it.
 *
 * One renderer draws every plug-in's form, from the field types the pinned
 * definition declares — a new plug-in needs no code here.
 */

import { Link } from "@tanstack/react-router";
import { KeyRound, Plug, ShieldCheck, TriangleAlert } from "lucide-react";
import { Fragment, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import type {
  CommunityPluginBorrowRead,
  CommunityPluginConnectionRead,
  CommunityPluginSetupRead,
} from "@/api/generated/initiativeAPI.schemas";
import { useReadPluginConnectionSummary } from "@/api/generated/plugins/plugins";
import { PluginSummaryFigures } from "@/components/communities/PluginSummaryCards";
import { PluginSetupWizard } from "@/components/plugins/PluginSetupWizard";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import {
  useBorrowConnection,
  useCommunityPluginDetail,
  useConnectPlugin,
  useDisconnectPlugin,
  usePluginSetup,
  useUpdatePluginConfig,
} from "@/hooks/useCommunityPluginDetail";
import { useSetPluginScopes } from "@/hooks/useCommunityPlugins";
import { useConnectFlow } from "@/hooks/useConnectFlow";
import { useCommunityPath } from "@/lib/communityUrl";
import { getErrorMessage, pluginMessageIn } from "@/lib/errorMessage";
import { toast } from "@/lib/mascotToast";
import { Badge } from "@/ui/badge";
import { Button } from "@/ui/button";
import { CopyButton } from "@/ui/copy-button";
import { Field } from "@/ui/field";
import { Input } from "@/ui/input";
import { Label } from "@/ui/label";
import { localized } from "@/ui/lib/localized";
import { SecretInput } from "@/ui/secret-input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";
import { Switch } from "@/ui/switch";

/** One typed input in a connection's form, as the pinned definition declares
 *  it. The read carries fields untyped, because their shape
 *  is the manifest's rather than the API's. */
interface PluginConnectionField {
  key: string;
  type: "string" | "secret" | "url" | "bool" | "select" | "int";
  label: Record<string, string>;
  /** A line under the label. */
  description?: Record<string, string>;
  required?: boolean;
  options?: string[];
  /** Returned by the plug-in when a vendor flow finishes — never typed. */
  managed?: boolean;
}

/** What the credential will be used for: the API, and the permissions to grant
 *  it. */
interface AccessHint {
  api?: string;
  scopes?: string[];
}

/** A value being set, or `null` to clear it. */
type PluginConfigValue = string | number | boolean | null;

export interface PluginConnectionsPanelProps {
  pluginId: number;
  connections: CommunityPluginConnectionRead[];
  /** Holds the seat, which sets the community-wide connections. */
  canManage: boolean;
  /** Plug-ins are managed by whoever runs the server: the community-wide
   * connections are read-only. A member's own account still connects. */
  closed?: boolean;
}

export function PluginConnectionsPanel({
  pluginId,
  connections,
  canManage,
  closed = false,
}: PluginConnectionsPanelProps) {
  const { t } = useTranslation(["plugins"]);

  if (!connections.length) {
    return <p className="text-muted-foreground text-sm">{t("plugins:connections.none")}</p>;
  }

  return (
    <div className="space-y-4">
      {connections.map((connection) =>
        connection.scope === "static" ? (
          <CommunityConnection
            key={connection.id}
            pluginId={pluginId}
            connection={connection}
            canManage={canManage && !closed}
          />
        ) : (
          <PersonalConnection key={connection.id} pluginId={pluginId} connection={connection} />
        )
      )}
    </div>
  );
}

/** The shared frame: name and whether it is set. */
function ConnectionShell({
  connection,
  icon,
  scopeLabel,
  children,
}: {
  connection: CommunityPluginConnectionRead;
  icon: React.ReactNode;
  scopeLabel: string;
  children: React.ReactNode;
}) {
  const { t, i18n } = useTranslation(["plugins"]);
  const name = localized(connection.label, i18n.language) ?? connection.id;

  return (
    <section className="space-y-3 rounded-lg border p-4">
      <header className="flex flex-wrap items-center gap-2">
        {icon}
        <h3 className="font-medium text-sm">{name}</h3>
        <Badge variant="outline">{scopeLabel}</Badge>
        {connection.satisfied ? (
          <Badge variant="secondary">{t("plugins:connections.set")}</Badge>
        ) : (
          <Badge variant="outline">{t("plugins:connections.notSet")}</Badge>
        )}
      </header>

      {children}
    </section>
  );
}

// --- the community's own credential ---------------------------------------------

function CommunityConnection({
  pluginId,
  connection,
  canManage,
}: {
  pluginId: number;
  connection: CommunityPluginConnectionRead;
  canManage: boolean;
}) {
  const { t, i18n } = useTranslation(["plugins", "common"]);
  const [draft, setDraft] = useState<Record<string, PluginConfigValue>>({});
  const save = useUpdatePluginConfig(pluginId);
  const clear = useDisconnectPlugin(pluginId);
  const connect = useConnectPlugin(pluginId);
  const flow = useConnectFlow();
  const communityId = useActiveCommunityId();

  // What follows the connection once it is made, for whoever manages it: a
  // setup its plug-in walks them through, and how it stands. The server
  // offers either only to them.
  const made = connection.satisfied;
  const offersSetup = canManage && connection.setup !== null;
  const setup = usePluginSetup(pluginId, connection.id, offersSetup && made);
  const [wizard, setWizard] = useState<CommunityPluginSetupRead | null>(null);
  const showsSummary = canManage && made && connection.summary_returns.length > 0;
  const summary = useReadPluginConnectionSummary(communityId, pluginId, connection.id, {
    query: { enabled: showsSummary },
  });

  // Just made: ask the plug-in afresh, and open the wizard when it asks
  // anything. A plug-in that does not answer leaves the row's button to try.
  const askSetup = async () => {
    if (!offersSetup) return;
    try {
      const asked = await setup.ask();
      if (asked.steps.length > 0) setWizard(asked);
    } catch {
      // Said by the row: it offers no setup until the plug-in answers one.
    }
  };

  // A flow started here ends in another tab or window, and the connection
  // reads as made once this one reads it again: that is when its setup opens.
  const flowStarted = useRef(false);
  const wasMade = useRef(made);
  const askSetupRef = useRef(askSetup);
  askSetupRef.current = askSetup;
  useEffect(() => {
    const justMade = made && !wasMade.current;
    wasMade.current = made;
    if (justMade && flowStarted.current) {
      flowStarted.current = false;
      void askSetupRef.current();
    }
  }, [made]);

  // Only what was touched. A secret already stored renders empty, so sending
  // untouched keys would clear the values the admin came here to keep.
  const touched = Object.keys(draft);

  // A managed field is filled when a vendor flow finishes, never typed here,
  // so a connection whose every field is managed has no form at all — which is
  // exactly the case a flow exists for.
  const fields = connection.fields as unknown as PluginConnectionField[];
  // The server's operator connected it for every community: it is shown, and
  // only they can change it.
  const platform = connection.platform;
  const typed = platform ? [] : fields.filter((field) => !field.managed);
  const vendorFlow = connection.runs_flow && !platform;
  // What to grant is for whoever sets it up: nobody here, once the operator has.
  const accessHint = platform ? null : (connection.access_hint as AccessHint | null);

  // What the flow recorded, shown rather than reduced to "Set". Otherwise the
  // admin who just chose an account at a vendor has no way to see which one
  // they chose — and no way to notice they chose the wrong one. Secrets are
  // absent by construction: `values` carries the non-secret half and the other
  // one is never sent back.
  const recorded = fields.filter(
    (field) => field.managed && connection.values[field.key] !== undefined
  );

  const start = () =>
    connect.mutate(connection.id, {
      onSuccess: (started) => {
        // A new tab rather than a redirect, so the admin comes back to where
        // they were. The address is the server's to build — see
        // PersonalConnection.
        if (started.connect_url) {
          flowStarted.current = true;
          void flow.open(started.connect_url);
          return;
        }
        toast.error(t("plugins:connections.connectUnavailable"));
      },
    });

  const submit = () => {
    save.mutate(
      { [connection.id]: draft },
      {
        onSuccess: (saved) => {
          setDraft({});
          toast.success(t("plugins:connections.saved"));
          // Saved, and checked where the plug-in checks it: made.
          if (saved.connections.find((one) => one.id === connection.id)?.satisfied) {
            void askSetup();
          }
        },
      }
    );
  };

  return (
    <ConnectionShell
      connection={connection}
      icon={<KeyRound className="h-4 w-4 text-muted-foreground" aria-hidden />}
      scopeLabel={t("plugins:connections.communityScope")}
    >
      {canManage ? (
        <>
          {(vendorFlow || platform) && (
            <p className="text-muted-foreground text-sm">
              {t(
                platform
                  ? "plugins:connections.platformExplainer"
                  : "plugins:connections.communityFlowExplainer"
              )}
            </p>
          )}
          {connection.borrow && (
            <BorrowedConnection
              pluginId={pluginId}
              connection={connection}
              borrow={connection.borrow}
              onConnected={() => void askSetup()}
            />
          )}
          {accessHint && <AccessHintList hint={accessHint} />}
          {connection.account_label && (
            // The account the plug-in checked what was typed against.
            <span className="flex items-center gap-1.5 text-sm">
              <ShieldCheck className="h-4 w-4 text-muted-foreground" aria-hidden />
              {t("plugins:connections.connectedAs", { account: connection.account_label })}
            </span>
          )}
          {showsSummary && (
            <div className="space-y-2">
              <PluginSummaryFigures
                summary={{ returns: connection.summary_returns }}
                data={summary.data}
                isError={summary.isError}
              />
            </div>
          )}
          {recorded.length > 0 && (
            <dl className="grid gap-x-3 gap-y-1 text-sm sm:grid-cols-[max-content_1fr]">
              {recorded.map((field) => (
                <Fragment key={field.key}>
                  <dt className="text-muted-foreground">
                    {localized(field.label, i18n.language) ?? field.key}
                  </dt>
                  <dd className="break-all">{String(connection.values[field.key])}</dd>
                </Fragment>
              ))}
            </dl>
          )}
          {typed.length > 0 && (
            <div className="grid grid-cols-pair gap-3">
              {typed.map((field) => (
                <ConnectionFieldInput
                  key={field.key}
                  field={field}
                  connection={connection}
                  value={draft[field.key]}
                  onChange={(value) =>
                    setDraft(({ [field.key]: _, ...rest }) =>
                      value === undefined ? rest : { ...rest, [field.key]: value }
                    )
                  }
                />
              ))}
            </div>
          )}
          <div className="flex flex-wrap items-center gap-2">
            {made && connection.setup && setup.asked.data && setup.asked.data.steps.length > 0 && (
              <Button size="sm" onClick={() => setWizard(setup.asked.data ?? null)}>
                {localized(connection.setup.label, i18n.language) ?? t("plugins:setup.open")}
              </Button>
            )}
            {vendorFlow && (
              <Button size="sm" onClick={start} pending={connect.isPending}>
                {connection.satisfied
                  ? t("plugins:connections.reconnect")
                  : t("plugins:connections.connect")}
              </Button>
            )}
            {typed.length > 0 && (
              <Button
                size="sm"
                onClick={submit}
                disabled={!touched.length}
                pending={save.isPending}
              >
                {t("common:save")}
              </Button>
            )}
            {connection.satisfied && !platform && (
              <Button
                size="sm"
                variant="outline"
                disabled={clear.isPending}
                onClick={() =>
                  clear.mutate(connection.id, {
                    onSuccess: () => toast.success(t("plugins:connections.cleared")),
                  })
                }
              >
                {t("plugins:connections.clear")}
              </Button>
            )}
          </div>
          {save.isError && (
            // Kept in view while the admin goes to fix it at the vendor: the
            // plug-in's own word on what was wrong, or what the save said.
            <p role="alert" className="flex items-start gap-2 text-destructive text-sm">
              <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
              {localized(pluginMessageIn(save.error), i18n.language) ??
                getErrorMessage(save.error, "plugins:error")}
            </p>
          )}
          <PluginSetupWizard
            pluginId={pluginId}
            connectionId={connection.id}
            setup={wizard}
            onClose={() => setWizard(null)}
          />
        </>
      ) : (
        // Not a secret, and useful: a member seeing a widget sit dark should be
        // able to tell whether an admin still has something to fill in.
        <p className="text-muted-foreground text-sm">
          {connection.satisfied
            ? t("plugins:connections.memberSet")
            : t("plugins:connections.memberNotSet")}
        </p>
      )}
    </ConnectionShell>
  );
}

/**
 * A connection the plug-in uses another plug-in's for: where that one stands,
 * and the one thing to do next. It has nothing to fill in, so once the other
 * plug-in is added, connected and may be used, connecting it is one button.
 */
function BorrowedConnection({
  pluginId,
  connection,
  borrow,
  onConnected,
}: {
  pluginId: number;
  connection: CommunityPluginConnectionRead;
  borrow: CommunityPluginBorrowRead;
  onConnected: () => void;
}) {
  const { t, i18n } = useTranslation(["plugins"]);
  const gp = useCommunityPath();
  const connect = useBorrowConnection(pluginId);
  const allow = useSetPluginScopes(pluginId);
  const granted = useCommunityPluginDetail(pluginId).data?.granted_scopes ?? [];
  const name = borrow.name;

  const start = () =>
    connect.mutate(connection.id, {
      onSuccess: (saved) => {
        toast.success(t("plugins:connections.borrow.connected", { name }));
        if (saved.connections.find((one) => one.id === connection.id)?.satisfied) onConnected();
      },
    });

  // Where the other plug-in's row is, to connect or update it there.
  const opensLender = borrow.install_id !== null && (
    <Button size="sm" variant="outline" asChild>
      <Link to={gp("/settings/integrations")} search={{ plugin: borrow.install_id }}>
        {t("plugins:connections.borrow.open", { name })}
      </Link>
    </Button>
  );

  const next = (() => {
    switch (borrow.state) {
      case "not_installed":
        return {
          says: t("plugins:connections.borrow.notInstalled", { name }),
          action: (
            <Button size="sm" asChild>
              <Link to={gp(`/marketplace/${borrow.plugin}`)}>
                {t("plugins:connections.borrow.install", { name })}
              </Link>
            </Button>
          ),
        };
      case "not_lent":
        return { says: t("plugins:connections.borrow.notLent", { name }), action: opensLender };
      case "not_allowed":
        return {
          says: t("plugins:connections.borrow.notAllowed", { name }),
          action: (
            <Button
              size="sm"
              pending={allow.isPending}
              onClick={() => allow.mutate([...granted, `plugins:${borrow.plugin}`])}
            >
              {t("plugins:connections.borrow.allow")}
            </Button>
          ),
        };
      case "not_connected":
        return {
          says: t("plugins:connections.borrow.notConnected", { name }),
          action: opensLender,
        };
      default:
        return {
          says:
            borrow.state === "changed" ? t("plugins:connections.borrow.changed", { name }) : null,
          action: (
            <Button size="sm" onClick={start} pending={connect.isPending}>
              {connection.satisfied
                ? t("plugins:connections.reconnect")
                : t("plugins:connections.connect")}
            </Button>
          ),
        };
    }
  })();

  return (
    <div className="space-y-2">
      <p className="text-muted-foreground text-sm">
        {t("plugins:connections.borrow.explainer", { name })}
      </p>
      {next.says && (
        <p
          className={
            borrow.state === "changed"
              ? "flex items-start gap-2 text-destructive text-sm"
              : "text-sm"
          }
        >
          {borrow.state === "changed" && (
            <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
          )}
          {next.says}
        </p>
      )}
      {next.action && <div className="flex flex-wrap items-center gap-2">{next.action}</div>}
      {connect.isError && (
        <p role="alert" className="flex items-start gap-2 text-destructive text-sm">
          <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
          {localized(pluginMessageIn(connect.error), i18n.language) ??
            getErrorMessage(connect.error, "plugins:error")}
        </p>
      )}
    </div>
  );
}

/** The permissions to grant the credential, to copy into the vendor's form. */
function AccessHintList({ hint }: { hint: AccessHint }) {
  const { t } = useTranslation(["plugins"]);
  const scopes = hint.scopes ?? [];
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <h4 className="font-medium text-sm">{t("plugins:connections.accessHint")}</h4>
        {hint.api && <span className="text-muted-foreground text-sm">{hint.api}</span>}
        {scopes.length > 0 && (
          <CopyButton
            className="ml-auto"
            variant="ghost"
            // Vendors' scope fields take a comma-separated list without spaces.
            value={scopes.join(",")}
            label={t("plugins:connections.copyScopes")}
            copiedMessage={t("plugins:connections.scopesCopied")}
          />
        )}
      </div>
      {scopes.length > 0 && (
        <ul className="flex flex-wrap gap-1.5">
          {scopes.map((scope) => (
            <li key={scope}>
              <code className="rounded bg-muted px-1.5 py-0.5 font-mono text-xs">{scope}</code>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** One input, drawn from the field type the pinned definition declares. */
function ConnectionFieldInput({
  field,
  connection,
  value,
  onChange,
}: {
  field: PluginConnectionField;
  connection: CommunityPluginConnectionRead;
  value: PluginConfigValue;
  /** `undefined` leaves the field out of the save, keeping what is stored. */
  onChange: (value: PluginConfigValue | undefined) => void;
}) {
  const { t, i18n } = useTranslation(["plugins"]);
  const label = localized(field.label, i18n.language) ?? field.key;
  const description = localized(field.description, i18n.language);
  const isSet = connection.has_value[field.key] === true;
  const stored = connection.values[field.key];
  const id = `${connection.id}-${field.key}`;

  if (field.type === "bool") {
    const current = typeof value === "boolean" ? value : stored === true;
    return (
      <div className="space-y-1.5">
        <div className="flex items-center gap-2">
          <Switch
            id={id}
            checked={current}
            onCheckedChange={onChange}
            aria-describedby={description ? `${id}-hint` : undefined}
          />
          <Label htmlFor={id}>{label}</Label>
        </div>
        {description && (
          <p id={`${id}-hint`} className="text-muted-foreground text-xs">
            {description}
          </p>
        )}
      </div>
    );
  }

  if (field.type === "select") {
    const current = typeof value === "string" ? value : (stored as string | undefined);
    return (
      <Field label={label} hint={description} id={id} className="space-y-1.5">
        <Select value={current ?? ""} onValueChange={onChange}>
          <SelectTrigger>
            <SelectValue placeholder={t("plugins:connections.choose")} />
          </SelectTrigger>
          <SelectContent>
            {(field.options ?? []).map((option) => (
              <SelectItem key={option} value={option}>
                {option}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </Field>
    );
  }

  const heading = (
    <>
      {label}
      {field.required && <span aria-hidden> *</span>}
    </>
  );

  // A stored secret is never sent back: it reads as saved, typing replaces
  // it, and an empty field keeps it.
  if (field.type === "secret") {
    return (
      <Field label={heading} hint={description} id={id} className="space-y-1.5">
        <SecretInput
          saved={isSet}
          value={typeof value === "string" ? value : ""}
          onValueChange={(next) => onChange(next || undefined)}
          placeholder={t("plugins:connections.empty")}
        />
      </Field>
    );
  }

  const current =
    typeof value === "string" || typeof value === "number"
      ? String(value)
      : ((stored as string | number | undefined) ?? "");

  return (
    <Field label={heading} hint={description} id={id} className="space-y-1.5">
      <Input
        type={field.type === "int" ? "number" : "text"}
        autoComplete="off"
        placeholder={t("plugins:connections.empty")}
        value={current}
        onChange={(event) =>
          onChange(
            field.type === "int"
              ? event.target.value === ""
                ? null
                : Number(event.target.value)
              : event.target.value
          )
        }
      />
    </Field>
  );
}

// --- a member's own account --------------------------------------------------

function PersonalConnection({
  pluginId,
  connection,
}: {
  pluginId: number;
  connection: CommunityPluginConnectionRead;
}) {
  const { t } = useTranslation(["plugins", "common"]);
  const connect = useConnectPlugin(pluginId);
  const disconnect = useDisconnectPlugin(pluginId);
  const flow = useConnectFlow();

  const start = () =>
    connect.mutate(connection.id, {
      onSuccess: (started) => {
        // The server builds the vendor's address; the client never does. A
        // new tab rather than a redirect, so the member comes back to where
        // they were; in the app, a window or the browser (useConnectFlow).
        if (started.connect_url) {
          void flow.open(started.connect_url);
          return;
        }
        toast.error(t("plugins:connections.connectUnavailable"));
      },
    });

  return (
    <ConnectionShell
      connection={connection}
      icon={<Plug className="h-4 w-4 text-muted-foreground" aria-hidden />}
      scopeLabel={t("plugins:connections.personalScope")}
    >
      <p className="text-muted-foreground text-sm">{t("plugins:connections.personalExplainer")}</p>

      {connection.blocked ? (
        <p className="flex items-center gap-2 text-destructive text-sm">
          <TriangleAlert className="h-4 w-4" aria-hidden />
          {t("plugins:connections.blocked")}
        </p>
      ) : (
        <div className="flex flex-wrap items-center gap-2">
          {connection.status === "expired" ? (
            // The vendor would not renew it: nothing reaches it until the
            // member connects again.
            <span className="flex items-center gap-1.5 text-amber-600 text-sm dark:text-amber-400">
              <TriangleAlert className="h-4 w-4" aria-hidden />
              {t("plugins:connections.expired")}
            </span>
          ) : connection.status ? (
            <span className="flex items-center gap-1.5 text-sm">
              <ShieldCheck className="h-4 w-4 text-muted-foreground" aria-hidden />
              {connection.account_label
                ? t("plugins:connections.connectedAs", { account: connection.account_label })
                : t(`plugins:connections.status.${connection.status}`, {
                    defaultValue: connection.status,
                  })}
            </span>
          ) : null}

          <Button size="sm" onClick={start} pending={connect.isPending}>
            {connection.status
              ? t("plugins:connections.reconnect")
              : t("plugins:connections.connect")}
          </Button>

          {connection.status && (
            <Button
              size="sm"
              variant="outline"
              disabled={disconnect.isPending}
              onClick={() =>
                disconnect.mutate(connection.id, {
                  onSuccess: () => toast.success(t("plugins:connections.disconnected")),
                })
              }
            >
              {t("plugins:connections.disconnect")}
            </Button>
          )}
        </div>
      )}
    </ConnectionShell>
  );
}
