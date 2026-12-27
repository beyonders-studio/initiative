import { Plus, X } from "lucide-react";
import { useCallback, useMemo } from "react";
import { useTranslation } from "react-i18next";

import { PropertyType } from "@/api/generated/initiativeAPI.schemas";
import { Button } from "@/ui/button";
import { cn } from "@/ui/lib/utils";
import type { MemberId, SearchMembers } from "@/ui/member-picker";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";

import { PropertyInput, type PropertyInputProps } from "./PropertyInput";
import type { PropertyDefinition } from "./propertyHelpers";
import { iconForPropertyType } from "./propertyTypeIcons";

/** A filter on a property's value, or a tag's. */
export type PropertyFilterCondition = ({ property_id: number } | { tag_id: number }) & {
  op: string;
  value: unknown;
};

/** A filter on a plug-in's field, by its id (`plugin:<install>:<key>`). */
export interface PluginFilterCondition {
  field: string;
  op: string;
  value: unknown;
}

/** A plug-in field a list may be filtered by, as the type it compares like. */
export interface PluginFilterField {
  id: string;
  name: string;
  type: PropertyType;
}

export interface PropertyFilterProps {
  value: PropertyFilterCondition[];
  /** Called with the property filters, and the plug-in fields' filters. */
  onChange: (next: PropertyFilterCondition[], plugins: PluginFilterCondition[]) => void;
  /** The tags the list may be filtered by, and the properties of the
   *  project it lists, where it lists one project's tasks. */
  definitions: PropertyDefinition[];
  /** What a value's input adds or looks up, as `PropertyInput` takes them. */
  appendOption: PropertyInputProps["appendOption"];
  searchMembers: SearchMembers<MemberId, string>;
  /** Plug-in fields offered beside the properties, and the filters on them. */
  plugins?: { fields: PluginFilterField[]; value: PluginFilterCondition[] };
  maxFilters?: number;
  className?: string;
}

/**
 * Supported filter operators, keyed by the backend :class:`FilterOp` enum.
 *
 * Backend reference: `backend/app/schemas/query.py` ``FilterOp``. We ship a
 * small subset tailored to each property type. ``ilike`` is labeled
 * "contains" in the UI because the backend wraps the value in ``%value%``.
 * ``multi_select`` always uses JSONB containment regardless of ``op``; we
 * keep ``eq`` in the dropdown as a single sensible default for that type.
 */
const BACKEND_OPS = ["eq", "lt", "lte", "gt", "gte", "in_", "ilike", "is_null"] as const;
type BackendOp = (typeof BACKEND_OPS)[number];

const DEFAULT_MAX_FILTERS = 5;

/** The types compared as another: a counter with a number typed in, not
 *  stepped to one, and a signature by who signed it. */
const FILTERED_AS: Partial<Record<PropertyType, PropertyType>> = {
  [PropertyType.counter]: PropertyType.number,
  [PropertyType.signature]: PropertyType.user_reference,
};

/**
 * Return the ordered list of operators that make sense for a property type.
 * The first entry is used as the default when adding a new filter.
 */
const opsForType = (type: PropertyType): BackendOp[] => {
  switch (type) {
    case PropertyType.text:
    case PropertyType.url:
      return ["ilike", "eq", "is_null"];
    case PropertyType.number:
    case PropertyType.currency:
    case PropertyType.scale:
    case PropertyType.counter:
    case PropertyType.date:
    case PropertyType.datetime:
      return ["eq", "lt", "lte", "gt", "gte", "is_null"];
    case PropertyType.checkbox:
      return ["eq", "is_null"];
    case PropertyType.select:
      return ["eq", "in_", "is_null"];
    case PropertyType.multi_select:
      // Backend always uses JSONB ``@>`` for multi_select; we only need one row.
      return ["eq"];
    case PropertyType.user_reference:
    case PropertyType.signature:
      return ["eq", "in_", "is_null"];
    case PropertyType.file:
      return ["is_null"];
    default:
      return ["eq"];
  }
};

const isBackendOp = (op: string): op is BackendOp =>
  (BACKEND_OPS as readonly string[]).includes(op);

/**
 * Translate a ``FilterOp`` to its short UI label. Keys are intentionally
 * flat (no nested object per type) so localizers only touch one map.
 */
const useOpLabel = () => {
  const { t } = useTranslation("properties");
  return useCallback((op: string) => t(`filter.ops.${op}` as never, { defaultValue: op }), [t]);
};

/**
 * Produce a sensible default value for a fresh row so the input component
 * renders in a defined state. The backend treats "empty" conditions as
 * no-ops, so we don't need to coerce here — the user just edits the value.
 */
const defaultValueForDefinition = (definition: { type: PropertyType }, op: BackendOp): unknown => {
  if (op === "is_null") {
    return true;
  }
  switch (definition.type) {
    case PropertyType.checkbox:
      return false;
    case PropertyType.multi_select:
      return [];
    case PropertyType.number:
      return null;
    default:
      return op === "in_" ? [] : null;
  }
};

/** One thing a filter row names: a property, or a plug-in's field. */
type FilterOption = {
  key: string;
  name: string;
  type: PropertyType;
  /** What the value is entered as. */
  input: PropertyInputProps["definition"];
  /** A plug-in's value compares as text or as a number, never as one of many. */
  plugin: boolean;
};

type FilterRow = { key: string; op: string; value: unknown };

const PROPERTY_KEY = "property:";
const TAG_KEY = "tag:";

/** The row a condition is, by its property's or tag's key. */
const keyOf = (condition: PropertyFilterCondition) =>
  "tag_id" in condition
    ? `${TAG_KEY}${condition.tag_id}`
    : `${PROPERTY_KEY}${condition.property_id}`;

/** The condition a row is, where it is a property's or a tag's. */
const conditionOf = ({ key, op, value }: FilterRow): PropertyFilterCondition | null => {
  if (key.startsWith(PROPERTY_KEY)) {
    return { property_id: Number(key.slice(PROPERTY_KEY.length)), op, value };
  }
  if (key.startsWith(TAG_KEY)) return { tag_id: Number(key.slice(TAG_KEY.length)), op, value };
  return null;
};

export const PropertyFilter = ({
  value,
  onChange,
  definitions,
  appendOption,
  searchMembers,
  plugins,
  maxFilters = DEFAULT_MAX_FILTERS,
  className,
}: PropertyFilterProps) => {
  const { t } = useTranslation("properties");
  const opLabel = useOpLabel();

  const options = useMemo<FilterOption[]>(
    () => [
      ...definitions.map((definition) => ({
        key: `${definition.tag ? TAG_KEY : PROPERTY_KEY}${definition.id}`,
        name: definition.name,
        type: definition.type,
        input: { ...definition, type: FILTERED_AS[definition.type] ?? definition.type },
        plugin: false,
      })),
      ...(plugins?.fields ?? []).map((field) => ({
        key: field.id,
        name: field.name,
        type: field.type,
        input: {
          property_id: 0,
          name: field.name,
          type: field.type,
          owner: null,
          owner_id: null,
          own: false,
          install_id: null,
          key: null,
          options: null,
          currency: null,
          counter: null,
          value: null,
        },
        plugin: true,
      })),
    ],
    [definitions, plugins?.fields]
  );

  const optionsByKey = useMemo(
    () => new Map(options.map((option) => [option.key, option])),
    [options]
  );

  const rows = useMemo<FilterRow[]>(
    () => [
      ...value.map((condition) => ({
        key: keyOf(condition),
        op: condition.op,
        value: condition.value,
      })),
      ...(plugins?.value ?? []).map(({ field, op, value: entry }) => ({
        key: field,
        op,
        value: entry,
      })),
    ],
    [value, plugins?.value]
  );

  const emit = useCallback(
    (next: FilterRow[]) =>
      onChange(
        next.flatMap((row) => conditionOf(row) ?? []),
        next
          .filter((row) => conditionOf(row) === null)
          .map(({ key, op, value: entry }) => ({ field: key, op, value: entry }))
      ),
    [onChange]
  );

  const opsFor = useCallback(
    (option: FilterOption) =>
      option.plugin
        ? opsForType(option.type).filter((op) => op !== "in_")
        : opsForType(option.type),
    []
  );

  const used = useMemo(() => new Set(rows.map((row) => row.key)), [rows]);

  const handleAddFilter = useCallback(() => {
    const firstAvailable = options.find((option) => !used.has(option.key));
    if (!firstAvailable) return;
    const op = opsFor(firstAvailable)[0] ?? "eq";
    emit([
      ...rows,
      { key: firstAvailable.key, op, value: defaultValueForDefinition(firstAvailable, op) },
    ]);
  }, [options, used, rows, emit, opsFor]);

  const handleRemoveFilter = useCallback(
    (index: number) => {
      emit(rows.filter((_, i) => i !== index));
    },
    [rows, emit]
  );

  const handlePropertyChange = useCallback(
    (index: number, nextKey: string) => {
      const next = optionsByKey.get(nextKey);
      if (!next) return;
      const op = opsFor(next)[0] ?? "eq";
      emit(
        rows.map((entry, i) =>
          i === index ? { key: next.key, op, value: defaultValueForDefinition(next, op) } : entry
        )
      );
    },
    [optionsByKey, rows, emit, opsFor]
  );

  const handleOpChange = useCallback(
    (index: number, nextOp: string) => {
      const entry = rows[index];
      if (!entry) return;
      const option = optionsByKey.get(entry.key);
      if (!option) return;
      const normalized = isBackendOp(nextOp) ? nextOp : "eq";
      // Reset value shape when switching between scalar / array / null ops so
      // the input component isn't stuck with a non-matching draft.
      const shouldResetValue =
        normalized === "in_" ||
        normalized === "is_null" ||
        entry.op === "in_" ||
        entry.op === "is_null";
      const nextValue = shouldResetValue
        ? defaultValueForDefinition(option, normalized)
        : entry.value;
      emit(
        rows.map((existing, i) =>
          i === index ? { ...existing, op: normalized, value: nextValue } : existing
        )
      );
    },
    [rows, emit, optionsByKey]
  );

  const handleValueChange = useCallback(
    (index: number, nextValue: unknown) => {
      emit(rows.map((entry, i) => (i === index ? { ...entry, value: nextValue } : entry)));
    },
    [rows, emit]
  );

  const canAddMore = rows.length < maxFilters && options.length > used.size;

  if (options.length === 0 && rows.length === 0) {
    // Nothing to filter on — don't take up UI real estate.
    return null;
  }

  return (
    <div className={cn("space-y-2", className)}>
      {rows.length > 0 ? (
        <ul className="flex flex-col gap-2">
          {rows.map((entry, index) => {
            const definition = optionsByKey.get(entry.key);
            const ops = definition ? opsFor(definition) : ["eq"];
            return (
              <li key={entry.key} className="flex flex-wrap items-center gap-2 sm:flex-nowrap">
                <div className="min-w-0 flex-1 sm:w-40 sm:flex-none">
                  <Select
                    value={entry.key}
                    onValueChange={(next) => handlePropertyChange(index, next)}
                  >
                    <SelectTrigger className="h-9 w-full" aria-label={t("filter.property")}>
                      {definition ? (
                        (() => {
                          const Icon = iconForPropertyType(definition.type);
                          return (
                            <div className="flex min-w-0 items-center gap-2">
                              <Icon className="h-4 w-4 shrink-0" />
                              <span className="truncate">{definition.name}</span>
                            </div>
                          );
                        })()
                      ) : (
                        <SelectValue />
                      )}
                    </SelectTrigger>
                    <SelectContent>
                      {options.map((option) => {
                        const Icon = iconForPropertyType(option.type);
                        return (
                          <SelectItem
                            key={option.key}
                            value={option.key}
                            textValue={option.name}
                            disabled={option.key !== entry.key && used.has(option.key)}
                          >
                            <div className="flex items-center gap-2">
                              <Icon className="h-4 w-4 shrink-0" />
                              <span>{option.name}</span>
                            </div>
                          </SelectItem>
                        );
                      })}
                    </SelectContent>
                  </Select>
                </div>
                <div className="sm:w-32">
                  <Select
                    value={entry.op}
                    onValueChange={(next) => handleOpChange(index, next)}
                    disabled={!definition}
                  >
                    <SelectTrigger className="h-9 w-full" aria-label={t("filter.operator")}>
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {ops.map((opOption) => (
                        <SelectItem key={opOption} value={opOption}>
                          {opLabel(opOption)}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
                <div className="min-w-0 flex-1">
                  {definition && entry.op !== "is_null" ? (
                    <PropertyInput
                      definition={definition.input}
                      value={entry.value}
                      onChange={(next) => handleValueChange(index, next)}
                      appendOption={appendOption}
                      searchMembers={searchMembers}
                    />
                  ) : (
                    <div className="text-muted-foreground text-sm">{opLabel(entry.op)}</div>
                  )}
                </div>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon-sm"
                  onClick={() => handleRemoveFilter(index)}
                  aria-label={t("filter.remove")}
                >
                  <X className="h-4 w-4" />
                </Button>
              </li>
            );
          })}
        </ul>
      ) : null}
      <Button
        type="button"
        variant="outline"
        size="sm"
        onClick={handleAddFilter}
        disabled={!canAddMore}
        className="h-8"
      >
        <Plus className="h-4 w-4" />
        {t("filter.addFilter")}
      </Button>
    </div>
  );
};
