/**
 * What a dashboard's controls are called, and the warning a tile shows for
 * the ones it does not follow.
 */

import type { TFunction } from "i18next";
import { TriangleAlert } from "lucide-react";
import { useTranslation } from "react-i18next";

import { useDashboardControls } from "@/hooks/useDashboardControls";
import { useCanvasData } from "@/hooks/useSqlQuery";
import { type DashboardControl, filterField } from "@/lib/widgets/definition";
import { listFormat } from "@/ui/lib/intl";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/ui/tooltip";

import { fieldLabel } from "./FilterBuilder";

/** A control's name, or with `the` how a sentence names it ("the dates",
 *  "the Assignee filter"). */
export const controlName = (
  control: DashboardControl,
  t: Parameters<typeof fieldLabel>[1],
  the = false
): string =>
  (t as TFunction<"dashboards">)(`controls.${the ? "the" : "name"}.${control.type}`, {
    field: control.type === "filter" ? fieldLabel(filterField(control).field, t) : "",
  });

const NO_IGNORES: readonly string[] = [];

/** A small warning on a tile that does not follow every control above it,
 *  naming those it does not. Nothing off a dashboard, or on one without
 *  controls. */
export function IgnoredControls({ subject, widgetId }: { subject?: string; widgetId: string }) {
  const { t, i18n } = useTranslation("dashboards");
  const controls = useDashboardControls()?.controls ?? [];
  const ignores = useCanvasData(
    subject ?? null,
    (data) => data.widgets[widgetId]?.ignores ?? NO_IGNORES,
    { enabled: controls.length > 0 }
  ).data;
  const ignored = controls.filter((control) => ignores?.includes(control.id));
  if (!ignored.length) return null;
  const text = t("controls.ignores", {
    list: listFormat(i18n.resolvedLanguage ?? i18n.language, { type: "disjunction" }).format(
      ignored.map((control) => controlName(control, t, true))
    ),
  });
  return (
    <TooltipProvider delayDuration={200}>
      <Tooltip>
        <TooltipTrigger asChild>
          <button
            type="button"
            className="mt-0.5 shrink-0 rounded text-amber-600 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring dark:text-amber-400"
            aria-label={text}
            onPointerDown={(event) => event.stopPropagation()}
          >
            <TriangleAlert className="h-3.5 w-3.5" aria-hidden />
          </button>
        </TooltipTrigger>
        <TooltipContent side="top">{text}</TooltipContent>
      </Tooltip>
    </TooltipProvider>
  );
}
