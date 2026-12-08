/**
 * The row above a dashboard's grid: whose access it runs as, and its
 * controls, in the order they were added. Each changes every widget below
 * it at once, so they sit together and look alike.
 *
 * A reader's picks are theirs alone and held in the address bar; what a pick
 * comes to (which days "Quarter to date" is today) is the canvas answer's to
 * say, so the pickers show the days it reports.
 */

import { useNavigate } from "@tanstack/react-router";
import { parseISO } from "date-fns";
import { Eye, Settings2 } from "lucide-react";
import { useId } from "react";
import { useTranslation } from "react-i18next";

import {
  type ControlPicks,
  type DashboardControlsRead,
  type DashboardRead,
  DashboardViewMode,
  type DateBucket,
  Tool,
} from "@/api/generated/initiativeAPI.schemas";
import { controlName } from "@/components/tools/dashboards/DashboardControls";
import {
  fieldLabel,
  useFilterOptions,
  ValueControl,
} from "@/components/tools/dashboards/FilterBuilder";
import { useSetDashboardViewMode } from "@/hooks/useDashboards";
import { useFieldCatalog } from "@/hooks/useFieldCatalog";
import { useCanvasData } from "@/hooks/useSqlQuery";
import { referenceRef } from "@/lib/smartChips";
import type { ConditionValue } from "@/lib/widgets/conditions";
import {
  COMPARE_PRESETS,
  GRAINS,
  pickedFor,
  RANGE_PRESETS,
  spellDay,
  spellFilter,
} from "@/lib/widgets/controls";
import { type DashboardControl, filterField } from "@/lib/widgets/definition";
import { Button } from "@/ui/button";
import { DateRangeField, type LocalDateRange } from "@/ui/date-range-field";
import { Label } from "@/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";

type Pick = (patch: ControlPicks) => void;

interface DashboardControlsBarProps {
  dashboard: DashboardRead;
  controls: readonly DashboardControl[];
  picks: ControlPicks;
  canEdit: boolean;
  /** Opens a control's settings, for someone who may change them. */
  onSettings: (controlId: string) => void;
}

export function DashboardControlsBar({
  dashboard,
  controls,
  picks,
  canEdit,
  onSettings,
}: DashboardControlsBarProps) {
  const { t } = useTranslation("dashboards");
  const navigate = useNavigate();
  const canvas = useCanvasData(
    referenceRef(Tool.dashboard, dashboard.id),
    (data) => data.controls ?? null,
    { enabled: controls.length > 0 }
  );
  // Each pick is a step back can undo, as a link to it would be.
  const pick: Pick = (patch) =>
    void navigate({ to: ".", search: (old: Record<string, unknown>) => ({ ...old, ...patch }) });

  const initiativeMode = dashboard.view_mode === DashboardViewMode.initiative;
  const setsRunAs = canEdit && dashboard.initiative_id !== null;
  if (!controls.length && !initiativeMode && !setsRunAs) return null;

  return (
    <div className="relative space-y-1">
      <div
        role="toolbar"
        aria-label={t("controls.bar")}
        className="flex flex-wrap items-center gap-2"
      >
        <RunAs dashboard={dashboard} setsRunAs={setsRunAs} />
        {controls.map((control) => (
          <div key={control.id} className="flex items-center gap-0.5">
            {control.type === "date_range" ? (
              <DateRangeControl control={control} answered={canvas.data ?? null} pick={pick} />
            ) : control.type === "date_grouping" ? (
              <DateGroupingControl
                control={control}
                grain={picks.grain ?? canvas.data?.grain ?? control.options.grain}
                pick={pick}
              />
            ) : (
              <FilterControl
                control={control}
                initiativeId={dashboard.initiative_id}
                picks={picks}
                pick={pick}
              />
            )}
            {canEdit && (
              <Button
                type="button"
                variant="ghost"
                size="icon"
                className="h-8 w-8 text-muted-foreground"
                aria-label={t("controls.settingsFor", { control: controlName(control, t) })}
                onClick={() => onSettings(control.id)}
              >
                <Settings2 className="h-4 w-4" />
              </Button>
            )}
          </div>
        ))}
      </div>
      {/* The tiles keep what they drew until the new answer is in: this says
          one is on its way. */}
      {canvas.isPlaceholderData && canvas.isFetching && (
        <div
          role="status"
          aria-label={t("controls.updating")}
          className="h-0.5 w-full animate-pulse rounded bg-primary/60"
        />
      )}
    </div>
  );
}

/** Run as, for an editor who may set it; for everyone else a word that it
 *  is the initiative's numbers they see. */
function RunAs({ dashboard, setsRunAs }: { dashboard: DashboardRead; setsRunAs: boolean }) {
  const { t } = useTranslation("dashboards");
  const setMode = useSetDashboardViewMode(dashboard.id);
  const initiativeMode = dashboard.view_mode === DashboardViewMode.initiative;
  const zone = initiativeMode && (
    <span className="text-muted-foreground text-xs">
      {t("controls.timesIn", { zone: dashboard.time_zone ?? "UTC" })}
    </span>
  );
  if (!setsRunAs) {
    if (!initiativeMode) return null;
    return (
      <p className="inline-flex items-center gap-1.5 text-muted-foreground text-xs">
        <Eye className="h-3.5 w-3.5" aria-hidden />
        {t("viewMode.notice")}
        {zone}
      </p>
    );
  }
  return (
    <div className="flex items-center gap-2">
      <Select
        value={dashboard.view_mode}
        onValueChange={(next) => setMode.mutate(next as DashboardViewMode)}
        disabled={setMode.isPending}
      >
        <SelectTrigger className="h-8 w-auto gap-2" aria-label={t("viewMode.label")}>
          <Eye className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden />
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value={DashboardViewMode.individual}>{t("viewMode.individual")}</SelectItem>
          <SelectItem
            value={DashboardViewMode.initiative}
            disabled={!dashboard.can_run_as_initiative}
          >
            {t("viewMode.initiative")}
          </SelectItem>
        </SelectContent>
      </Select>
      {zone}
    </div>
  );
}

const daysOf = (first?: string | null, last?: string | null): LocalDateRange =>
  first && last ? { from: parseISO(first), until: parseISO(last) } : {};

const spelledDays = ({ from, until }: LocalDateRange) =>
  from && until ? `${spellDay(from)}..${spellDay(until)}` : undefined;

/** Two pickers, as on a shop's analytics: the range, and what it is
 *  compared with. */
function DateRangeControl({
  control,
  answered,
  pick,
}: {
  control: Extract<DashboardControl, { type: "date_range" }>;
  answered: DashboardControlsRead | null;
  pick: Pick;
}) {
  const { t } = useTranslation("dashboards");
  const rangeId = useId();
  const compareId = useId();
  const range = answered?.range ?? control.options.range;
  const compare = answered?.compare ?? control.options.compare;
  const rangePreset = RANGE_PRESETS.find((key) => key === range);
  const comparePreset = COMPARE_PRESETS.find((key) => key === compare);
  return (
    <>
      <Label htmlFor={rangeId} className="sr-only">
        {t("controls.range")}
      </Label>
      <DateRangeField
        id={rangeId}
        required
        value={daysOf(answered?.first, answered?.last)}
        presets={RANGE_PRESETS.map((key) => ({ key, label: t(`controls.ranges.${key}`) }))}
        preset={rangePreset}
        // A named range reads as its name; any other as its days, once the
        // canvas has said what they are.
        label={
          rangePreset ? t(`controls.ranges.${rangePreset}`) : answered?.first ? undefined : range
        }
        onPreset={(key) => pick({ range: key })}
        onChange={(next) => {
          const spelled = spelledDays(next);
          if (spelled) pick({ range: spelled });
        }}
      />
      {answered?.comparable === false ? (
        // Nothing has happened in the days ahead yet, so the server sets
        // them beside nothing.
        <span className="text-muted-foreground text-sm">{t("controls.notCompared")}</span>
      ) : (
        <>
          <Label htmlFor={compareId} className="sr-only">
            {t("controls.compare")}
          </Label>
          <DateRangeField
            id={compareId}
            required
            value={daysOf(answered?.compare_first, answered?.compare_last)}
            presets={COMPARE_PRESETS.map((key) => ({
              key,
              label: t(`controls.comparisons.${key}`),
            }))}
            preset={comparePreset}
            // A comparison reads as the days it came to, which is what tells
            // "the previous period" of one range from another's.
            label={
              compare === "none"
                ? t("controls.comparisons.none")
                : answered?.compare_first
                  ? undefined
                  : comparePreset
                    ? t(`controls.comparisons.${comparePreset}`)
                    : compare
            }
            onPreset={(key) => pick({ compare: key })}
            onChange={(next) => {
              const spelled = spelledDays(next);
              if (spelled) pick({ compare: spelled });
            }}
          />
        </>
      )}
    </>
  );
}

function DateGroupingControl({
  control,
  grain,
  pick,
}: {
  control: DashboardControl;
  grain: DateBucket;
  pick: Pick;
}) {
  const { t } = useTranslation("dashboards");
  return (
    <Select value={grain} onValueChange={(next) => pick({ grain: next as DateBucket })}>
      <SelectTrigger className="h-8 w-auto" aria-label={controlName(control, t)}>
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        {GRAINS.map((unit) => (
          <SelectItem key={unit} value={unit}>
            {t(`bucket.${unit}`)}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

/** The values one Filter picks, with the builder's own input for its field.
 *  Nothing picked is All. */
function FilterControl({
  control,
  initiativeId,
  picks,
  pick,
}: {
  control: DashboardControl;
  initiativeId: number | null;
  picks: ControlPicks;
  pick: Pick;
}) {
  const { t } = useTranslation("dashboards");
  const { dataset, field } = filterField(control);
  const { fields } = useFieldCatalog(dataset);
  const options = useFilterOptions(initiativeId);
  const spec = fields.find((candidate) => candidate.field === field);
  if (!spec?.filterKey) return null;
  const key = spec.filterKey;
  const picked = pickedFor(picks, key);
  const set = (next: ConditionValue) => {
    const values = (Array.isArray(next) ? next : []).filter((value) => value !== "me");
    const others = (picks.filter ?? []).filter((text) => !text.startsWith(`${key}:`));
    const filter = values.length ? [...others, spellFilter(key, values)] : others;
    pick({ filter: filter.length ? filter : undefined });
  };
  return (
    <div className="flex items-center gap-2">
      <span className="shrink-0 text-muted-foreground text-sm">{fieldLabel(field, t)}</span>
      <div className="w-56">
        <ValueControl
          leaf={{
            field,
            op: "in_",
            value: spec.kind === "select" ? picked : picked.map(Number),
          }}
          fields={[{ ...spec, multiple: true }]}
          options={options}
          me={false}
          placeholder={t("controls.all")}
          onChange={set}
        />
      </div>
    </div>
  );
}
