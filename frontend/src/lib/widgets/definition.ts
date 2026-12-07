/**
 * Reading and editing a dashboard definition, client-side.
 *
 * The backend's `dashboard_definition.py` is the authority: it normalizes and
 * validates every write, and its `WIDGET_SPECS` decides which widget types and
 * binding sources exist. Nothing here re-implements that. What this does is the
 * part only the client needs — describe the stored JSON in TypeScript, and edit
 * it as immutable values so the canvas can compute a change, save it, and let
 * the server's normalization come back as the truth.
 */

import type {
  DateBucket,
  WidgetCatalog,
  WidgetCatalogEntry,
} from "@/api/generated/initiativeAPI.schemas";
import type { WidgetBinding } from "@/hooks/useWidgetData";

export const DEFINITION_SCHEMA_VERSION = 1;
/** Mirrors MAX_WIDGETS in the backend validator, which counts a dashboard's
 *  controls with its widgets; the canvas stops offering "add widget" here
 *  rather than letting a save 422. */
export const MAX_WIDGETS = 50;
export const GRID_COLUMNS = 12;

export interface WidgetGrid {
  x: number;
  y: number;
  w: number;
  h: number;
}

/** Top to bottom, then left to right: the order a narrow canvas stacks widgets in. */
export const readingOrder = <W extends { grid: WidgetGrid }>(widgets: readonly W[]): W[] =>
  [...widgets].sort((a, b) => a.grid.y - b.grid.y || a.grid.x - b.grid.x);

export interface DefinitionWidget extends PlacedWidget {
  grid: WidgetGrid;
}

/** A widget wherever it sits: on a dashboard, where it also has a `grid`
 *  place, or in a document or a spreadsheet, which say where it is. */
export interface PlacedWidget {
  id: string;
  type: string;
  binding: WidgetBinding;
  title?: string;
  preset?: string;
  options?: Record<string, string>;
  /** Which of the statement's columns fill this widget's slots, by column
   *  ordinal. Absent means every slot is inferred from the described types;
   *  present means the author corrected one, and their answer wins. */
  mapping?: Record<string, number[]>;
}

/**
 * One of a dashboard's controls: a widget with no place on the grid, drawn by
 * the app above it, whose value every widget that follows it reads. The server
 * holds one of each type and one Filter of each kind.
 */
export type DashboardControl =
  | { id: string; type: "date_range"; options: { range: string; compare: string } }
  | { id: string; type: "filter"; options: { field: string } }
  | { id: string; type: "date_grouping"; options: { grain: DateBucket } };

export type DashboardControlType = DashboardControl["type"];

/** The dataset and field a Filter picks by, as its settings store them
 *  (`tasks.assignee_id`); empty for any other control. */
export const filterField = (control: DashboardControl): { dataset: string; field: string } => {
  if (control.type !== "filter") return { dataset: "", field: "" };
  const [dataset = "", field = ""] = control.options.field.split(".", 2);
  return { dataset, field };
};

export interface DashboardDefinition {
  schema_version: number;
  kind: "dashboard";
  layout: { columns: number };
  widgets: DefinitionWidget[];
  /** Absent on a dashboard that has none, as the server stores it. */
  controls?: DashboardControl[];
}

export interface DashboardConfig {
  widgets: Record<string, Record<string, unknown>>;
}

export const EMPTY_DEFINITION: DashboardDefinition = {
  schema_version: DEFINITION_SCHEMA_VERSION,
  kind: "dashboard",
  layout: { columns: GRID_COLUMNS },
  widgets: [],
};

/** Read a stored definition, tolerating the empty object a dashboard is created
 *  with and anything older than the current shape. */
export const readDefinition = (raw: unknown): DashboardDefinition => {
  if (typeof raw !== "object" || raw === null) return EMPTY_DEFINITION;
  const value = raw as Partial<DashboardDefinition>;
  return {
    schema_version: DEFINITION_SCHEMA_VERSION,
    kind: "dashboard",
    layout: { columns: value.layout?.columns ?? GRID_COLUMNS },
    widgets: Array.isArray(value.widgets) ? value.widgets : [],
    ...(Array.isArray(value.controls) && value.controls.length ? { controls: value.controls } : {}),
  };
};

/** How many places a definition's cap counts: its widgets and its controls. */
export const placesUsed = (definition: DashboardDefinition): number =>
  definition.widgets.length + (definition.controls?.length ?? 0);

/** The controls with `control` added, or put in place of the one with its id. */
export const withControl = (
  definition: DashboardDefinition,
  control: DashboardControl
): DashboardDefinition => {
  const controls = definition.controls ?? [];
  return {
    ...definition,
    controls: controls.some((held) => held.id === control.id)
      ? controls.map((held) => (held.id === control.id ? control : held))
      : [...controls, control],
  };
};

export const withoutControl = (
  definition: DashboardDefinition,
  controlId: string
): DashboardDefinition => {
  const controls = (definition.controls ?? []).filter((held) => held.id !== controlId);
  const { controls: _dropped, ...rest } = definition;
  return controls.length ? { ...rest, controls } : rest;
};

/** An id no widget or control on the dashboard holds yet: `w1` for a widget,
 *  `c1` for a control. */
export const nextId = (definition: DashboardDefinition, prefix: "w" | "c"): string => {
  const taken = new Set(
    [...definition.widgets, ...(definition.controls ?? [])].map((placed) => placed.id)
  );
  for (let index = 1; ; index++) {
    const candidate = `${prefix}${index}`;
    if (!taken.has(candidate)) return candidate;
  }
};

export const readConfig = (raw: unknown): DashboardConfig => {
  if (typeof raw !== "object" || raw === null) return { widgets: {} };
  const value = raw as Partial<DashboardConfig>;
  return { widgets: value.widgets ?? {} };
};

/**
 * A widget's effective binding: the definition's, with the instance config's
 * values layered on top.
 *
 * This is the seam that makes an installed listing work. A catalog definition
 * leaves the ids it cannot know as null — no listing knows this community's counter
 * ids — and the config fills them in per install.
 */
export const effectiveBinding = (
  widget: DefinitionWidget,
  config: DashboardConfig
): WidgetBinding => ({
  ...widget.binding,
  ...(config.widgets[widget.id] ?? {}),
});

/**
 * The prefix an installed plug-in's widget types carry.
 *
 * Mirrors `PLUGIN_WIDGET_TYPE_PREFIX` in the backend's `service_plugins.py`. A type is
 * `plugin:<listing_uid>:<widget_id>`, and `:` is outside the identifier character
 * set both halves use, so the three parts stay unambiguous. The namespacing is
 * what stops a plug-in's widget resolving to a built-in renderer, or a built-in
 * resolving to a plug-in's module.
 */
export const PLUGIN_WIDGET_TYPE_PREFIX = "plugin:";

export const isPluginWidgetType = (type: string): boolean =>
  type.startsWith(PLUGIN_WIDGET_TYPE_PREFIX);

/** Slots a widget still needs filled before it can draw anything.
 *
 *  Re-exported from the source registry, which derives it from each
 *  parameter's own `required` flag — this used to be a second `switch` over the
 *  same knowledge. */
export { unboundSlots } from "@/lib/widgets/sources";

// --- editing ----------------------------------------------------------------

/** The row below everything placed so far — where a new widget lands, rather
 *  than on top of an existing one. */
const bottomRow = (widgets: DefinitionWidget[]): number =>
  widgets.reduce((lowest, widget) => Math.max(lowest, widget.grid.y + widget.grid.h), 0);

export const catalogEntry = (
  catalog: WidgetCatalog | undefined,
  type: string
): WidgetCatalogEntry | undefined => catalog?.widgets.find((entry) => entry.type === type);

/**
 * A widget as the picker chose it, with `id`.
 *
 * `options` are the display choices the picker made — the widget's own, checked
 * against the primitive's allow-list on save. A preset resolves to its primitive
 * with its fixed options applied *last*, because those are what make it that
 * preset; that is the same order the backend normalizer uses, so what is drawn
 * is what the round trip will return.
 */
export const newWidget = (
  catalog: WidgetCatalog | undefined,
  id: string,
  typeOrPreset: string,
  source: string,
  options?: Record<string, string>
): PlacedWidget => {
  const preset = catalog?.presets.find((entry) => entry.name === typeOrPreset);
  const merged = { ...options, ...preset?.options };
  return {
    id,
    type: preset?.primitive ?? typeOrPreset,
    binding: { source } as WidgetBinding,
    ...(preset ? { preset: preset.name } : {}),
    ...(Object.keys(merged).length ? { options: merged } : {}),
  };
};

/** An id for a widget placed in a document or a spreadsheet, where a copy can
 *  be pasted anywhere and every one must still be its own. */
export const newPlacedWidgetId = (): string => crypto.randomUUID();

/** Add a widget to a dashboard, below everything on it, at its catalog
 *  default size. */
export const addWidget = (
  definition: DashboardDefinition,
  catalog: WidgetCatalog | undefined,
  typeOrPreset: string,
  source: string,
  options?: Record<string, string>
): DashboardDefinition => {
  const widget = newWidget(catalog, nextId(definition, "w"), typeOrPreset, source, options);
  const entry = catalogEntry(catalog, widget.type);
  const grid = {
    x: 0,
    y: bottomRow(definition.widgets),
    w: entry?.default_w ?? 6,
    h: entry?.default_h ?? 4,
  };
  return { ...definition, widgets: [...definition.widgets, { ...widget, grid }] };
};

export const removeWidget = (
  definition: DashboardDefinition,
  widgetId: string
): DashboardDefinition => ({
  ...definition,
  widgets: definition.widgets.filter((widget) => widget.id !== widgetId),
});

export const updateWidget = (
  definition: DashboardDefinition,
  widgetId: string,
  patch: Partial<DefinitionWidget>
): DashboardDefinition => ({
  ...definition,
  widgets: definition.widgets.map((widget) =>
    widget.id === widgetId ? { ...widget, ...patch } : widget
  ),
});

/**
 * Apply a grid layout from the canvas, clamped to each widget's catalog floor.
 *
 * The clamp matters even though the backend re-clamps on save: it is what stops
 * a drag from momentarily rendering a Gantt two columns wide, and it keeps the
 * value we send equal to the value we drew.
 */
export const applyLayout = (
  definition: DashboardDefinition,
  catalog: WidgetCatalog | undefined,
  layout: { i: string; x: number; y: number; w: number; h: number }[]
): DashboardDefinition => {
  const byId = new Map(layout.map((item) => [item.i, item]));
  return {
    ...definition,
    widgets: definition.widgets.map((widget) => {
      const placed = byId.get(widget.id);
      if (!placed) return widget;
      const entry = catalogEntry(catalog, widget.type);
      return {
        ...widget,
        grid: {
          x: Math.max(0, placed.x),
          y: Math.max(0, placed.y),
          w: Math.min(GRID_COLUMNS, Math.max(placed.w, entry?.min_w ?? 1)),
          h: Math.max(placed.h, entry?.min_h ?? 1),
        },
      };
    }),
  };
};

/**
 * JSON with object keys in a fixed order, for comparing two definitions.
 *
 * `JSON.stringify` preserves insertion order, and the server's normalizer builds
 * its widgets in its own — so a widget that gained a title client-side
 * stringifies differently from the identical widget that came back from a save.
 * Comparing canonically is what lets the editor recognize its own work in the
 * server's copy and stop drawing the local one.
 */
const canonicalJson = (value: unknown): string =>
  JSON.stringify(value, (_key, raw) => {
    if (raw === null || typeof raw !== "object" || Array.isArray(raw)) return raw;
    const record = raw as Record<string, unknown>;
    return Object.fromEntries(
      Object.keys(record)
        .sort((a, b) => (a < b ? -1 : 1))
        .map((key) => [key, record[key]])
    );
  });

/** Whether two definitions differ in a way worth saving. Layout callbacks fire
 *  on every drag frame; only a settled change should reach the API. */
export const definitionsEqual = (a: DashboardDefinition, b: DashboardDefinition): boolean =>
  canonicalJson(a) === canonicalJson(b);

/** Config entries for widgets the definition no longer has, dropped — mirrors
 *  what the backend does on save so the editor shows the same thing. */
export const pruneConfig = (
  definition: DashboardDefinition,
  config: DashboardConfig
): DashboardConfig => {
  const known = new Set(definition.widgets.map((widget) => widget.id));
  return {
    widgets: Object.fromEntries(
      Object.entries(config.widgets).filter(([widgetId]) => known.has(widgetId))
    ),
  };
};
