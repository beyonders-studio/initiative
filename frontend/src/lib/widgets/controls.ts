/**
 * A dashboard's controls on the client: what the address bar holds, and the
 * words each control's settings offer.
 *
 * What a pick means — which days `last-30-days` covers, what the previous
 * period of a quarter to date is — is the server's to say
 * (`app/services/query/controls.py`): the canvas answers with the days each
 * pick came to, so nothing here works them out a second time.
 */

import { type ControlPicks, DateBucket } from "@/api/generated/initiativeAPI.schemas";
import type { DashboardControl, DashboardControlType } from "@/lib/widgets/definition";

/** The ranges a Date range offers by name, in the order its picker lists
 *  them. Each is one of the server's spellings. Those ahead of today narrow
 *  what is already dated there, such as tasks due; the server compares them
 *  with nothing. */
export const RANGE_PRESETS = [
  "today",
  "yesterday",
  "last-7-days",
  "last-30-days",
  "last-90-days",
  "last-365-days",
  "previous-week",
  "previous-month",
  "previous-quarter",
  "previous-year",
  "week-to-date",
  "month-to-date",
  "quarter-to-date",
  "year-to-date",
  "this-week",
  "this-month",
  "this-quarter",
  "next-7-days",
  "next-30-days",
  "next-90-days",
  "next-week",
  "next-month",
] as const;

/** What a Date range may be compared with, beside a custom range. */
export const COMPARE_PRESETS = [
  "none",
  "previous-period",
  "previous-year",
  "previous-year-weekday",
] as const;

export const GRAINS = Object.values(DateBucket);

/** The longest pick the server reads (`ControlPicks`). */
const MAX_PICK_LENGTH = 40;
const MAX_FILTERS = 20;

const spelled = (value: unknown): string | undefined =>
  typeof value === "string" && value && value.length <= MAX_PICK_LENGTH ? value : undefined;

/** The picks an address bar holds, kept to the shape the server reads.
 *  Anything else is dropped, so a hand-edited link never reaches the server
 *  as something it would refuse for its shape; a spelling it does not take is
 *  still its to refuse. */
export const parseControlPicks = (search: Record<string, unknown>): ControlPicks => {
  const filters = (Array.isArray(search.filter) ? search.filter : [search.filter])
    .filter((value): value is string => typeof value === "string" && value.includes(":"))
    .slice(0, MAX_FILTERS);
  const grain = GRAINS.find((value) => value === search.grain);
  return {
    ...(spelled(search.range) ? { range: spelled(search.range) } : {}),
    ...(spelled(search.compare) ? { compare: spelled(search.compare) } : {}),
    ...(grain ? { grain } : {}),
    ...(filters.length ? { filter: filters } : {}),
  };
};

/** A day as the server spells one: `2026-10-01`, in the reader's calendar. */
export const spellDay = (day: Date): string =>
  [day.getFullYear(), day.getMonth() + 1, day.getDate()]
    .map((part, index) => String(part).padStart(index ? 2 : 4, "0"))
    .join("-");

/** A Filter's pick as the server reads it: `project:12,14`. */
export const spellFilter = (key: string, values: readonly (string | number)[]): string =>
  `${key}:${values.join(",")}`;

/** What one Filter picked, by its key, out of the picks. */
export const pickedFor = (picks: ControlPicks, key: string): string[] =>
  (picks.filter ?? [])
    .find((text) => text.startsWith(`${key}:`))
    ?.slice(key.length + 1)
    .split(",")
    .filter(Boolean) ?? [];

/** A control as its settings first open on it: a Date range on the last 30
 *  days and a Date grouping by week, the server's own defaults, and a Filter
 *  on a field of tasks still to be chosen. */
export const newControl = (type: DashboardControlType, id: string): DashboardControl =>
  type === "date_range"
    ? { id, type, options: { range: "last-30-days", compare: "none" } }
    : type === "date_grouping"
      ? { id, type, options: { grain: DateBucket.week } }
      : { id, type, options: { field: "tasks." } };

/** What a statement previewed in the editor follows: the dashboard's saved
 *  starting range and grouping under the reader's picks, and what they picked
 *  for each Filter the dashboard has, by its key. The server reads no saved
 *  value for a statement that is not placed yet, so the editor sends what the
 *  dashboard shows. A preview draws no comparison, so none is sent. */
export const previewPicks = (
  controls: readonly DashboardControl[],
  picks: ControlPicks,
  filterKeys: ReadonlySet<string>
): ControlPicks => {
  const range = controls.find((control) => control.type === "date_range");
  const grouping = controls.find((control) => control.type === "date_grouping");
  const filter = picks.filter?.filter((text) => filterKeys.has(text.split(":")[0] ?? ""));
  return {
    ...(range?.type === "date_range" ? { range: picks.range ?? range.options.range } : {}),
    ...(grouping?.type === "date_grouping" ? { grain: picks.grain ?? grouping.options.grain } : {}),
    ...(filter?.length ? { filter } : {}),
  };
};
