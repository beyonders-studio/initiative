import { useVirtualizer } from "@tanstack/react-virtual";
import { ArrowDownAZ, ArrowUpAZ, FilterX } from "lucide-react";
import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import type { CellValue } from "@/lib/spreadsheet/coords";
import {
  type ColumnFilter,
  FILTER_TESTS,
  type FilterCondition,
  type FilterTest,
  filterKey,
} from "@/lib/spreadsheet/filters";
import type { SortDirection } from "@/lib/spreadsheet/sort";
import { Button } from "@/ui/button";
import { Checkbox } from "@/ui/checkbox";
import { Input } from "@/ui/input";
import { Popover, PopoverAnchor, PopoverContent } from "@/ui/popover";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";

const LINE = 28;
const NO_TEST = "none";

/** What a filter compares with, as typed: a number where it reads as one. */
const typed = (text: string): string | number => {
  const number = Number(text.trim());
  return text.trim() && Number.isFinite(number) ? number : text;
};

/** One of a filter's two comparisons. */
const ConditionFields = ({
  condition,
  label,
  onChange,
}: {
  condition: { test?: FilterTest; value: string };
  label: string;
  onChange: (next: { test?: FilterTest; value: string }) => void;
}) => {
  const { t } = useTranslation("files");
  return (
    <div className="flex gap-1.5">
      <Select
        value={condition.test ?? NO_TEST}
        onValueChange={(test) =>
          onChange({ ...condition, test: test === NO_TEST ? undefined : (test as FilterTest) })
        }
      >
        <SelectTrigger className="h-8 flex-1" aria-label={label}>
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value={NO_TEST}>{t("spreadsheet.filter.anyValue")}</SelectItem>
          {FILTER_TESTS.map((test) => (
            <SelectItem key={test} value={test}>
              {t(`spreadsheet.filter.tests.${test}`)}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      <Input
        className="h-8 w-24"
        aria-label={t("spreadsheet.filter.value")}
        value={condition.value}
        disabled={!condition.test}
        onChange={(event) => onChange({ ...condition, value: event.target.value })}
      />
    </div>
  );
};

/**
 * What a column's filter button opens: sorting by the column, the values it
 * holds with the ones that show ticked, and up to two comparisons in place of
 * them. Nothing changes until it is applied.
 */
export const SpreadsheetFilterMenu = ({
  anchor,
  name,
  filter,
  values,
  show,
  onSort,
  onFilter,
  onClose,
}: {
  /** The button it opened from. */
  anchor: HTMLElement;
  /** The column. */
  name: string;
  filter: ColumnFilter | undefined;
  /** What the column holds, where the other filters show it, by
   *  ``filterKey``. */
  values: ReadonlyMap<string, CellValue>;
  /** A value as its cells show it. */
  show: (value: CellValue) => string;
  onSort: (direction: SortDirection) => void;
  onFilter: (filter: ColumnFilter | undefined) => void;
  onClose: () => void;
}) => {
  const { t } = useTranslation(["files", "common"]);
  const [shown, setShown] = useState(() => {
    if (!filter?.values) return new Set(values.keys());
    return new Set([...filter.values.map(filterKey), ...(filter.blanks ? [""] : [])]);
  });
  const [search, setSearch] = useState("");
  const [tests, setTests] = useState(() =>
    [0, 1].map((at): { test?: FilterTest; value: string } => {
      const condition = filter?.conditions?.[at];
      return { test: condition?.test, value: String(condition?.value ?? "") };
    })
  );
  const [any, setAny] = useState(filter?.any === true);

  const listed = useMemo(() => {
    const wanted = search.trim().toLowerCase();
    return [...values]
      .map(([key, value]) => ({
        key,
        text: value === null ? t("files:spreadsheet.filter.blanks") : show(value),
      }))
      .filter(({ text }) => text.toLowerCase().includes(wanted));
  }, [values, search, show, t]);
  const [list, setList] = useState<HTMLDivElement | null>(null);
  const lines = useVirtualizer({
    count: listed.length,
    getScrollElement: () => list,
    estimateSize: () => LINE,
    overscan: 5,
  });

  const ticked = listed.filter(({ key }) => shown.has(key)).length;
  const tick = (keys: string[], on: boolean) =>
    setShown((was) => {
      const next = new Set(was);
      for (const key of keys) {
        if (on) next.add(key);
        else next.delete(key);
      }
      return next;
    });

  const apply = () => {
    const conditions = tests.flatMap(({ test, value }): FilterCondition[] =>
      test ? [{ test, value: typed(value) }] : []
    );
    if (conditions.length > 0) {
      onFilter({ conditions, ...(any && conditions.length > 1 ? { any: true } : {}) });
    } else if ([...values.keys()].every((key) => shown.has(key))) {
      onFilter(undefined);
    } else {
      // A value the other filters hide now keeps what this one said of it.
      const unseen = (filter?.values ?? []).filter((value) => !values.has(filterKey(value)));
      const kept = [...values].filter(([key, value]) => value !== null && shown.has(key));
      onFilter({
        values: [...unseen, ...kept.map(([, value]) => value as string | number | boolean)],
        ...(shown.has("") ? { blanks: true } : {}),
      });
    }
    onClose();
  };

  return (
    <Popover open onOpenChange={(open) => !open && onClose()}>
      <PopoverAnchor virtualRef={{ current: anchor }} />
      <PopoverContent
        align="start"
        className="flex w-72 flex-col gap-2 p-2"
        aria-label={t("files:spreadsheet.filter.button", { name })}
      >
        <div className="flex flex-col">
          {(["asc", "desc"] as const).map((direction) => (
            <Button
              key={direction}
              variant="ghost"
              size="sm"
              className="justify-start"
              onClick={() => {
                onSort(direction);
                onClose();
              }}
            >
              {direction === "asc" ? <ArrowDownAZ /> : <ArrowUpAZ />}
              {t(
                direction === "asc"
                  ? "files:spreadsheet.sortAscending"
                  : "files:spreadsheet.sortDescending"
              )}
            </Button>
          ))}
          <Button
            variant="ghost"
            size="sm"
            className="justify-start"
            disabled={!filter}
            onClick={() => {
              onFilter(undefined);
              onClose();
            }}
          >
            <FilterX />
            {t("files:spreadsheet.filter.clear")}
          </Button>
        </div>
        <form
          className="flex flex-col gap-2 border-t pt-2"
          onSubmit={(event) => {
            event.preventDefault();
            apply();
          }}
        >
          <div className="flex flex-col gap-1.5">
            <ConditionFields
              condition={tests[0]}
              label={t("files:spreadsheet.filter.condition")}
              onChange={(next) => setTests(([, second]) => [next, second])}
            />
            {tests[0].test ? (
              <>
                <Select
                  value={any ? "any" : "all"}
                  onValueChange={(value) => setAny(value === "any")}
                >
                  <SelectTrigger
                    className="h-8 w-24"
                    aria-label={t("files:spreadsheet.filter.join")}
                  >
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">{t("files:spreadsheet.filter.and")}</SelectItem>
                    <SelectItem value="any">{t("files:spreadsheet.filter.or")}</SelectItem>
                  </SelectContent>
                </Select>
                <ConditionFields
                  condition={tests[1]}
                  label={t("files:spreadsheet.filter.secondCondition")}
                  onChange={(next) => setTests(([first]) => [first, next])}
                />
              </>
            ) : null}
          </div>
          {tests[0].test || tests[1].test ? null : (
            <>
              <Input
                type="search"
                className="h-8"
                placeholder={t("files:spreadsheet.filter.search")}
                aria-label={t("files:spreadsheet.filter.search")}
                value={search}
                onChange={(event) => setSearch(event.target.value)}
              />
              <label className="flex items-center gap-2 px-1 text-sm">
                <Checkbox
                  checked={ticked === 0 ? false : ticked === listed.length || "indeterminate"}
                  onCheckedChange={(on) =>
                    tick(
                      listed.map(({ key }) => key),
                      on === true
                    )
                  }
                />
                {t("files:spreadsheet.filter.all")}
              </label>
              <div ref={setList} className="h-44 overflow-y-auto rounded-md border px-1">
                <div className="relative" style={{ height: lines.getTotalSize() }}>
                  {lines.getVirtualItems().map(({ index, start }) => {
                    const { key, text } = listed[index];
                    return (
                      <label
                        key={key}
                        className="absolute inset-x-0 flex items-center gap-2 text-sm"
                        style={{ top: start, height: LINE }}
                      >
                        <Checkbox
                          checked={shown.has(key)}
                          onCheckedChange={(on) => tick([key], on === true)}
                        />
                        <span className="truncate">{text}</span>
                      </label>
                    );
                  })}
                </div>
              </div>
            </>
          )}
          <div className="flex justify-end gap-2">
            <Button type="button" variant="ghost" size="sm" onClick={onClose}>
              {t("common:cancel")}
            </Button>
            <Button type="submit" size="sm">
              {t("files:spreadsheet.filter.apply")}
            </Button>
          </div>
        </form>
      </PopoverContent>
    </Popover>
  );
};
