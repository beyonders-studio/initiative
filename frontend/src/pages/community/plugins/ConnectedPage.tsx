import { useRouter, useSearch } from "@tanstack/react-router";
import {
  Building2,
  CircleCheck,
  CircleX,
  Clock,
  ExternalLink,
  Hourglass,
  ListChecks,
  Loader2,
  LogIn,
  Smartphone,
  TriangleAlert,
} from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import type { PluginConnectionOutcome } from "@/api/generated/initiativeAPI.schemas";
import {
  choosePluginConnection,
  useReadPluginConnectionChoices,
} from "@/api/generated/plugin-platform/plugin-platform";
import { invalidate, q } from "@/api/query-keys";
import { LogoIcon } from "@/components/icons/LogoIcon";
import { connectingApp } from "@/lib/appConnect";
import { Button } from "@/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/ui/card";

/**
 * How a vendor flow ended, in the ways it can, and the one where it waits on
 * the person.
 *
 * Initiative runs the flow and hands the person back here with one word, and
 * the sentence is written here — once, in every language this product speaks.
 *
 * They are told apart by whose move is next, because that is the only thing the
 * reader needs from this page. `awaiting_approval` is the one where the answer
 * is *somebody else's*: a vendor whose organization-wide install belongs to an
 * owner turns a request from anybody else into an approval for one of them, so
 * nothing failed and there is nothing to retry yet. `sign_in_required` is
 * the other: the flow is finished only in the browser where the person who
 * started it is signed in. `app_only` is a flow the app started, which only
 * the app finishes. `choose` is the person's: the plug-in answered several
 * accounts, and they pick one here. `install` is said only to an app, which
 * goes on to the vendor's install page itself.
 */
const OUTCOMES: Record<PluginConnectionOutcome, { icon: typeof CircleCheck; tone: string }> = {
  connected: { icon: CircleCheck, tone: "text-emerald-600 dark:text-emerald-400" },
  refused: { icon: CircleX, tone: "text-destructive" },
  expired: { icon: Clock, tone: "text-muted-foreground" },
  not_recorded: { icon: TriangleAlert, tone: "text-amber-600 dark:text-amber-400" },
  awaiting_approval: { icon: Hourglass, tone: "text-sky-600 dark:text-sky-400" },
  sign_in_required: { icon: LogIn, tone: "text-amber-600 dark:text-amber-400" },
  app_only: { icon: Smartphone, tone: "text-sky-600 dark:text-sky-400" },
  choose: { icon: ListChecks, tone: "text-sky-600 dark:text-sky-400" },
  install: { icon: ExternalLink, tone: "text-sky-600 dark:text-sky-400" },
};

function isOutcome(value: unknown): value is PluginConnectionOutcome {
  return typeof value === "string" && value in OUTCOMES;
}

/**
 * Where a member lands after a plug-in's vendor flow.
 *
 * Deliberately outside the authenticated tree. The connect opens in its own
 * tab, so this is the last thing in that tab and the only useful action is
 * closing it — the member's real session is still sitting where they left it.
 * Requiring a session to read one word back would mean a login screen at the
 * end of a flow that already succeeded.
 *
 * The one ending that is not terminal is `choose`: the address carries the
 * flow, sealed with the accounts the plug-in answered, and the person who
 * started it picks one here, in the session that tab already holds. An app
 * opens this page in itself for the same pick, and goes back from it.
 */
export function ConnectedPage() {
  const { t } = useTranslation(["plugins", "common"]);
  const router = useRouter();
  const search = useSearch({ strict: false }) as { outcome?: string; choice?: string };
  const choice = search.choice ?? "";
  // Anything else is a link that was edited or truncated. `expired` is the
  // right thing to say about it: start again from the plug-in's settings, which is
  // the remedy for every unreadable ending.
  const given: PluginConnectionOutcome = isOutcome(search.outcome) ? search.outcome : "expired";
  const [picked, setPicked] = useState<number | null>(null);
  const [ended, setEnded] = useState<PluginConnectionOutcome | null>(null);
  const listed = useReadPluginConnectionChoices(
    { choice },
    { query: { enabled: given === "choose" && !!choice, retry: false } }
  );

  // The list's own answer ends the page when it is not a list: the flow ran
  // out of time, or this session is not the person who started it.
  const read = listed.isError ? "sign_in_required" : listed.data?.outcome;
  const outcome: PluginConnectionOutcome =
    ended ?? (given !== "choose" ? given : choice ? (read ?? "choose") : "expired");
  const { icon: Icon, tone } = OUTCOMES[outcome];

  const pick = async (position: number) => {
    setPicked(position);
    try {
      setEnded((await choosePluginConnection({ choice, position })).outcome);
    } catch {
      setEnded("not_recorded");
    }
    void invalidate(q.plugins(), q.pluginServices());
  };

  return (
    <div className="flex min-h-app items-center justify-center p-4">
      <Card className="w-full max-w-md">
        <CardHeader className="items-center text-center">
          <LogoIcon className="mb-2 h-8 w-8" />
          <Icon className={`h-8 w-8 ${tone}`} aria-hidden />
          <CardTitle>{t(`plugins:connected.${outcome}.title`)}</CardTitle>
          <CardDescription>{t(`plugins:connected.${outcome}.body`)}</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-2 text-center text-muted-foreground text-sm">
          {outcome === "choose" ? (
            listed.data ? (
              listed.data.labels.map((label, position) => (
                <Button
                  // The labels are the plug-in's, and two may read alike.
                  // biome-ignore lint/suspicious/noArrayIndexKey: a pick names its position
                  key={position}
                  variant="outline"
                  className="justify-start"
                  disabled={picked !== null}
                  onClick={() => void pick(position)}
                >
                  {picked === position ? (
                    <Loader2 className="h-4 w-4 animate-spin" aria-hidden />
                  ) : (
                    <Building2 className="h-4 w-4" aria-hidden />
                  )}
                  <span className="truncate">{label}</span>
                </Button>
              ))
            ) : (
              <Loader2 className="mx-auto h-5 w-5 animate-spin" aria-label={t("common:loading")} />
            )
          ) : connectingApp() ? (
            <Button variant="outline" onClick={() => router.history.back()}>
              {t("common:done")}
            </Button>
          ) : (
            t("plugins:connected.closeTab")
          )}
        </CardContent>
      </Card>
    </div>
  );
}
