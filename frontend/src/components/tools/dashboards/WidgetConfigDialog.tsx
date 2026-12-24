/**
 * "What does this widget hook up to?" — with the answer visible while you decide.
 *
 * Setting up a binding is *authoring*: it writes the dashboard's own row and
 * takes DAC write, as distinct from a widget interacting with the data it shows,
 * which nothing here can do. Every control below chooses a dataset, an id, or a
 * comparison; none of them can name an address, and what each offers comes from
 * a served catalog, so this dialog can only ever offer what the backend
 * validator would accept.
 *
 * Two changes from the version that shipped first:
 *
 * **It previews.** The right pane runs the real widget over the real data, in
 * the same sandbox and renderer a placed tile uses. A binding that returns
 * nothing now shows that here, while it can still be fixed, rather than after
 * it lands on the canvas.
 *
 * **Its controls are generated from the source registry.** The per-source `if`
 * ladder this file used to be was a second copy of knowledge `sources.ts` now
 * holds, and it was why `conditions` — accepted and stored since dashboards
 * shipped — had no control at all.
 */

import { Sparkles } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { useWriteQueryWithAi } from "@/api/generated/ai/ai";
import {
  BindingSource,
  FileType,
  type QueryBuildRequest,
  type QuerySheetDescription,
  Tool,
  type WidgetCatalog,
} from "@/api/generated/initiativeAPI.schemas";
import {
  type PluginEndpointRead,
  pluginWidgetEntry,
  pluginWidgetSource,
  type QueryablePlugin,
  queryablePlugins,
} from "@/api/pluginData";
import { PluginParamControl } from "@/components/plugins/PluginParamControl";
import { WidgetTile } from "@/components/tools/dashboards/WidgetTile";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useAIEnabled } from "@/hooks/useAIEnabled";
import { useWidgetCatalog } from "@/hooks/useDashboards";
import { useFilesList } from "@/hooks/useFiles";
import { usePluginWidgetCatalog } from "@/hooks/usePluginData";
import { useQueryBuilder } from "@/hooks/useQueryBuilder";
import { useQueryShape } from "@/hooks/useQueryShape";
import { useFieldCatalogs, useQueryVocabulary } from "@/hooks/useQueryVocabulary";
import { useServerForm } from "@/hooks/useServerForm";
import { useWidgetData, type WidgetBinding } from "@/hooks/useWidgetData";
import { useWidgetMeta } from "@/hooks/useWidgetMeta";
import { getErrorMessage } from "@/lib/errorMessage";
import { catalogEntry, isPluginWidgetType, type PlacedWidget } from "@/lib/widgets/definition";
import { withParamAnswer } from "@/lib/widgets/pluginParams";
import { canDraw, resolveMapping } from "@/lib/widgets/shape";
import { shapeFor } from "@/lib/widgets/shapes";
import { paramsFor } from "@/lib/widgets/sources";
import { Button } from "@/ui/button";
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/ui/dialog";
import { Field } from "@/ui/field";
import { Input } from "@/ui/input";
import { Label } from "@/ui/label";
import { localized } from "@/ui/lib/localized";
import { useDebouncedValue } from "@/ui/lib/useDebouncedValue";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";
import { Switch } from "@/ui/switch";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/ui/tabs";

import { QueryBuilder } from "./QueryBuilder";
import { SqlEditor } from "./SqlEditor";
import { SummaryThingField } from "./SummaryThingField";
import { WrittenValuesField } from "./WrittenValuesField";

export interface WidgetConfigDialogProps {
  widget: PlacedWidget | null;
  catalog: WidgetCatalog | undefined;
  /** The initiative of what the widget sits on. Every picker below offers
   *  this initiative's content and nothing else, so its bindings cannot reach
   *  outside it. `null` for a dashboard of the whole community, which reads
   *  every initiative its viewer reaches. */
  initiativeId: number | null;
  /** What the widget sits on, as a reference (`dashboard:7`, `file:12`), so
   *  the preview resolves exactly as the placed tile will. */
  subject?: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSave: (patch: Partial<PlacedWidget>) => void;
}

export function WidgetConfigDialog({
  widget,
  catalog,
  initiativeId,
  subject,
  open,
  onOpenChange,
  onSave,
}: WidgetConfigDialogProps) {
  const { t, i18n } = useTranslation(["dashboards", "common"]);
  const { meta } = useWidgetMeta(widget?.type ?? "");

  // Filled in from the widget each time the dialog opens, so a cancelled edit
  // leaves nothing behind — and a refetch part-way through one does not either.
  const form = useServerForm(
    widget,
    (loaded) => ({
      title: loaded?.title ?? "",
      binding: loaded?.binding ?? ({ source: "query" } as WidgetBinding),
      options: loaded?.options ?? ({} as Record<string, string>),
    }),
    [open, widget?.id],
    (a, b) => JSON.stringify(a) === JSON.stringify(b)
  );
  const { title, binding, options } = form.values;
  const setTitle = (next: string) => form.set({ title: next });
  // Both take an updater as well as a value, the way the state they replaced
  // did — several handlers here change one key of the object they read.
  const setBinding = (next: WidgetBinding | ((current: WidgetBinding) => WidgetBinding)) =>
    form.set((previous) => ({
      binding: typeof next === "function" ? next(previous.binding) : next,
    }));
  const setOptions = (
    next: Record<string, string> | ((current: Record<string, string>) => Record<string, string>)
  ) =>
    form.set((previous) => ({
      options: typeof next === "function" ? next(previous.options) : next,
    }));

  /**
   * Which source a widget binds is decided by its type, with one choice: a
   * widget drawing a number has it queried, or written in by hand.
   *
   * An installed plug-in's widget, a namespaced `plugin:<uid>:<widget>` type,
   * binds `plugin` — that is what the namespaced type means — and resolves its
   * install and its reads from that install's pinned definition, not from the
   * built-in catalog. Every other built-in widget binds `query`, and reads a
   * plug-in's data through a statement that calls `plugin()`.
   */
  const isPlugin = isPluginWidgetType(widget?.type ?? "");
  // A plug-in widget's install, and the installs a statement may read.
  const pluginCatalog = usePluginWidgetCatalog(open);
  const plugin = useMemo(
    () => pluginWidgetEntry(pluginCatalog.data, widget?.type ?? ""),
    [pluginCatalog.data, widget?.type]
  );
  const queryable = useMemo(() => queryablePlugins(pluginCatalog.data), [pluginCatalog.data]);

  const entry = catalogEntry(catalog, widget?.type ?? "");
  const source = binding.source;

  /**
   * Which of the plug-in's reads this widget may be pointed at.
   *
   * A widget names the endpoints it draws, and those are the ones offered. One
   * that names none is offered every read the plug-in has — a publisher who did not
   * narrow it has not said it should be narrowed here.
   */
  const pluginEndpoints = useMemo((): PluginEndpointRead[] => {
    const all = plugin?.entry.endpoints ?? [];
    const named = plugin?.widget?.endpoints ?? [];
    if (!named.length) return all;
    return all.filter((candidate) => named.includes(candidate.id));
  }, [plugin]);

  const pluginEndpoint = pluginEndpoints.find((candidate) => candidate.id === binding.endpoint_id);
  const pluginParams = (binding.params ?? {}) as Record<string, unknown>;

  const params = paramsFor(source);

  // The initiative's spreadsheets, which a statement may read a range of.
  // Fetched only while a statement is being written.
  const files = useFilesList(
    { file_type: FileType.sheet, initiative_id: initiativeId },
    { enabled: open && source === "query" }
  );
  const spreadsheets = useMemo(
    () => (files.data?.items ?? []).map((file) => ({ id: file.id, name: file.name })),
    [files.data]
  );

  // A binding for a plug-in widget names its install. Filled in from the type
  // rather than typed: `plugin:<uid>:<widget>` already carries the uid, and a
  // definition whose binding disagrees with its type is one the server refuses.
  const setForm = form.set;
  useEffect(() => {
    if (!open || !plugin) return;
    setForm(({ binding }) => ({
      binding:
        binding.source === "plugin" && binding.plugin_uid === plugin.entry.plugin_uid
          ? binding
          : { ...binding, source: "plugin", plugin_uid: plugin.entry.plugin_uid },
    }));
  }, [open, plugin, setForm]);

  const setBindingValue = (patch: Partial<WidgetBinding>) =>
    setBinding((current) => ({ ...current, ...patch }));

  /**
   * One of the plug-in endpoint's own parameters.
   *
   * An emptied field is *removed* rather than sent as `""`, because a parameter
   * absent and a parameter answered with nothing are different things to the
   * plug-in — and an empty list is the same "nothing" as an empty string.
   *
   * Changing one clears whatever was chosen *from* it. A menu filled through
   * `needs` was filled for the sibling's old value — an aisle belongs to the
   * shop that was chosen when it was picked — so leaving it behind is how a
   * binding ends up naming an aisle of a shop it no longer reads. Cleared to a
   * fixpoint, because a dependent can itself have dependents.
   */
  const setPluginParam = (key: string, value: unknown) =>
    setBinding((current) => {
      const next = withParamAnswer(
        pluginEndpoint?.params ?? [],
        (current.params ?? {}) as Record<string, unknown>,
        key,
        value
      );
      return { ...current, params: Object.keys(next).length ? next : undefined };
    });

  /** Pointing a widget at a different read drops the old one's answers: they
   *  were that endpoint's parameters, and they are not this one's. */
  const setPluginEndpoint = (endpointId: string) =>
    setBinding((current) => ({
      ...current,
      endpoint_id: endpointId,
      params: undefined,
      dates: undefined,
    }));

  /**
   * Whether the tile takes its days from the dashboard's Date range, and which
   * two of the read's `date` parameters the first and last day fill. Offered
   * on a dashboard, and kept where it was saved so it can be undone. The two
   * it fills are asked nothing here.
   */
  const onDashboard = Boolean(subject?.startsWith(`${Tool.dashboard}:`));
  const dateParams = (pluginEndpoint?.params ?? []).filter(
    (param) => param.type === "date" && !param.list
  );
  const offersDates = dateParams.length >= 2 && (onDashboard || Boolean(binding.dates));
  const setDates = (dates: { first: string; last: string } | null) =>
    setBinding((current) => {
      const kept = { ...((current.params ?? {}) as Record<string, unknown>) };
      if (dates) {
        delete kept[dates.first];
        delete kept[dates.last];
      }
      return {
        ...current,
        dates: dates ?? undefined,
        params: Object.keys(kept).length ? kept : undefined,
      };
    });
  // The two ends fill two parameters: giving one the other's swaps them.
  const setDatesEnd = (end: "first" | "last", key: string) => {
    if (!binding.dates) return;
    const { first, last } = binding.dates;
    setDates(
      end === "first"
        ? { first: key, last: last === key ? first : last }
        : { first: first === key ? last : first, last: key }
    );
  };

  /**
   * A plug-in binding without a read is one the server refuses.
   *
   * `endpoint_id` is required where a dashboard definition is normalized, so
   * saving a freshly added plug-in widget that has not been pointed at anything
   * comes back a 422 — after the dialog has already closed, which is the worst
   * place to find out. The control that fills it is right there, so the answer
   * is to not offer the save rather than to explain the failure afterwards.
   */
  const incomplete = isPlugin && (!binding.endpoint_id || !binding.plugin_uid);

  /**
   * The same, for a statement the server would refuse.
   *
   * A statement is checked where a definition is normalized, so saving a
   * refused one takes the whole dashboard with it: the update comes back a 422
   * and nothing on the canvas saves until the widget is opened again and
   * fixed. The reason is already beside the box that produced it, so again —
   * do not offer the save rather than explain the failure afterwards.
   *
   * `checking` is not a refusal, but it is not an answer either, and what it
   * covers is the few hundred milliseconds after the last keystroke.
   */
  const [queryStatus, setQueryStatus] = useState<QueryStatus>("ok");
  const unsaveable = incomplete || (source === "query" && queryStatus !== "ok");

  const save = () => {
    if (unsaveable) return;
    // Switching between queried and written in keeps both on the form, so
    // switching back loses nothing; only the chosen one is saved.
    const { values, ...queried } = binding;
    const written = source === BindingSource.values;
    onSave({
      title: title.trim() || undefined,
      binding: written ? { source, values: values ?? [] } : queried,
      options: Object.keys(options).length ? options : undefined,
      // Its columns are always a day and a value, which inference fills.
      ...(written ? { mapping: undefined } : {}),
    });
    onOpenChange(false);
  };

  if (!widget) return null;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle>{t("dashboards:config.title")}</DialogTitle>
          <DialogDescription>
            {localized(meta?.description, i18n.language) ?? t("dashboards:config.description")}
          </DialogDescription>
        </DialogHeader>

        <DialogBody className="grid gap-6 md:grid-cols-[1fr_18rem]">
          <div className="space-y-5">
            <Field label={t("dashboards:config.widgetTitle")}>
              <Input
                value={title}
                onChange={(event) => setTitle(event.target.value)}
                placeholder={t("dashboards:config.widgetTitlePlaceholder")}
              />
            </Field>

            <section className="space-y-2">
              <h3 className="font-medium text-sm">{t("dashboards:config.sectionBinding")}</h3>
            </section>

            {entry?.sources.includes(BindingSource.values) && (
              <Field label={t("dashboards:written.source")}>
                <Select
                  value={source}
                  onValueChange={(next) => setBindingValue({ source: next as BindingSource })}
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value={BindingSource.query}>
                      {t("dashboards:written.queried")}
                    </SelectItem>
                    <SelectItem value={BindingSource.values}>
                      {t("dashboards:written.writtenIn")}
                    </SelectItem>
                  </SelectContent>
                </Select>
              </Field>
            )}

            {/* A plug-in widget's own controls replace these. The registry's two
                slots for it are `plugin_uid` and `endpoint_id`, and neither is a
                thing to type: one comes from the widget's type, the other is a
                choice among the reads the plug-in declares. */}
            {(isPlugin ? [] : params).map((param) =>
              param.kind === "values" ? (
                <WrittenValuesField
                  key={param.key as string}
                  binding={binding}
                  onChange={setBindingValue}
                />
              ) : param.kind === "item" ? (
                <SummaryThingField
                  key={param.key as string}
                  binding={binding}
                  initiativeId={initiativeId}
                  kinds={entry?.kinds ?? []}
                  onChange={setBindingValue}
                />
              ) : (
                <QueryParam
                  key={param.key as string}
                  widgetType={widget.type}
                  binding={binding}
                  initiativeId={initiativeId}
                  spreadsheets={spreadsheets}
                  plugins={queryable}
                  onChange={setBindingValue}
                  onStatus={setQueryStatus}
                  paramKey={param.key}
                  // A document or a spreadsheet has no controls to follow.
                  dashboardControls={onDashboard}
                />
              )
            )}

            {isPlugin && (
              <section className="space-y-4">
                <Field
                  label={t("dashboards:config.pluginEndpoint")}
                  hint={
                    !pluginCatalog.isLoading && !plugin && t("dashboards:config.pluginNotInstalled")
                  }
                >
                  <Select value={binding.endpoint_id ?? ""} onValueChange={setPluginEndpoint}>
                    <SelectTrigger>
                      <SelectValue placeholder={t("dashboards:config.pluginEndpointPlaceholder")} />
                    </SelectTrigger>
                    <SelectContent>
                      {pluginEndpoints.map((candidate) => (
                        <SelectItem key={candidate.id} value={candidate.id}>
                          {candidate.id}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </Field>

                {/* The endpoint's own parameters. Which values each permits is
                    the plug-in's to answer — a repository, a label, a board are all
                    facts about one install — so a control that offers a menu
                    gets it from the plug-in rather than from anything written down
                    here. */}
                {offersDates && (
                  <div className="space-y-3">
                    <div className="flex items-center justify-between gap-4">
                      <div className="space-y-1">
                        <Label htmlFor="widget-follow-dates">
                          {t("dashboards:config.followDates")}
                        </Label>
                        <p className="text-muted-foreground text-xs">
                          {t("dashboards:config.followDatesHint")}
                        </p>
                      </div>
                      <Switch
                        id="widget-follow-dates"
                        checked={Boolean(binding.dates)}
                        onCheckedChange={(checked) =>
                          setDates(
                            checked ? { first: dateParams[0].key, last: dateParams[1].key } : null
                          )
                        }
                      />
                    </div>
                    {binding.dates && (
                      <div className="grid grid-cols-pair gap-3">
                        {(["first", "last"] as const).map((end) => (
                          <Field
                            key={end}
                            label={
                              end === "first"
                                ? t("dashboards:config.datesFirst")
                                : t("dashboards:config.datesLast")
                            }
                          >
                            <Select
                              value={binding.dates?.[end] ?? ""}
                              onValueChange={(key) => setDatesEnd(end, key)}
                            >
                              <SelectTrigger>
                                <SelectValue />
                              </SelectTrigger>
                              <SelectContent>
                                {dateParams.map((param) => (
                                  <SelectItem key={param.key} value={param.key}>
                                    {localized(param.label, i18n.language) ?? param.key}
                                  </SelectItem>
                                ))}
                              </SelectContent>
                            </Select>
                          </Field>
                        ))}
                      </div>
                    )}
                  </div>
                )}

                {(pluginEndpoint?.params ?? [])
                  .filter(
                    (param) =>
                      param.key !== binding.dates?.first && param.key !== binding.dates?.last
                  )
                  .map((param) => (
                    <PluginParamControl
                      key={param.key}
                      param={param}
                      pluginId={plugin?.entry.plugin_id}
                      endpointId={pluginEndpoint?.id}
                      initiativeId={initiativeId}
                      values={pluginParams}
                      open={open}
                      onChange={setPluginParam}
                    />
                  ))}
              </section>
            )}

            {(entry?.options ?? []).length > 0 && (
              <section className="space-y-3">
                <h3 className="font-medium text-sm">{t("dashboards:config.sectionDisplay")}</h3>
                {/* Labelled by the widget itself, so an installed listing names
                    its own options without a locale edit here. */}
                {(entry?.options ?? []).map((option) => (
                  <Field
                    key={option.key}
                    label={
                      localized(meta?.options?.[option.key]?.label, i18n.language) ?? option.key
                    }
                  >
                    {option.kind === "number" || option.kind === "date" ? (
                      // A value of its own, such as a target or its day. Empty
                      // means the widget draws without one.
                      <Input
                        type={option.kind}
                        value={options[option.key] ?? ""}
                        onChange={(event) => {
                          const next = event.target.value;
                          setOptions((current) => {
                            const { [option.key]: _previous, ...rest } = current;
                            return next ? { ...rest, [option.key]: next } : rest;
                          });
                        }}
                      />
                    ) : (
                      <Select
                        value={options[option.key] ?? option.default}
                        onValueChange={(next) =>
                          setOptions((current) => ({ ...current, [option.key]: next }))
                        }
                      >
                        <SelectTrigger>
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          {option.values.map((value) => (
                            <SelectItem key={value} value={value}>
                              {localized(
                                meta?.options?.[option.key]?.values?.[value],
                                i18n.language
                              ) ?? value}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    )}
                  </Field>
                ))}
              </section>
            )}
          </div>

          <BindingPreview
            widget={widget}
            binding={binding}
            options={options}
            initiativeId={initiativeId}
            subject={subject}
            moduleSource={
              isPlugin ? pluginWidgetSource(pluginCatalog.data, widget.type) : undefined
            }
          />
        </DialogBody>

        <DialogFooter submitLabel={t("common:save")} onSubmit={save} disabled={unsaveable} />
      </DialogContent>
    </Dialog>
  );
}

/**
 * The widget, running against what the controls currently say.
 *
 * The viewer's own data through the viewer's own session — the preview is not a
 * privileged read, and someone configuring a widget sees exactly what they
 * would see with it placed. A plug-in widget's preview is read for what it sits
 * on, once that has saved it.
 */
function BindingPreview({
  widget,
  binding,
  options,
  initiativeId,
  subject,
  moduleSource,
}: {
  widget: PlacedWidget;
  binding: WidgetBinding;
  options: Record<string, string>;
  initiativeId: number | null;
  subject?: string;
  moduleSource?: string;
}) {
  const { t } = useTranslation("dashboards");
  const live = useWidgetData(binding, initiativeId, subject);

  // Which columns fill the widget's slots. Resolved here for the same reason
  // the canvas resolves it there — a widget is handed ordinals, never column
  // names, and works out neither its own declared shape nor the author's
  // corrections. Without this every slot reads as unfilled and a widget that
  // draws numbers says it was given none, which is the opposite of what this
  // pane promises.
  const catalogQuery = useWidgetCatalog();
  const shape = shapeFor(widget.type, catalogQuery.data);
  const data = live.data;
  const rows = data.source === "rows";
  // A number written in saves without the mapping, so it previews without it.
  const mapping = binding.source === "values" ? undefined : widget.mapping;
  const slots = rows ? resolveMapping(data.columns, shape, mapping) : undefined;
  // A statement that does not return the shape this widget draws falls back to
  // the table, exactly as the placed tile does — the pane says it draws what
  // the tile will draw, so the two cannot differ on this either.
  const drawable = !rows || canDraw(data.columns, shape, mapping);

  return (
    <aside className="space-y-2">
      <h3 className="font-medium text-sm">{t("config.preview")}</h3>
      <div className="h-56 overflow-hidden rounded-lg border bg-card p-2">
        <WidgetTile
          type={widget.type}
          data={data}
          config={options}
          slots={slots}
          source={moduleSource}
          view={drawable ? "scene" : "table"}
          isLoading={live.isLoading}
          errorCode={live.errorCode}
          chromeless
        />
      </div>
      <p className="text-muted-foreground text-xs">{t("config.previewHint")}</p>
    </aside>
  );
}

/**
 * How a widget is pointed at data: by clicking, or by writing it.
 *
 * Two tabs over one statement, and which of them is *authoritative* is the
 * whole design. **Build** is the surface: somebody who does not write SQL has
 * to be able to build a dashboard, so what they choose is a description and the
 * server writes the statement from it — which is also what guarantees the
 * statement is one the surface will run. **SQL** is the escape: what the
 * builder cannot describe, somebody can still write.
 *
 * The moment a statement is edited by hand the description behind it stops
 * being true of it, so it is dropped and the text is what is stored. That is
 * one-way by nature — a statement carries no record of the clicking it did not
 * come from — so it happens on the first edit rather than on opening the tab,
 * and going back to the builder says what it will cost.
 *
 * Not every statement has a description behind it to begin with. The ones a
 * listing ships and the ones the cutover wrote were never clicked, so they open
 * on SQL: reading a widget's configuration must never rewrite it.
 *
 * Nothing here decides whether a statement is allowed. The server reads it the
 * way it will read it for real (`/query/describe`) and answers with the columns
 * or with the word that has to change; what is shown below the box is that
 * answer.
 */

/** Where a widget starts when nothing has been chosen yet: how many rows there
 *  are. It is the smallest query that draws something, so a new widget is
 *  never empty while its author decides what they wanted. */
const NEW_QUERY: QueryBuildRequest = {
  dataset: "tasks",
  columns: [{ field: "*", aggregate: "count", alias: "count" }],
  where: [],
  group_by: [],
};

/** Whether a widget's statement is one the server would accept. A binding with
 *  no statement at all is `ok`: that is the state a widget is in before anybody
 *  points it anywhere, and it stores fine. */
type QueryStatus = "ok" | "checking" | "refused";

function QueryParam({
  widgetType,
  binding,
  initiativeId,
  spreadsheets,
  plugins,
  paramKey,
  onChange,
  onStatus,
  dashboardControls,
}: {
  widgetType: string;
  binding: WidgetBinding;
  initiativeId: number | null;
  spreadsheets: readonly { id: number; name: string }[];
  plugins: readonly QueryablePlugin[];
  paramKey: keyof WidgetBinding;
  onChange: (patch: Partial<WidgetBinding>) => void;
  onStatus: (status: QueryStatus) => void;
  dashboardControls: boolean;
}) {
  const { t } = useTranslation(["dashboards", "common"]);
  const { isEnabled: aiEnabled } = useAIEnabled(initiativeId);
  const stored = (binding[paramKey] as string | undefined) ?? "";
  // `undefined` means the builder is not driving this binding: either somebody
  // has written the statement themselves, or it arrived without a description.
  const [spec, setSpec] = useState<QueryBuildRequest | undefined>(() => {
    const described = binding.spec as QueryBuildRequest | undefined;
    if (described) return { ...described, initiative_id: initiativeId };
    return stored ? undefined : { ...NEW_QUERY, initiative_id: initiativeId };
  });
  const [tab, setTab] = useState<"build" | "sql">(spec ? "build" : "sql");
  const built = useQueryBuilder(spec ?? null);

  // What the server calls each column. The names follow from the columns
  // alone, so they are kept, by the columns they were given for, while the
  // filters, the sort or a group condition change, and through a build that
  // failed on a value somebody is still typing.
  const [named, setNamed] = useState<{ columns: string; names: string[] } | null>(null);
  useEffect(() => {
    if (spec && built.data && !built.isPlaceholderData) {
      setNamed({ columns: JSON.stringify(spec.columns), names: built.data.names ?? [] });
    }
  }, [spec, built.data, built.isPlaceholderData]);
  const names = spec && named?.columns === JSON.stringify(spec.columns) ? named.names : undefined;

  // The statement and the description are stored together: the description is
  // what reopens the builder on what somebody built, rather than leaving them
  // to read back their own SQL.
  useEffect(() => {
    if (!spec) return;
    if (built.data?.sql && built.data.sql !== binding[paramKey]) {
      onChange({ [paramKey]: built.data.sql, spec } as Partial<WidgetBinding>);
    }
  }, [built.data?.sql, binding, paramKey, onChange, spec]);

  // What the SQL tab shows: the builder's statement while it is driving, and
  // the stored one once it is not.
  const statement = (spec ? built.data?.sql : undefined) ?? stored;

  // A statement the server wrote is one it will run, so only a hand-written
  // one is checked — and on a pause, because a half-typed name is not a
  // question worth asking. The answer describes what is in the box only once
  // the pause has caught up and the query has stopped holding the previous
  // statement's columns.
  const settled = useDebouncedValue(statement, 400);
  const shape = useQueryShape(spec ? null : statement, initiativeId ?? undefined);
  const checking =
    !spec &&
    Boolean(statement.trim()) &&
    (settled !== statement || shape.isFetching || shape.isPlaceholderData);

  const status: QueryStatus = spec
    ? built.isError
      ? "refused"
      : built.isFetching
        ? "checking"
        : "ok"
    : !statement.trim()
      ? "ok"
      : checking
        ? "checking"
        : shape.isError
          ? "refused"
          : "ok";

  useEffect(() => {
    onStatus(status);
  }, [status, onStatus]);

  // The ranges and plug-in endpoints the statement read, as the server last
  // described them.
  const described = spec ? built.data : shape.data;
  const reads = useMemo(
    () => [...(described?.sheets ?? []), ...(described?.plugins ?? [])],
    [described]
  );

  /** An edit by hand. The description stops being true of the statement the
   *  moment it is one somebody typed, so it goes. */
  const write = (next: string) => {
    setSpec(undefined);
    onChange({ [paramKey]: next, spec: undefined } as Partial<WidgetBinding>);
  };

  return (
    <Tabs value={tab} onValueChange={(next) => setTab(next as "build" | "sql")}>
      {aiEnabled && (
        <QueryAssistant
          statement={statement}
          widgetType={widgetType}
          initiativeId={initiativeId}
          onWritten={(sql) => {
            write(sql);
            setTab("sql");
          }}
        />
      )}
      <TabsList>
        <TabsTrigger value="build">{t("dashboards:builder.tabBuild")}</TabsTrigger>
        <TabsTrigger value="sql">{t("dashboards:builder.tabSql")}</TabsTrigger>
      </TabsList>

      <TabsContent value="build" className="space-y-3">
        {spec ? (
          <QueryBuilder
            spec={spec}
            onChange={setSpec}
            initiativeId={initiativeId}
            spreadsheets={spreadsheets}
            plugins={plugins}
            // Only the answer for this description: an earlier one's range or
            // endpoint would offer another one's columns.
            sheet={built.isPlaceholderData ? undefined : built.data?.sheets?.[0]}
            plugin={built.isPlaceholderData ? undefined : built.data?.plugins?.[0]}
            names={names}
            dashboardControls={dashboardControls}
          />
        ) : (
          <div className="space-y-2 rounded-lg border border-dashed p-3">
            <p className="text-muted-foreground text-xs">{t("dashboards:builder.notBuilt")}</p>
            <Button
              size="sm"
              variant="outline"
              onClick={() => setSpec({ ...NEW_QUERY, initiative_id: initiativeId })}
            >
              {t("dashboards:builder.buildNew")}
            </Button>
          </div>
        )}
        {built.isError && (
          <p className="text-destructive text-xs">{t("dashboards:builder.refused")}</p>
        )}
      </TabsContent>

      <TabsContent value="sql" className="space-y-1.5">
        <StatementEditor
          statement={statement}
          onWrite={write}
          checking={checking}
          columns={checking || shape.isError ? undefined : shape.data?.columns}
          error={checking ? undefined : shape.error}
          spreadsheets={spreadsheets}
          plugins={plugins}
          reads={reads}
        />
      </TabsContent>
    </Tabs>
  );
}

/**
 * Asking for the statement in plain words.
 *
 * The server writes it from the community's datasets and the widget's shape,
 * and checks it before handing it over. It lands in the SQL tab as a statement
 * written by hand, where the usual check says what it returns, or what to
 * change when no attempt passed. The statement already in the box goes with
 * the request, so a second ask changes it rather than starting over, and an
 * answer to a statement somebody has edited since is not used.
 */
function QueryAssistant({
  statement,
  widgetType,
  initiativeId,
  onWritten,
}: {
  statement: string;
  widgetType: string;
  initiativeId: number | null;
  onWritten: (sql: string) => void;
}) {
  const { t } = useTranslation("dashboards");
  const communityId = useActiveCommunityId();
  const [request, setRequest] = useState("");
  const [overtaken, setOvertaken] = useState(false);
  const ask = useWriteQueryWithAi();
  // The statement as it is now, for an answer that arrives after an edit.
  const current = useRef(statement);
  useEffect(() => {
    current.current = statement;
  }, [statement]);

  const submit = () => {
    if (!request.trim() || ask.isPending) return;
    const sent = statement;
    setOvertaken(false);
    ask.mutate(
      {
        communityId,
        data: { request, sql: sent, widget_type: widgetType, initiative_id: initiativeId },
      },
      {
        onSuccess: (answer) => {
          if (current.current !== sent) {
            setOvertaken(true);
            return;
          }
          onWritten(answer.sql);
        },
      }
    );
  };

  return (
    <div className="mb-3 space-y-1.5">
      <div className="flex gap-2">
        <Input
          value={request}
          onChange={(event) => setRequest(event.target.value)}
          onKeyDown={(event) => {
            if (event.key !== "Enter") return;
            event.preventDefault();
            submit();
          }}
          maxLength={2000}
          aria-label={t("builder.aiLabel")}
          placeholder={t("builder.aiPlaceholder")}
        />
        <Button
          type="button"
          variant="outline"
          onClick={submit}
          pending={ask.isPending}
          disabled={!request.trim()}
        >
          <Sparkles className="h-4 w-4" aria-hidden="true" />
          {t("builder.aiWrite")}
        </Button>
      </div>
      {ask.isError && (
        <p className="text-destructive text-xs">
          {getErrorMessage(ask.error, "dashboards:builder.aiFailed")}
        </p>
      )}
      {overtaken && <p className="text-muted-foreground text-xs">{t("builder.aiOvertaken")}</p>}
    </div>
  );
}

/**
 * The statement, and what the server says it would return.
 *
 * What it shows about the answer is decided above, because the same answer
 * decides whether the dialog may be saved — so this is handed a settled result
 * rather than one that may still be describing the statement before this one.
 */
function StatementEditor({
  statement,
  onWrite,
  checking,
  columns,
  error,
  spreadsheets,
  plugins,
  reads,
}: {
  statement: string;
  onWrite: (next: string) => void;
  checking: boolean;
  columns?: { name: string }[];
  error?: unknown;
  spreadsheets: readonly { name: string }[];
  /** The installs a `plugin()` call may name. */
  plugins: readonly QueryablePlugin[];
  /** The ranges and plug-in endpoints the statement read when it was last
   *  checked, by the name each is read under. */
  reads: readonly Pick<QuerySheetDescription, "alias" | "fields">[];
}) {
  const { t } = useTranslation(["dashboards", "common"]);
  const { datasets, functions, tokens } = useQueryVocabulary();
  const fields = useFieldCatalogs(datasets);
  const ranges = useMemo(
    () => reads.map((read) => ({ dataset: read.alias, fields: read.fields })),
    [reads]
  );

  return (
    <>
      <SqlEditor
        id="widget-sql"
        value={statement}
        onChange={onWrite}
        datasets={datasets}
        functions={functions}
        fields={fields}
        tokens={tokens}
        ranges={ranges}
        spreadsheets={spreadsheets.map((file) => file.name)}
        plugins={plugins}
        aria-describedby="widget-sql-answer"
      />
      <p id="widget-sql-answer" className="text-xs">
        {checking ? (
          <span className="text-muted-foreground">{t("dashboards:builder.checking")}</span>
        ) : error ? (
          <span className="text-destructive">
            {getErrorMessage(error, "dashboards:builder.refused")}
          </span>
        ) : columns ? (
          <span className="text-muted-foreground">
            {t("dashboards:builder.returns", {
              columns: columns.map((column) => column.name).join(", "),
            })}
          </span>
        ) : (
          <span className="text-muted-foreground">{t("dashboards:config.sqlHelp")}</span>
        )}
      </p>
    </>
  );
}
