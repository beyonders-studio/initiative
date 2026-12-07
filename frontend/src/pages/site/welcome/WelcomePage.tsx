/**
 * The front door, for somebody who is not signed in.
 *
 * It opens straight onto the walkthrough, a wall of notes folding up and
 * filing into the app one community after another, then shows what's inside:
 * the tools (drawn by the same sketches the create wizard uses, so a new tool
 * shows up here without anybody remembering to add it), the community side of
 * things, and the features every tool shares. It closes on signing up, where
 * plans and the free trial appear only if this deployment sells them; while
 * its sales are paused, a note there says so and takes requests instead.
 *
 * Kept short on purpose, phones most of all: a phone gets the walkthrough's
 * scenes standing still, and the wider sections fold into rows that scroll
 * sideways.
 */

import { Link, useRouter } from "@tanstack/react-router";
import type { ParseKeys } from "i18next";
import { BookOpen, Download, Gift, Server, Trash2, Undo2 } from "lucide-react";
import { useEffect } from "react";
import { useTranslation } from "react-i18next";

import { LogoIcon } from "@/components/icons/LogoIcon";
import { ToolIconTile, ToolSketch } from "@/components/initiatives/ToolSkeletons";
import { useAuth } from "@/hooks/useAuth";
import { DOCS_URL, docsUrl } from "@/lib/links";
import { TOOLS, toolCamelPlural, toolNavLabelKey } from "@/lib/tools";
import { DarkBand } from "@/pages/site/DarkBand";
import { SiteShell } from "@/pages/site/SiteShell";
import { useFrontDoor } from "@/pages/site/useFrontDoor";
import { usePageMeta } from "@/pages/site/usePageMeta";
import { Button } from "@/ui/button";

import { BitsBetween } from "./BitsBetween";
import { HangOut } from "./HangOut";
import { PlanRequestDialog } from "./PlanRequestDialog";
import { Walkthrough } from "./Walkthrough";

const Tools = () => {
  const { t } = useTranslation("landing");
  const { t: tNav } = useTranslation("nav");
  return (
    <section
      className="mx-auto max-w-6xl px-4 py-14 sm:px-8 sm:py-22"
      aria-labelledby="landing-tools-title"
    >
      <div className="mb-7 sm:mx-auto sm:mb-12 sm:max-w-2xl sm:text-center">
        <h2 id="landing-tools-title" className="font-extrabold text-3xl tracking-tight sm:text-5xl">
          {t("tools.title")}
        </h2>
        <p className="mt-3 text-lg text-muted-foreground">{t("tools.description")}</p>
      </div>
      <ul className="grid grid-cols-3 gap-1.5 sm:gap-3">
        {TOOLS.map((tool) => (
          <li
            key={tool}
            className="flex flex-col gap-1.5 rounded-xl border bg-card p-1.5 sm:gap-2.5 sm:rounded-2xl sm:p-3.5"
            data-tool={tool}
          >
            <ToolSketch tool={tool} active />
            <div className="flex items-center gap-2.5 px-0.5">
              <span className="hidden md:block">
                <ToolIconTile tool={tool} active />
              </span>
              <h3 className="font-semibold text-[13px] sm:font-bold sm:text-lg">
                {tNav(toolNavLabelKey(tool))}
              </h3>
            </div>
            <p className="hidden text-muted-foreground text-sm md:block">
              {t(`tools.${toolCamelPlural(tool)}` as ParseKeys<"landing">)}
            </p>
          </li>
        ))}
      </ul>
      <p className="mt-5 text-muted-foreground sm:text-center">{t("tools.note")}</p>
    </section>
  );
};

const Safe = () => {
  const { t } = useTranslation("landing");
  return (
    <section className="bg-amber-50 dark:bg-amber-950/25" aria-labelledby="landing-safe-title">
      <div className="mx-auto grid max-w-6xl items-center gap-4 px-4 py-10 sm:px-8 sm:py-14 md:grid-cols-[1fr_26rem] md:gap-10">
        <div>
          <h2
            id="landing-safe-title"
            className="font-extrabold text-3xl tracking-tight sm:text-4xl"
          >
            {t("safe.title")}
          </h2>
          <p className="mt-2 text-lg text-stone-600 dark:text-stone-300">{t("safe.body")}</p>
        </div>
        <div
          className="flex items-center gap-3 rounded-xl bg-[#0b1224] px-4 py-3 text-slate-200 text-sm"
          aria-hidden="true"
        >
          <Trash2 className="h-4 w-4 shrink-0" />
          <span className="min-w-0 flex-1">
            {t("safe.item")}
            <span className="block text-slate-400 text-xs">{t("safe.deleted")}</span>
          </span>
          <span className="inline-flex items-center gap-1.5 rounded-lg bg-amber-400 px-3 py-1.5 font-bold text-amber-950">
            <Undo2 className="h-3.5 w-3.5" />
            {t("safe.restore")}
          </span>
        </div>
      </div>
    </section>
  );
};

const Closer = () => {
  const { t } = useTranslation("landing");
  const { registrationOpen, sellsPlans, salesPaused, takesPlanRequests } = useFrontDoor();
  return (
    <DarkBand stars aria-labelledby="landing-closer-title">
      <div className="relative mx-auto max-w-6xl px-4 py-14 sm:px-8 sm:py-22 sm:text-center">
        <h2
          id="landing-closer-title"
          className="font-extrabold text-3xl tracking-tight sm:text-5xl"
        >
          {t("closer.title")}
        </h2>
        <p className="mt-3 text-lg text-slate-300 sm:mx-auto sm:max-w-xl">{t("closer.body")}</p>
        {sellsPlans || salesPaused ? (
          <div className="mt-7 flex items-start gap-4 rounded-2xl border border-amber-400/35 bg-amber-400/10 p-4 text-left sm:mx-auto sm:max-w-xl sm:p-5">
            <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-amber-400 text-amber-950">
              <Gift className="h-5 w-5" aria-hidden="true" />
            </span>
            <div>
              <h3 className="font-bold text-lg">
                {t(salesPaused ? "closer.betaTitle" : "closer.freeTitle")}
              </h3>
              <p className="mt-1 text-slate-200">
                {t(salesPaused ? "closer.betaBody" : "closer.freeBody")}
              </p>
              {takesPlanRequests ? <PlanRequestDialog /> : null}
            </div>
          </div>
        ) : null}
        <div className="mt-7 flex flex-col gap-3 sm:flex-row md:justify-center">
          {registrationOpen ? (
            <Button
              size="lg"
              className="h-14 bg-amber-400 px-7 text-amber-950 text-base hover:bg-amber-300"
              asChild
            >
              <Link to="/start">{t("closer.start")}</Link>
            </Button>
          ) : null}
          <Button
            size="lg"
            variant="outline"
            className="h-14 border-white/30 bg-white/5 px-7 text-base text-white hover:bg-white/10 hover:text-white"
            asChild
          >
            <Link to="/download">
              <Download className="h-5 w-5" aria-hidden="true" />
              {t("closer.download")}
            </Link>
          </Button>
        </div>
        <p className="mt-6 flex flex-col gap-2.5 sm:flex-row sm:gap-7 md:justify-center">
          <a
            href={docsUrl("running-a-server/")}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-2 font-semibold text-sky-300 hover:underline"
          >
            <Server className="h-4 w-4" aria-hidden="true" />
            {t("closer.selfHost")}
          </a>
          <a
            href={DOCS_URL}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-2 font-semibold text-sky-300 hover:underline"
          >
            <BookOpen className="h-4 w-4" aria-hidden="true" />
            {t("closer.docs")}
          </a>
        </p>
      </div>
    </DarkBand>
  );
};

export const WelcomePage = () => {
  const { t } = useTranslation("landing");
  const { token, loading } = useAuth();
  const router = useRouter();
  usePageMeta(t("meta.homeTitle"), t("meta.homeDescription"));

  // Somebody already signed in has no business on the front door.
  useEffect(() => {
    if (!loading && token) {
      router.navigate({ to: "/", replace: true });
    }
  }, [token, loading, router]);

  if (loading) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-background">
        <div className="flex flex-col items-center gap-4">
          <LogoIcon className="h-12 w-12 animate-pulse" />
          <p className="text-muted-foreground text-sm uppercase tracking-widest">{t("loading")}</p>
        </div>
      </div>
    );
  }

  if (token) {
    return null;
  }

  return (
    <SiteShell>
      <Walkthrough />
      <Tools />
      <HangOut />
      <BitsBetween />
      <Safe />
      <Closer />
    </SiteShell>
  );
};
