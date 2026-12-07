/**
 * One control's settings: what it starts on, and which column each of the
 * dashboard's query widgets follows it by.
 *
 * The server reads each widget's statement and says what it could follow
 * the control by and what it follows it by now; saving asks it to rewrite
 * every statement whose choice changed, and the dashboard is saved once with
 * all of them and the control.
 */

import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import type {
  DateBucket,
  QueryBuildRequest,
  QueryFollowAnswer,
} from "@/api/generated/initiativeAPI.schemas";
import { followControl } from "@/api/generated/query/query";
import { controlName } from "@/components/tools/dashboards/DashboardControls";
import { fieldLabel } from "@/components/tools/dashboards/FilterBuilder";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useControlFollowing, useFilterKeys } from "@/hooks/useDashboardControls";
import { useFieldCatalog } from "@/hooks/useFieldCatalog";
import { useQueryVocabulary } from "@/hooks/useQueryVocabulary";
import { getErrorMessage } from "@/lib/errorMessage";
import { COMPARE_PRESETS, GRAINS, RANGE_PRESETS } from "@/lib/widgets/controls";
import {
  type DashboardControl,
  type DashboardDefinition,
  type DefinitionWidget,
  filterField,
  withControl,
  withoutControl,
} from "@/lib/widgets/definition";
import { Button } from "@/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/ui/dialog";
import { Field } from "@/ui/field";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";

/** The kinds a Filter's picker draws, with the builder's own value input. */
const PICKED_KINDS = new Set(["member", "project", "tag", "task_type", "select"]);

/** What "doesn't follow" is held as in a choice: a statement follows a
 *  control by a column or by nothing. */
const NOTHING = "";

interface ControlSettingsDialogProps {
  /** The control as it is, or as it starts when `isNew`. */
  control: DashboardControl | null;
  isNew: boolean;
  definition: DashboardDefinition;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSave: (next: DashboardDefinition) => void;
}

export function ControlSettingsDialog(props: ControlSettingsDialogProps) {
  // A fresh form each time it opens on a control.
  return props.control ? (
    <ControlSettingsForm
      key={`${props.control.id}:${props.open}`}
      {...props}
      control={props.control}
    />
  ) : null;
}

function ControlSettingsForm({
  control: initial,
  isNew,
  definition,
  open,
  onOpenChange,
  onSave,
}: ControlSettingsDialogProps & { control: DashboardControl }) {
  const { t } = useTranslation(["dashboards", "common", "errors"]);
  const communityId = useActiveCommunityId();
  const [control, setControl] = useState(initial);
  const [choices, setChoices] = useState<Record<string, string>>({});

  const filterKey = useFilterKeys([control]).get(control.id);
  const word =
    control.type === "date_range"
      ? "dates"
      : control.type === "date_grouping"
        ? "grain"
        : filterKey
          ? `filter:${filterKey}`
          : null;
  // What a statement that stops following the Date grouping is grouped by.
  const unit: DateBucket =
    (definition.controls ?? []).find(
      (held): held is Extract<DashboardControl, { type: "date_grouping" }> =>
        held.type === "date_grouping"
    )?.options.grain ?? "week";

  const widgets = useMemo(
    () =>
      definition.widgets.filter(
        (widget) => widget.binding.source === "query" && widget.binding.sql
      ),
    [definition.widgets]
  );
  const asked = (widget: DefinitionWidget, column?: string | null) => ({
    id: widget.id,
    sql: widget.binding.sql,
    ...(widget.binding.spec ? { spec: widget.binding.spec as QueryBuildRequest } : {}),
    ...(column !== undefined ? { rewrite: true, column } : {}),
  });
  const following = useControlFollowing(
    open && word !== null
      ? { control: word, unit, widgets: widgets.map((widget) => asked(widget)) }
      : null
  );
  const answers = following.data?.widgets ?? {};
  // What each widget starts on: what it follows now, or for a control just
  // added, the date it already rounds by.
  const startsOn = (answer?: QueryFollowAnswer) =>
    answer?.column ?? (isNew && control.type !== "filter" ? answer?.suggested : null) ?? NOTHING;
  const chosen = (widgetId: string) => choices[widgetId] ?? startsOn(answers[widgetId]);

  const [saving, setSaving] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  /** Every statement whose choice changed, rewritten in one request, then
   *  the dashboard with them and the control, saved once. */
  const save = async () => {
    const changed = widgets.filter(
      (widget) =>
        !answers[widget.id]?.error && chosen(widget.id) !== (answers[widget.id]?.column ?? NOTHING)
    );
    let next = definition;
    setSaving(true);
    setFailure(null);
    try {
      if (changed.length && word) {
        const rewritten = await followControl(communityId, {
          control: word,
          unit,
          widgets: changed.map((widget) => asked(widget, chosen(widget.id) || null)),
        });
        const refused = Object.values(rewritten.widgets).find((answer) => answer.error)?.error;
        if (refused) {
          setFailure(t(`errors:${refused}`, { defaultValue: t("controls.saveFailed") }));
          return;
        }
        next = {
          ...next,
          widgets: next.widgets.map((widget) => {
            const answer = rewritten.widgets[widget.id];
            if (!answer?.sql) return widget;
            return {
              ...widget,
              binding: {
                ...widget.binding,
                sql: answer.sql,
                ...(answer.spec ? { spec: answer.spec } : {}),
              },
            };
          }),
        };
      }
      onSave(withControl(next, control));
      onOpenChange(false);
    } catch (error) {
      setFailure(getErrorMessage(error, "dashboards:controls.saveFailed"));
    } finally {
      setSaving(false);
    }
  };

  const name = controlName(control, t);
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>{name}</DialogTitle>
          <DialogDescription>{t(`controls.about.${control.type}`)}</DialogDescription>
        </DialogHeader>

        <div className="space-y-4">
          {control.type === "date_range" ? (
            <div className="grid grid-cols-pair gap-3">
              <Field label={t("controls.startsOn")}>
                <Select
                  value={control.options.range}
                  onValueChange={(range) =>
                    setControl({ ...control, options: { ...control.options, range } })
                  }
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {RANGE_PRESETS.map((key) => (
                      <SelectItem key={key} value={key}>
                        {t(`controls.ranges.${key}`)}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </Field>
              <Field label={t("controls.compare")}>
                <Select
                  value={control.options.compare}
                  onValueChange={(compare) =>
                    setControl({ ...control, options: { ...control.options, compare } })
                  }
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {COMPARE_PRESETS.map((key) => (
                      <SelectItem key={key} value={key}>
                        {t(`controls.comparisons.${key}`)}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </Field>
            </div>
          ) : control.type === "date_grouping" ? (
            <Field label={t("controls.startsOn")}>
              <Select
                value={control.options.grain}
                onValueChange={(grain) =>
                  setControl({ ...control, options: { grain: grain as DateBucket } })
                }
              >
                <SelectTrigger>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {GRAINS.map((grain) => (
                    <SelectItem key={grain} value={grain}>
                      {t(`bucket.${grain}`)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
          ) : isNew ? (
            <FilterFieldChoice
              control={control}
              definition={definition}
              onChange={(next) => {
                setControl({ ...control, options: { field: next } });
                setChoices({});
              }}
            />
          ) : null}

          {word !== null && (
            <section className="space-y-2">
              <h3 className="font-medium text-sm">{t("controls.widgets")}</h3>
              {!widgets.length ? (
                <p className="text-muted-foreground text-sm">{t("controls.noQueryWidgets")}</p>
              ) : (
                <ul className="divide-y rounded-md border">
                  {widgets.map((widget) => (
                    <WidgetFollowRow
                      key={widget.id}
                      widget={widget}
                      answer={answers[widget.id]}
                      loading={following.isLoading}
                      value={chosen(widget.id)}
                      onChange={(column) => setChoices({ ...choices, [widget.id]: column })}
                    />
                  ))}
                </ul>
              )}
            </section>
          )}
          {failure && (
            <p className="text-destructive text-sm" role="alert">
              {failure}
            </p>
          )}
        </div>

        <DialogFooter
          submitLabel={isNew ? t("controls.add") : t("common:save")}
          onSubmit={() => void save()}
          pending={saving}
          disabled={word === null || following.isLoading}
        >
          {!isNew && (
            <Button
              variant="ghost"
              className="text-destructive sm:mr-auto"
              onClick={() => {
                onSave(withoutControl(definition, control.id));
                onOpenChange(false);
              }}
            >
              {t("controls.remove")}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/** A new Filter's field: one a Filter picks, of a kind no other Filter on
 *  the dashboard holds. */
function FilterFieldChoice({
  control,
  definition,
  onChange,
}: {
  control: DashboardControl;
  definition: DashboardDefinition;
  onChange: (field: string) => void;
}) {
  const { t } = useTranslation("dashboards");
  const { datasets } = useQueryVocabulary();
  const { dataset, field } = filterField(control);
  const { fields } = useFieldCatalog(dataset);
  const others = (definition.controls ?? []).filter(
    (held) => held.type === "filter" && held.id !== control.id
  );
  // The kinds the other Filters pick.
  const held = new Set(useFilterKeys(others).values());
  const offered = fields.filter(
    (spec) => spec.filterKey && PICKED_KINDS.has(spec.kind) && !held.has(spec.filterKey)
  );
  return (
    <div className="grid grid-cols-pair gap-3">
      <Field label={t("builder.dataset")}>
        <Select value={dataset} onValueChange={(next) => onChange(`${next}.`)}>
          <SelectTrigger>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {datasets.map((name) => (
              <SelectItem key={name} value={name}>
                {t(`dataset.${name}` as const, { defaultValue: name })}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </Field>
      <Field label={t("controls.filterBy")}>
        <Select value={field} onValueChange={(next) => onChange(`${dataset}.${next}`)}>
          <SelectTrigger>
            <SelectValue placeholder={t("filterBuilder.chooseValue")} />
          </SelectTrigger>
          <SelectContent>
            {offered.map((spec) => (
              <SelectItem key={spec.field} value={spec.field}>
                {fieldLabel(spec.field, t)}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </Field>
    </div>
  );
}

function WidgetFollowRow({
  widget,
  answer,
  loading,
  value,
  onChange,
}: {
  widget: DefinitionWidget;
  answer?: QueryFollowAnswer;
  loading: boolean;
  value: string;
  onChange: (column: string) => void;
}) {
  const { t } = useTranslation(["dashboards", "common", "errors"]);
  const title = widget.title || t("controls.untitled");
  const candidates = answer?.candidates ?? [];
  return (
    <li className="flex flex-wrap items-center justify-between gap-2 px-3 py-2">
      <span className="min-w-0 truncate text-sm">{title}</span>
      {loading ? (
        <span className="text-muted-foreground text-xs">{t("common:loading")}</span>
      ) : answer?.error ? (
        <span className="text-muted-foreground text-xs">
          {t(`errors:${answer.error}`, { defaultValue: t("controls.unreadable") })}
        </span>
      ) : !candidates.length ? (
        <span className="text-muted-foreground text-xs">{t("controls.nothingToFollow")}</span>
      ) : (
        <Select
          value={value || NOTHING_ITEM}
          onValueChange={(next) => onChange(next === NOTHING_ITEM ? NOTHING : next)}
        >
          <SelectTrigger
            className="h-8 w-56"
            aria-label={t("controls.followsBy", { widget: title })}
          >
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={NOTHING_ITEM}>{t("controls.doesNotFollow")}</SelectItem>
            {candidates.map((candidate) => (
              <SelectItem key={candidate.column} value={candidate.column}>
                {t("controls.candidate", {
                  dataset: t(`dataset.${candidate.dataset}` as const, {
                    defaultValue: candidate.dataset,
                  }),
                  field: fieldLabel(candidate.field, t),
                })}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      )}
    </li>
  );
}

/** A select item cannot hold an empty value; this stands for "doesn't
 *  follow" in one. */
const NOTHING_ITEM = "-";
