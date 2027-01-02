import {
  Bold,
  ChartBarDecreasing,
  Eraser,
  Grid2x2X,
  Italic,
  ListFilter,
  Redo2,
  Scaling,
  Snowflake,
  Square,
  SquareCheck,
  Strikethrough,
  Underline,
  Undo2,
  Upload,
} from "lucide-react";
import { Fragment, useState } from "react";
import { useTranslation } from "react-i18next";

import { HISTORY_SHORTCUT, IS_APPLE } from "@/hooks/useYjsHistory";
import {
  formatCellValue,
  type NegativeStyle,
  type NumberFormat,
  type StylePreview,
} from "@/lib/spreadsheet/styles";
import { Button } from "@/ui/button";
import {
  type BorderEdge,
  type BorderPreset,
  borderAfterPreset,
  type CellStyle,
  presetDraws,
} from "@/ui/cell-format";
import {
  CellBorderControls,
  CellColorControls,
  CellPlaceGrid,
  CellStyleGallery,
  ColorTrigger,
} from "@/ui/cell-format-controls";
import { DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator } from "@/ui/dropdown-menu";
import { type Find, ReplaceBar } from "@/ui/find-bar";
import { FontMenu } from "@/ui/font-menu";
import { FontSizePicker } from "@/ui/font-size-picker";
import { DEFAULT_FONT_NAME } from "@/ui/fonts";
import { Input } from "@/ui/input";
import {
  type PageMenus,
  Ribbon,
  RibbonButton,
  RibbonChoices,
  RibbonMenu,
  RibbonRow,
  RibbonRows,
  RibbonSubmenu,
} from "@/ui/ribbon";
import { RibbonIcon } from "@/ui/ribbon-icons";
import { Select, SelectContent, SelectItem, SelectTrigger } from "@/ui/select";
import { TableStyleGallery, TableSwitches } from "@/ui/table-style-controls";
import { useFileTheme } from "@/ui/theme";

import type { SpreadsheetFormattingStore } from "./useSpreadsheetFormatting";
import type { TableTools } from "./useSpreadsheetTables";

export type SelectionMode = "range" | "columns" | "rows";

/** Normalized selection summary the toolbar acts on. ``r1..r2`` /
 *  ``c1..c2`` are inclusive bounds; ``focus`` is the active cell whose
 *  explicit formatting drives the toggle/indicator state. */
export interface ToolbarSelection {
  mode: SelectionMode;
  r1: number;
  r2: number;
  c1: number;
  c2: number;
  focusRow: number;
  focusCol: number;
}

/** Iterating a huge shift-selected range would emit one op per cell;
 *  cap per-cell style/format application so a pathological selection
 *  can't lock the tab. Column/row application is unaffected (bounded by
 *  the column/row count). */
const MAX_RANGE_CELLS = 50_000;

interface SpreadsheetToolbarProps {
  selection: ToolbarSelection;
  formatting: SpreadsheetFormattingStore;
  readOnly: boolean;
  /** Insert a formula for the named function (e.g. "SUM") into the sheet. */
  onInsertFunction: (name: string) => void;
  onUndo: () => void;
  onRedo: () => void;
  canUndo: boolean;
  canRedo: boolean;
  /** Merge the selected cells into one, or (``false``) unmerge the blocks in
   *  the selection. */
  onMerge: (merge: boolean) => void;
  /** Place a dashboard widget beside the selection; absent where none can be
   *  placed. */
  onInsertWidget?: () => void;
  /** Read a file into new sheets; absent where none can be. */
  onImport?: () => void;
  find: Find;
  /** What the page adds to the ribbon. */
  menus?: PageMenus;
  /** Puts focus back on the grid as a menu closes. */
  returnFocus: () => void;
  /** A cell style pointed at, to draw on the selection before it is picked;
   *  null when none is. */
  onPreviewStyle?: (preview: StylePreview | null) => void;
  /** The sheet's tables, for the active cell's. */
  table: TableTools;
}

/** The number formats, each with a value that shows what it does. */
const NUMBER_PRESETS: { key: string; value: NumberFormat; sample: string | number }[] = [
  { key: "plain", value: { type: "plain" }, sample: 1234.5 },
  { key: "fixed", value: { type: "fixed", decimals: 2 }, sample: 1234.5 },
  { key: "currency", value: { type: "currency", currency: "USD", decimals: 2 }, sample: 1234.5 },
  { key: "percent", value: { type: "percent", decimals: 1 }, sample: 0.125 },
  { key: "date", value: { type: "date", pattern: "iso" }, sample: "2026-03-03" },
];

/** The name formulas know a table by, changed as the field is left. */
const TableNameField = ({ name, onRename }: { name: string; onRename: (name: string) => void }) => {
  const { t } = useTranslation("files");
  const [typed, setTyped] = useState(name);
  return (
    <Input
      className="h-6 w-36 px-2 text-xs"
      aria-label={t("spreadsheet.table.name")}
      title={t("spreadsheet.table.name")}
      value={typed}
      onChange={(event) => setTyped(event.target.value)}
      onBlur={() => {
        const next = typed.trim();
        setTyped(name);
        if (next && next !== name) onRename(next);
      }}
      onKeyDown={(event) => {
        if (event.key === "Enter") event.currentTarget.blur();
        if (event.key === "Escape") setTyped(name);
      }}
    />
  );
};

/** The spreadsheet's ribbon, laid out as Excel's is. Acts on the current
 *  selection: a cell range applies per-cell overrides, a column
 *  selection applies column-level formatting, a row selection
 *  row-level — so one ribbon covers every granularity with no scope
 *  picker. Toggle/indicator state reflects the focus (active) cell. */
export const SpreadsheetToolbar = ({
  selection,
  formatting,
  readOnly,
  onInsertFunction,
  onUndo,
  onRedo,
  canUndo,
  canRedo,
  onMerge,
  onInsertWidget,
  onImport,
  find,
  menus,
  returnFocus,
  onPreviewStyle,
  table,
}: SpreadsheetToolbarProps) => {
  const { t } = useTranslation(["files", "editor", "ui"]);
  const fileTheme = useFileTheme();
  const { mode, r1, r2, c1, c2, focusRow, focusCol } = selection;
  const isRows = mode === "rows";

  // Indicator state comes from the focus cell's *explicit* formatting at
  // the selection's granularity (not the resolved cascade) so a toggle
  // reflects what this scope sets, and flips the whole selection.
  const focusStyle: CellStyle =
    (mode === "columns"
      ? formatting.columns[String(focusCol)]?.style
      : isRows
        ? formatting.rows[String(focusRow)]?.style
        : formatting.cellStyles[`${focusRow}:${focusCol}`]?.style) ?? {};
  const focusFormat: NumberFormat | undefined =
    mode === "columns"
      ? formatting.columns[String(focusCol)]?.format
      : isRows
        ? undefined
        : formatting.cellStyles[`${focusRow}:${focusCol}`]?.format;

  // A range past this many cells is left as it is.
  const fits = mode !== "range" || (r2 - r1 + 1) * (c2 - c1 + 1) <= MAX_RANGE_CELLS;

  const applyStyle = (patch: Partial<CellStyle>) => {
    if (readOnly) return;
    formatting.batch(() => {
      if (mode === "columns") {
        for (let c = c1; c <= c2; c++) formatting.updateColumn(c, { style: patch });
      } else if (isRows) {
        for (let r = r1; r <= r2; r++) formatting.updateRow(r, { style: patch });
      } else {
        if (!fits) return;
        for (let r = r1; r <= r2; r++)
          for (let c = c1; c <= c2; c++) formatting.updateCell(r, c, { style: patch });
      }
    });
  };

  const applyFormat = (format: NumberFormat | null) => {
    if (readOnly || isRows) return;
    formatting.batch(() => {
      if (mode === "columns") {
        for (let c = c1; c <= c2; c++) formatting.updateColumn(c, { format });
      } else {
        if (!fits) return;
        for (let r = r1; r <= r2; r++)
          for (let c = c1; c <= c2; c++) formatting.updateCell(r, c, { format });
      }
    });
  };

  const clearScope = () => {
    if (readOnly) return;
    formatting.batch(() => {
      if (mode === "columns") {
        for (let c = c1; c <= c2; c++) formatting.updateColumn(c, null);
      } else if (isRows) {
        for (let r = r1; r <= r2; r++) formatting.updateRow(r, null);
      } else {
        if (!fits) return;
        for (let r = r1; r <= r2; r++)
          for (let c = c1; c <= c2; c++) formatting.updateCell(r, c, null);
      }
    });
  };

  // A whole column has an edge on its left and right alone, and a whole row
  // above and below it.
  const applyBorder = (preset: BorderPreset, edge: BorderEdge) => {
    if (readOnly || !fits) return;
    const range = (from: number, to: number) =>
      Array.from({ length: to - from + 1 }, (_, index) => from + index);
    const rows = mode === "columns" ? [null] : range(r1, r2);
    const cols = isRows ? [null] : range(c1, c2);
    const block = rows.flatMap((r) =>
      cols.map((c) => ({
        r,
        c,
        border: (r === null
          ? formatting.columns[String(c)]
          : c === null
            ? formatting.rows[String(r)]
            : formatting.cellStyles[`${r}:${c}`]
        )?.style?.border,
        onEdge: { top: r === r1, right: c === c2, bottom: r === r2, left: c === c1 },
      }))
    );
    const draws = presetDraws(preset, block);
    formatting.batch(() => {
      for (const cell of block) {
        const { r, c } = cell;
        const patch = { style: { border: borderAfterPreset(preset, edge, cell, draws) } };
        if (r === null) formatting.updateColumn(c as number, patch);
        else if (c === null) formatting.updateRow(r, patch);
        else formatting.updateCell(r, c, patch);
      }
    });
  };

  // Decimal places apply to fixed/currency/percent; grouping and the
  // negative style only to fixed/currency.
  const numericFmt =
    focusFormat &&
    (focusFormat.type === "fixed" ||
      focusFormat.type === "currency" ||
      focusFormat.type === "percent")
      ? focusFormat
      : undefined;
  const groupNegFmt =
    numericFmt && (numericFmt.type === "fixed" || numericFmt.type === "currency")
      ? numericFmt
      : undefined;
  const curDecimals = numericFmt ? numericFmt.decimals : 2;
  const curGrouping = groupNegFmt
    ? (groupNegFmt.grouping ?? groupNegFmt.type === "currency")
    : false;
  const curNegatives = groupNegFmt?.negatives ?? "minus";

  const setDecimals = (d: number) => {
    if (numericFmt) applyFormat({ ...numericFmt, decimals: d });
  };
  const toggleGrouping = () => {
    if (groupNegFmt) applyFormat({ ...groupNegFmt, grouping: !curGrouping });
  };
  const setNegatives = (negatives: NegativeStyle) => {
    if (groupNegFmt)
      applyFormat({ ...groupNegFmt, negatives: negatives === "minus" ? undefined : negatives });
  };

  const currentFormatKey =
    NUMBER_PRESETS.find((p) => p.value.type === (focusFormat?.type ?? "plain"))?.key ?? "plain";

  // Literal keys (not a template literal) so the typed ``t`` resolves.
  const presetLabel = (key: string): string => {
    switch (key) {
      case "fixed":
        return t("files:spreadsheet.format.preset.fixed");
      case "currency":
        return t("files:spreadsheet.format.preset.currency");
      case "percent":
        return t("files:spreadsheet.format.preset.percent");
      case "date":
        return t("files:spreadsheet.format.preset.date");
      default:
        return t("files:spreadsheet.format.preset.plain");
    }
  };

  const fontControls = (
    <>
      {/* A cell that names no font is set in the theme's Body font. */}
      <FontMenu
        value={focusStyle.fontFamily ?? (fileTheme ? "brand:body" : DEFAULT_FONT_NAME)}
        label={t("files:spreadsheet.format.font")}
        onChange={(fontFamily) => applyStyle({ fontFamily })}
        disabled={readOnly}
      />
      <FontSizePicker
        bordered
        value={focusStyle.fontSize ?? 14}
        onChange={(fontSize) => applyStyle({ fontSize })}
      />
    </>
  );

  const textStyles = [
    { key: "bold", Icon: Bold, label: t("files:spreadsheet.format.bold") },
    { key: "italic", Icon: Italic, label: t("files:spreadsheet.format.italic") },
    { key: "underline", Icon: Underline, label: t("files:spreadsheet.format.underline") },
    { key: "strike", Icon: Strikethrough, label: t("files:spreadsheet.format.strike") },
  ] as const;

  const numberControls = (
    <RibbonRows>
      <Select
        value={currentFormatKey}
        onValueChange={(key) => {
          const preset = NUMBER_PRESETS.find((p) => p.key === key);
          if (preset) applyFormat(preset.value);
        }}
        disabled={isRows}
      >
        <SelectTrigger
          className="h-8 w-36 shadow-none"
          aria-label={t("files:spreadsheet.format.numberFormat")}
        >
          <span className="truncate">{presetLabel(currentFormatKey)}</span>
        </SelectTrigger>
        <SelectContent>
          {NUMBER_PRESETS.map(({ key, value, sample }) => (
            <SelectItem key={key} value={key}>
              <span className="flex w-44 justify-between gap-4">
                {presetLabel(key)}
                <span className="text-muted-foreground">{formatCellValue(sample, value)}</span>
              </span>
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      <RibbonRow>
        <RibbonButton
          look="icon"
          icon={<span aria-hidden>1,000</span>}
          label={t("files:spreadsheet.format.thousandsSeparator")}
          pressed={curGrouping}
          disabled={!groupNegFmt}
          onClick={toggleGrouping}
        />
        <RibbonMenu
          look="icon"
          icon={<span aria-hidden>.00</span>}
          label={t("files:spreadsheet.format.decimals")}
          disabled={!numericFmt}
        >
          <RibbonChoices
            choices={[0, 1, 2, 3, 4, 5, 6].map((decimals) => ({
              id: String(decimals),
              label: String(decimals),
              sample: formatCellValue(1, { type: "fixed", decimals }),
              active: decimals === curDecimals,
              run: () => setDecimals(decimals),
            }))}
          />
        </RibbonMenu>
        <RibbonMenu
          look="icon"
          icon={<span aria-hidden>(1)</span>}
          label={t("files:spreadsheet.format.negatives")}
          disabled={!groupNegFmt}
        >
          <RibbonChoices
            choices={(
              [
                ["minus", t("files:spreadsheet.format.negMinus")],
                ["red", t("files:spreadsheet.format.negRed")],
                ["parens", t("files:spreadsheet.format.negParens")],
                ["redParens", t("files:spreadsheet.format.negRedParens")],
              ] as const
            ).map(([id, label]) => ({
              id,
              label,
              style: id.startsWith("red") ? { color: "var(--destructive)" } : undefined,
              active: id === curNegatives,
              run: () => setNegatives(id),
            }))}
          />
        </RibbonMenu>
      </RibbonRow>
    </RibbonRows>
  );

  const freezeItems = (
    <>
      <DropdownMenuItem
        onSelect={() => formatting.setFrozen({ rows: focusRow + 1, cols: formatting.frozen.cols })}
      >
        {t("files:spreadsheet.format.freezeRowsHere", { count: focusRow + 1 })}
      </DropdownMenuItem>
      <DropdownMenuItem
        onSelect={() => formatting.setFrozen({ rows: formatting.frozen.rows, cols: focusCol + 1 })}
      >
        {t("files:spreadsheet.format.freezeColsHere", { count: focusCol + 1 })}
      </DropdownMenuItem>
      <DropdownMenuItem onSelect={() => formatting.setFrozen({ rows: 0, cols: 0 })}>
        {t("files:spreadsheet.format.unfreeze")}
      </DropdownMenuItem>
    </>
  );

  // A selection holding a merged block offers to unmerge it; any other block
  // of more than one cell, to merge it.
  const holdsMerge = Object.keys(formatting.merges).some((key) => {
    const [r, c] = key.split(":").map(Number);
    return mode === "range" && r >= r1 && r <= r2 && c >= c1 && c <= c2;
  });
  const canMerge = mode === "range" && (holdsMerge || r1 !== r2 || c1 !== c2);
  const mergeLabel = t(
    holdsMerge ? "files:spreadsheet.format.unmerge" : "files:spreadsheet.format.merge"
  );

  // Literal t() keys (the typed t rejects template literals — see
  // ``presetLabel`` above). Grouped so aggregates sit apart from the
  // logic/math helpers in the menu.
  const functionGroups = [
    {
      title: t("files:spreadsheet.formula.aggregateGroup"),
      items: [
        { name: "SUM", desc: t("files:spreadsheet.formula.desc.SUM") },
        { name: "AVERAGE", desc: t("files:spreadsheet.formula.desc.AVERAGE") },
        { name: "MIN", desc: t("files:spreadsheet.formula.desc.MIN") },
        { name: "MAX", desc: t("files:spreadsheet.formula.desc.MAX") },
        { name: "COUNT", desc: t("files:spreadsheet.formula.desc.COUNT") },
        { name: "COUNTA", desc: t("files:spreadsheet.formula.desc.COUNTA") },
      ],
    },
    {
      title: t("files:spreadsheet.formula.otherGroup"),
      items: [
        { name: "IF", desc: t("files:spreadsheet.formula.desc.IF") },
        { name: "ROUND", desc: t("files:spreadsheet.formula.desc.ROUND") },
        { name: "ABS", desc: t("files:spreadsheet.formula.desc.ABS") },
      ],
    },
  ];

  const historyControls = (
    <div className="flex shrink-0 items-center">
      <Button
        type="button"
        size="icon-sm"
        variant="ghost"
        disabled={!canUndo}
        onClick={onUndo}
        aria-label={t("files:spreadsheet.undo")}
        title={`${t("files:spreadsheet.undo")} (${HISTORY_SHORTCUT.undo})`}
      >
        <Undo2 className="h-4 w-4" />
      </Button>
      <Button
        type="button"
        size="icon-sm"
        variant="ghost"
        disabled={!canRedo}
        onClick={onRedo}
        aria-label={t("files:spreadsheet.redo")}
        title={`${t("files:spreadsheet.redo")} (${HISTORY_SHORTCUT.redo})`}
      >
        <Redo2 className="h-4 w-4" />
      </Button>
    </div>
  );

  const tableGallery = (label: string) => (
    <TableStyleGallery
      big
      label={label}
      format={table.format}
      onPick={table.pick}
      onPreview={table.preview}
      own={table.own}
    />
  );
  const tableDesign = [
    {
      id: "options",
      label: t("editor:ribbon.options"),
      node: table.current && <TableSwitches format={table.current} onToggle={table.toggle} />,
    },
    {
      id: "tableFilters",
      label: t("files:spreadsheet.filter.group"),
      node: (
        <RibbonRows>
          <RibbonButton
            look="small"
            icon={table.current?.filterButtons ? <SquareCheck /> : <Square />}
            label={t("files:spreadsheet.filter.buttons")}
            pressed={Boolean(table.current?.filterButtons)}
            disabled={!table.current?.headerRow}
            onClick={() => table.setFilterButtons(!table.current?.filterButtons)}
          />
          <RibbonMenu
            look="small"
            icon={<ListFilter />}
            label={t("files:spreadsheet.filterPanel.insert")}
            disabled={!table.current?.headerRow || !table.current.filterButtons}
          >
            <RibbonChoices
              choices={table.columns.map((name, column) => ({
                id: String(column),
                label: name,
                run: () => table.addPanel(column),
              }))}
            />
          </RibbonMenu>
        </RibbonRows>
      ),
    },
    {
      id: "tableStyles",
      label: t("ui:tableStyles.label"),
      node: (
        <TableStyleGallery
          format={table.format}
          onPick={table.pick}
          onPreview={table.preview}
          own={table.own}
        />
      ),
    },
    {
      id: "table",
      label: t("editor:table"),
      node: (
        <RibbonRows>
          <TableNameField
            key={table.current?.name}
            name={table.current?.name ?? ""}
            onRename={table.rename}
          />
          <RibbonButton
            look="small"
            icon={<Scaling />}
            label={t("files:spreadsheet.table.resize")}
            disabled={!table.resize}
            onClick={() => table.resize?.()}
          />
          <RibbonButton
            look="small"
            icon={<Grid2x2X />}
            label={t("files:spreadsheet.table.toCells")}
            onClick={table.remove}
          />
        </RibbonRows>
      ),
    },
  ];

  const home = [
    {
      id: "font",
      label: t("editor:ribbon.font"),
      node: (
        <>
          <RibbonRows>
            <RibbonRow>{fontControls}</RibbonRow>
            <RibbonRow>
              {textStyles.map(({ key, Icon, label }) => (
                <RibbonButton
                  key={key}
                  look="icon"
                  icon={<Icon />}
                  label={label}
                  pressed={Boolean(focusStyle[key])}
                  onClick={() => applyStyle({ [key]: !focusStyle[key] })}
                />
              ))}
              <CellColorControls style={focusStyle} onChange={applyStyle} />
              <RibbonButton
                look="icon"
                icon={<Eraser />}
                label={t("files:spreadsheet.format.clear")}
                onClick={clearScope}
              />
            </RibbonRow>
          </RibbonRows>
          <CellBorderControls onBorder={applyBorder} />
        </>
      ),
    },
    {
      id: "alignment",
      label: t("ui:cellFormat.alignment"),
      node: (
        <>
          <CellPlaceGrid style={focusStyle} onChange={applyStyle} />
          <RibbonButton
            icon={<RibbonIcon name={holdsMerge ? "split" : "merge"} />}
            label={mergeLabel}
            disabled={!canMerge}
            onClick={() => onMerge(!holdsMerge)}
          />
        </>
      ),
    },
    { id: "number", label: t("files:spreadsheet.format.numberFormat"), node: numberControls },
    {
      id: "styles",
      label: t("ui:cellStyles.label"),
      node: (
        <>
          <ColorTrigger
            look="big"
            icon={<ChartBarDecreasing />}
            label={t("files:spreadsheet.dataBars.label")}
            value={table.barColor ?? ""}
            active={Boolean(table.barColor)}
            onPick={(color) => table.setBars(color || undefined)}
          />
          {tableGallery(t("files:spreadsheet.table.format"))}
          <CellStyleGallery
            style={focusStyle}
            onChange={applyStyle}
            onPreview={(patch) => onPreviewStyle?.(patch && fits ? { mode, patch } : null)}
          />
        </>
      ),
    },
  ];

  const insert = [
    { id: "tables", label: t("editor:ribbon.tables"), node: tableGallery(t("editor:table")) },
    {
      id: "functions",
      label: t("files:spreadsheet.formula.menu"),
      node: (
        <RibbonMenu
          icon={<RibbonIcon name="function" />}
          label={t("files:spreadsheet.formula.menuLabel")}
        >
          {functionGroups.map((group, index) => (
            <Fragment key={group.title}>
              {index > 0 ? <DropdownMenuSeparator /> : null}
              <DropdownMenuLabel className="text-muted-foreground text-xs">
                {group.title}
              </DropdownMenuLabel>
              <RibbonChoices
                choices={group.items.map(({ name, desc }) => ({
                  id: name,
                  label: name,
                  note: desc,
                  style: { fontFamily: "var(--font-mono)" },
                  run: () => onInsertFunction(name),
                }))}
              />
            </Fragment>
          ))}
          <DropdownMenuSeparator />
          <p className="max-w-64 px-2 py-1.5 text-muted-foreground text-xs">
            {t("files:spreadsheet.formula.hint")}
          </p>
        </RibbonMenu>
      ),
    },
    onInsertWidget && {
      id: "live",
      label: t("editor:ribbon.live"),
      node: (
        <RibbonButton
          icon={<RibbonIcon name="widget" />}
          label={t("files:spreadsheet.widget.insert")}
          onClick={onInsertWidget}
        />
      ),
    },
  ];

  const editing = !readOnly;
  return (
    <>
      <Ribbon
        find={find}
        returnFocus={returnFocus}
        menus={{
          file: [
            menus?.file,
            editing && onImport && (
              <Fragment key="import">
                <DropdownMenuSeparator />
                <DropdownMenuItem onSelect={onImport}>
                  <Upload />
                  {t("editor:menus.import")}
                </DropdownMenuItem>
              </Fragment>
            ),
          ],
          view: (
            <>
              {editing ? (
                <RibbonSubmenu icon={<Snowflake />} label={t("files:spreadsheet.format.freeze")}>
                  {freezeItems}
                </RibbonSubmenu>
              ) : null}
              {menus?.show}
              {menus?.view}
            </>
          ),
        }}
        tabs={[
          { id: "home", label: t("editor:ribbon.home"), groups: editing ? home : [] },
          { id: "insert", label: t("editor:ribbon.insert"), groups: editing ? insert : [] },
          {
            id: "design",
            label: t("editor:ribbon.design"),
            groups: editing ? (menus?.design ?? []) : [],
          },
          {
            id: "tableDesign",
            label: t("editor:ribbon.tableDesign"),
            contextual: true,
            groups: editing && table.current ? tableDesign : [],
          },
          {
            id: "tools",
            label: t("editor:ribbon.tools"),
            groups: [
              editing && {
                id: "find",
                label: t("editor:ribbon.editing"),
                node: (
                  <RibbonButton
                    icon={<RibbonIcon name="find" />}
                    label={t("editor:menus.findReplace")}
                    title={`${t("editor:menus.findReplace")}${IS_APPLE ? "" : " (Ctrl+H)"}`}
                    onClick={() => {
                      find.setReplacing(true);
                      find.ask();
                    }}
                  />
                ),
              },
            ],
          },
        ]}
        end={
          <>
            {editing ? historyControls : null}
            {menus?.end}
          </>
        }
      />
      {editing ? <ReplaceBar find={find} onLeave={returnFocus} /> : null}
    </>
  );
};
