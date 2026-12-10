import {
  AlignLeft,
  BarChart3,
  Bold,
  ChevronDown,
  Eraser,
  Hash,
  Italic,
  Redo2,
  Search,
  Sigma,
  Snowflake,
  SquareDashedTopSolid,
  Strikethrough,
  TableCellsMerge,
  TableCellsSplit,
  Type,
  Underline,
  Undo2,
  Upload,
} from "lucide-react";
import { Fragment, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { HISTORY_SHORTCUT, IS_APPLE } from "@/hooks/useYjsHistory";
import type { NegativeStyle, NumberFormat, StylePreview } from "@/lib/spreadsheet/styles";
import { Button } from "@/ui/button";
import {
  type BorderEdge,
  type BorderPreset,
  type BorderSide,
  borderAfterPreset,
  type CellStyle,
  cellBrandRole,
} from "@/ui/cell-format";
import {
  CellAlignControls,
  CellBorderControls,
  CellColorControls,
  CellStyleGallery,
  GroupPopover,
} from "@/ui/cell-format-controls";
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuShortcut,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
  DropdownMenuTrigger,
} from "@/ui/dropdown-menu";
import { FontSizePicker } from "@/ui/font-size-picker";
import { DEFAULT_FONT_NAME, FONTS, fontOf } from "@/ui/fonts";
import { BRAND_FONT_ROLES, type BrandFontRole, brandFamily } from "@/ui/host";
import { MenuBar, type PageMenus } from "@/ui/menu-bar";
import { OverflowToolbar, type OverflowToolbarItem } from "@/ui/overflow-toolbar";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";
import { themeVariables, useFileTheme } from "@/ui/theme";

import type { SpreadsheetFormattingStore } from "./useSpreadsheetFormatting";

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

/** A whole column or row is on the edge of the block on every side. */
const BOX_EDGE: Record<BorderSide, boolean> = { top: true, right: true, bottom: true, left: true };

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
  /** Opens find and replace under the formula bar. */
  onFind: () => void;
  /** What the page adds to the menus. */
  menus?: PageMenus;
  /** Puts focus back on the grid as a menu closes. */
  returnFocus?: () => void;
  /** A cell style pointed at, to draw on the selection before it is picked;
   *  null when none is. */
  onPreviewStyle?: (preview: StylePreview | null) => void;
}

const NUMBER_PRESETS: { key: string; value: NumberFormat }[] = [
  { key: "plain", value: { type: "plain" } },
  { key: "fixed", value: { type: "fixed", decimals: 2 } },
  { key: "currency", value: { type: "currency", currency: "USD", decimals: 2 } },
  { key: "percent", value: { type: "percent", decimals: 1 } },
  { key: "date", value: { type: "date", pattern: "iso" } },
];

/** The spreadsheet's menus, as Excel and Sheets keep them, and under them a
 *  row of what is reached for every few cells. Acts on the current
 *  selection: a cell range applies per-cell overrides, a column
 *  selection applies column-level formatting, a row selection
 *  row-level — so one toolbar covers every granularity with no scope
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
  onFind,
  menus,
  returnFocus,
  onPreviewStyle,
}: SpreadsheetToolbarProps) => {
  const { t } = useTranslation(["files", "common", "ui"]);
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

  // A single side flips the way the focus cell's border at this scope says,
  // for the whole selection (Sheets behavior). ``outer`` boxes a cell range;
  // a whole column or row has no far edge, so it is boxed on every side.
  const applyBorder = (preset: BorderPreset, edge: BorderEdge) => {
    if (readOnly) return;
    const side = preset === "all" || preset === "outer" || preset === "none" ? null : preset;
    const turnOn = side !== null && !focusStyle.border?.[side];
    const next = (current: CellStyle | undefined, onEdge: Record<BorderSide, boolean>) => ({
      style: { border: borderAfterPreset(preset, edge, current?.border, onEdge, turnOn) },
    });
    formatting.batch(() => {
      if (mode === "columns") {
        for (let c = c1; c <= c2; c++)
          formatting.updateColumn(c, next(formatting.columns[String(c)]?.style, BOX_EDGE));
      } else if (isRows) {
        for (let r = r1; r <= r2; r++)
          formatting.updateRow(r, next(formatting.rows[String(r)]?.style, BOX_EDGE));
      } else {
        if (!fits) return;
        for (let r = r1; r <= r2; r++)
          for (let c = c1; c <= c2; c++)
            formatting.updateCell(
              r,
              c,
              next(formatting.cellStyles[`${r}:${c}`]?.style, {
                top: r === r1,
                right: c === c2,
                bottom: r === r2,
                left: c === c1,
              })
            );
      }
    });
  };

  const scopeStyle = focusStyle;
  const scopeFormat = focusFormat;

  // Decimal places apply to fixed/currency/percent; grouping and the
  // negative style only to fixed/currency.
  const numericFmt =
    scopeFormat &&
    (scopeFormat.type === "fixed" ||
      scopeFormat.type === "currency" ||
      scopeFormat.type === "percent")
      ? scopeFormat
      : undefined;
  const groupNegFmt =
    numericFmt && (numericFmt.type === "fixed" || numericFmt.type === "currency")
      ? numericFmt
      : undefined;
  const curDecimals = numericFmt ? numericFmt.decimals : 2;
  const curGrouping = groupNegFmt
    ? (groupNegFmt.grouping ?? groupNegFmt.type === "currency")
    : false;
  const curNegatives: string = groupNegFmt ? (groupNegFmt.negatives ?? "minus") : "minus";

  const setDecimals = (d: number) => {
    if (numericFmt) applyFormat({ ...numericFmt, decimals: d });
  };
  const toggleGrouping = () => {
    if (groupNegFmt) applyFormat({ ...groupNegFmt, grouping: !curGrouping });
  };
  const setNegatives = (v: string) => {
    if (groupNegFmt)
      applyFormat({
        ...groupNegFmt,
        negatives: v === "minus" ? undefined : (v as NegativeStyle),
      });
  };

  const currentFormatKey =
    NUMBER_PRESETS.find((p) => p.value.type === (scopeFormat?.type ?? "plain"))?.key ?? "plain";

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

  const cellFont = scopeStyle.fontFamily;
  const cellRole = cellFont ? cellBrandRole(cellFont) : undefined;
  // A cell that names no font is set in the theme's Body font.
  const fontDefault = t("files:spreadsheet.format.fontDefault", {
    font: fileTheme?.theme.fonts.body ?? DEFAULT_FONT_NAME,
  });
  // The theme's fonts go by their role and their name: "Heading (Georgia)".
  const roleFont = (role: BrandFontRole): string =>
    fileTheme
      ? t("ui:roleFont", { role: t(`ui:brandRole.${role}`), font: fileTheme.theme.fonts[role] })
      : t(`ui:brandRole.${role}`);

  const fontControls = (
    <>
      <Select
        value={cellFont ?? "default"}
        onValueChange={(v) => applyStyle({ fontFamily: v === "default" ? undefined : v })}
        disabled={readOnly}
      >
        <SelectTrigger className="h-8 w-36" aria-label={t("files:spreadsheet.format.font")}>
          <span>{cellRole ? roleFont(cellRole) : (cellFont ?? fontDefault)}</span>
        </SelectTrigger>
        {/* The menu opens over the page, so it sets the theme to draw its
            fonts in. */}
        <SelectContent style={fileTheme ? themeVariables(fileTheme) : undefined}>
          {fileTheme &&
            BRAND_FONT_ROLES.map((role) => (
              <SelectItem
                key={role}
                value={`brand:${role}`}
                style={{ fontFamily: brandFamily(role) }}
              >
                {roleFont(role)}
              </SelectItem>
            ))}
          <SelectItem value="default">{fontDefault}</SelectItem>
          {FONTS.map((font) => (
            <SelectItem key={font.name} value={font.name} style={{ fontFamily: font.family }}>
              {font.name}
            </SelectItem>
          ))}
          {/* A font a workbook brought in that the menu does not offer. */}
          {cellFont && !cellRole && !fontOf(cellFont) ? (
            <SelectItem value={cellFont}>{cellFont}</SelectItem>
          ) : null}
        </SelectContent>
      </Select>
      <FontSizePicker
        value={scopeStyle.fontSize ?? 14}
        disabled={readOnly}
        onChange={(fontSize) => applyStyle({ fontSize })}
      />
    </>
  );

  // Bold, italic, underline and strikethrough: buttons in the row, and
  // entries of Format › Text.
  const textStyles = [
    { key: "bold", Icon: Bold, label: t("files:spreadsheet.format.bold") },
    { key: "italic", Icon: Italic, label: t("files:spreadsheet.format.italic") },
    { key: "underline", Icon: Underline, label: t("files:spreadsheet.format.underline") },
    { key: "strike", Icon: Strikethrough, label: t("files:spreadsheet.format.strike") },
  ] as const;
  const toggleStyle = (key: (typeof textStyles)[number]["key"]) =>
    applyStyle({ [key]: !scopeStyle[key] });

  const numberControls = (
    <div className="flex flex-col gap-2">
      <Select
        value={currentFormatKey}
        onValueChange={(key) => {
          const preset = NUMBER_PRESETS.find((p) => p.key === key);
          if (preset) applyFormat(preset.value);
        }}
        disabled={readOnly || isRows}
      >
        <SelectTrigger className="h-8 w-32" aria-label={t("files:spreadsheet.format.numberFormat")}>
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {NUMBER_PRESETS.map((p) => (
            <SelectItem key={p.key} value={p.key}>
              {presetLabel(p.key)}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      {numericFmt && (
        <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
          <span>{t("files:spreadsheet.format.decimals")}</span>
          <Select
            value={String(curDecimals)}
            onValueChange={(v) => setDecimals(Number(v))}
            disabled={readOnly}
          >
            <SelectTrigger className="h-8 w-16" aria-label={t("files:spreadsheet.format.decimals")}>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {[0, 1, 2, 3, 4, 5, 6].map((d) => (
                <SelectItem key={d} value={String(d)}>
                  {d}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      )}
      {groupNegFmt && (
        <>
          <Button
            type="button"
            size="sm"
            variant={curGrouping ? "secondary" : "outline"}
            disabled={readOnly}
            onClick={toggleGrouping}
            aria-pressed={curGrouping}
            className="h-8 justify-start gap-1.5"
          >
            <Hash className="h-4 w-4" />
            {t("files:spreadsheet.format.thousandsSeparator")}
          </Button>
          <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
            <span>{t("files:spreadsheet.format.negatives")}</span>
            <Select value={curNegatives} onValueChange={setNegatives} disabled={readOnly}>
              <SelectTrigger
                className="h-8 w-36"
                aria-label={t("files:spreadsheet.format.negatives")}
              >
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="minus">{t("files:spreadsheet.format.negMinus")}</SelectItem>
                <SelectItem value="red">{t("files:spreadsheet.format.negRed")}</SelectItem>
                <SelectItem value="parens">{t("files:spreadsheet.format.negParens")}</SelectItem>
                <SelectItem value="redParens">
                  {t("files:spreadsheet.format.negRedParens")}
                </SelectItem>
              </SelectContent>
            </Select>
          </div>
        </>
      )}
    </div>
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
  const MergeIcon = holdsMerge ? TableCellsSplit : TableCellsMerge;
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

  // The function list, shared by the row's own menu and Insert › Function.
  const functionItems = (
    <>
      {functionGroups.map((group, gi) => (
        <Fragment key={group.title}>
          {gi > 0 && <DropdownMenuSeparator />}
          <DropdownMenuLabel className="text-muted-foreground text-xs">
            {group.title}
          </DropdownMenuLabel>
          {group.items.map((fn) => (
            <DropdownMenuItem
              key={fn.name}
              onSelect={() => onInsertFunction(fn.name)}
              className="flex-col items-start gap-0.5"
            >
              <span className="font-mono text-sm">{fn.name}</span>
              <span className="text-muted-foreground text-xs">{fn.desc}</span>
            </DropdownMenuItem>
          ))}
        </Fragment>
      ))}
      <DropdownMenuSeparator />
      <p className="max-w-[16rem] px-2 py-1.5 text-muted-foreground text-xs">
        {t("files:spreadsheet.formula.hint")}
      </p>
    </>
  );

  const functionMenu = (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          type="button"
          size="sm"
          variant="ghost"
          disabled={readOnly}
          className="h-8 gap-0.5 px-1.5"
          aria-label={t("files:spreadsheet.formula.menuLabel")}
          title={t("files:spreadsheet.formula.menuLabel")}
        >
          <Sigma className="h-4 w-4" />
          <ChevronDown className="size-3 text-muted-foreground" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent
        align="start"
        className="max-w-[16rem]"
        // Let the editor place focus (cell input or grid) without the menu
        // yanking it back to the trigger on close.
        onCloseAutoFocus={(e) => e.preventDefault()}
      >
        {functionItems}
      </DropdownMenuContent>
    </DropdownMenu>
  );

  const historyControls = (
    <div className="flex shrink-0 items-center">
      <Button
        type="button"
        size="icon-sm"
        variant="ghost"
        disabled={readOnly || !canUndo}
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
        disabled={readOnly || !canRedo}
        onClick={onRedo}
        aria-label={t("files:spreadsheet.redo")}
        title={`${t("files:spreadsheet.redo")} (${HISTORY_SHORTCUT.redo})`}
      >
        <Redo2 className="h-4 w-4" />
      </Button>
    </div>
  );

  // A group of related controls as one entry of the row.
  const group = (
    id: string,
    icon: ReactNode,
    label: string,
    controls: ReactNode,
    disabled = readOnly
  ): OverflowToolbarItem => ({
    id,
    node: (
      <GroupPopover icon={icon} label={label} disabled={disabled}>
        {controls}
      </GroupPopover>
    ),
  });

  const canInsertWidget = onInsertWidget && !readOnly;

  // Ordered by reach, because the row sheds from the right: the font is the
  // last to go, and what a sheet is least likely to want mid-edit the first.
  // Freezing and clearing are in the menus alone.
  const items: OverflowToolbarItem[] = [
    { id: "font", node: fontControls },
    {
      id: "textStyle",
      node: textStyles.map(({ key, Icon, label }) => (
        <Button
          key={key}
          type="button"
          size="icon-sm"
          variant={scopeStyle[key] ? "secondary" : "ghost"}
          disabled={readOnly}
          onClick={() => toggleStyle(key)}
          aria-label={label}
          aria-pressed={Boolean(scopeStyle[key])}
          title={label}
        >
          <Icon className="h-4 w-4" />
        </Button>
      )),
    },
    {
      id: "colors",
      node: <CellColorControls style={scopeStyle} disabled={readOnly} onChange={applyStyle} />,
    },
    {
      ...group(
        "borders",
        <SquareDashedTopSolid className="h-4 w-4" />,
        t("ui:cellFormat.borders"),
        <CellBorderControls disabled={readOnly} onBorder={applyBorder} />
      ),
      startsGroup: true,
    },
    {
      id: "merge",
      node: (
        <Button
          type="button"
          size="icon-sm"
          variant="ghost"
          disabled={readOnly || !canMerge}
          onClick={() => onMerge(!holdsMerge)}
          aria-label={mergeLabel}
          title={mergeLabel}
        >
          <MergeIcon className="h-4 w-4" />
        </Button>
      ),
    },
    group(
      "alignment",
      <AlignLeft className="h-4 w-4" />,
      t("ui:cellFormat.alignment"),
      <CellAlignControls style={scopeStyle} disabled={readOnly} onChange={applyStyle} />
    ),
    {
      ...group(
        "numberFormat",
        <Hash className="h-4 w-4" />,
        t("files:spreadsheet.format.numberFormat"),
        numberControls,
        readOnly || isRows
      ),
      startsGroup: true,
    },
    {
      id: "cellStyles",
      node: (
        <CellStyleGallery
          style={focusStyle}
          disabled={readOnly}
          onChange={applyStyle}
          onPreview={(patch) => onPreviewStyle?.(patch && fits ? { mode, patch } : null)}
        />
      ),
    },
    { id: "formula", startsGroup: true, node: functionMenu },
    ...(canInsertWidget
      ? [
          {
            id: "widget",
            node: (
              <Button
                type="button"
                size="icon-sm"
                variant="ghost"
                onClick={onInsertWidget}
                aria-label={t("files:spreadsheet.widget.insertLabel")}
                title={t("files:spreadsheet.widget.insertLabel")}
              >
                <BarChart3 className="h-4 w-4" />
              </Button>
            ),
          },
        ]
      : []),
  ];

  const editing = !readOnly;
  return (
    <>
      <MenuBar
        returnFocus={returnFocus}
        end={menus?.end}
        menus={{
          file: [
            menus?.file,
            editing && onImport && (
              <DropdownMenuItem key="import" onSelect={onImport}>
                <Upload />
                {t("ui:menuBar.import")}
              </DropdownMenuItem>
            ),
          ],
          // A reader can find, as in a spreadsheet's Edit menu.
          edit: [
            editing && [
              <DropdownMenuItem key="undo" disabled={!canUndo} onSelect={onUndo}>
                <Undo2 />
                {t("files:spreadsheet.undo")}
                <DropdownMenuShortcut>{HISTORY_SHORTCUT.undo}</DropdownMenuShortcut>
              </DropdownMenuItem>,
              <DropdownMenuItem key="redo" disabled={!canRedo} onSelect={onRedo}>
                <Redo2 />
                {t("files:spreadsheet.redo")}
                <DropdownMenuShortcut>{HISTORY_SHORTCUT.redo}</DropdownMenuShortcut>
              </DropdownMenuItem>,
              <DropdownMenuSeparator key="findSeparator" />,
            ],
            <DropdownMenuItem key="find" onSelect={onFind}>
              <Search />
              {t("ui:find.menu")}
              <DropdownMenuShortcut>{IS_APPLE ? "⌘F" : "Ctrl+F"}</DropdownMenuShortcut>
            </DropdownMenuItem>,
          ],
          view: [
            editing && (
              <DropdownMenuSub key="freeze">
                <DropdownMenuSubTrigger>
                  <Snowflake />
                  {t("files:spreadsheet.format.freeze")}
                </DropdownMenuSubTrigger>
                <DropdownMenuSubContent>{freezeItems}</DropdownMenuSubContent>
              </DropdownMenuSub>
            ),
            menus?.view,
          ],
          insert: editing && [
            <DropdownMenuSub key="function">
              <DropdownMenuSubTrigger>
                <Sigma />
                {t("files:spreadsheet.formula.menuLabel")}
              </DropdownMenuSubTrigger>
              <DropdownMenuSubContent>{functionItems}</DropdownMenuSubContent>
            </DropdownMenuSub>,
            canInsertWidget && (
              <DropdownMenuItem key="widget" onSelect={onInsertWidget}>
                <BarChart3 />
                {t("files:spreadsheet.widget.insertLabel")}
              </DropdownMenuItem>
            ),
          ],
          format: [
            editing && [
              <DropdownMenuSub key="number">
                <DropdownMenuSubTrigger disabled={isRows}>
                  <Hash />
                  {t("files:spreadsheet.format.numberFormat")}
                </DropdownMenuSubTrigger>
                <DropdownMenuSubContent>
                  <DropdownMenuRadioGroup
                    value={currentFormatKey}
                    onValueChange={(key) => {
                      const preset = NUMBER_PRESETS.find((p) => p.key === key);
                      if (preset) applyFormat(preset.value);
                    }}
                  >
                    {NUMBER_PRESETS.map((p) => (
                      <DropdownMenuRadioItem key={p.key} value={p.key}>
                        {presetLabel(p.key)}
                      </DropdownMenuRadioItem>
                    ))}
                  </DropdownMenuRadioGroup>
                </DropdownMenuSubContent>
              </DropdownMenuSub>,
              <DropdownMenuSub key="text">
                <DropdownMenuSubTrigger>
                  <Type />
                  {t("ui:menuBar.text")}
                </DropdownMenuSubTrigger>
                <DropdownMenuSubContent>
                  {textStyles.map(({ key, Icon, label }) => (
                    <DropdownMenuCheckboxItem
                      key={key}
                      checked={Boolean(scopeStyle[key])}
                      onCheckedChange={() => toggleStyle(key)}
                    >
                      <Icon />
                      {label}
                    </DropdownMenuCheckboxItem>
                  ))}
                </DropdownMenuSubContent>
              </DropdownMenuSub>,
              <DropdownMenuItem
                key="merge"
                disabled={!canMerge}
                onSelect={() => onMerge(!holdsMerge)}
              >
                <MergeIcon />
                {mergeLabel}
              </DropdownMenuItem>,
              <DropdownMenuSeparator key="separator" />,
              <DropdownMenuItem key="clear" onSelect={clearScope}>
                <Eraser />
                {t("files:spreadsheet.format.clear")}
              </DropdownMenuItem>,
            ],
            menus?.format,
          ],
          tools: menus?.tools,
        }}
      />
      <OverflowToolbar
        items={items}
        label={t("files:spreadsheet.format.title")}
        moreLabel={t("files:spreadsheet.format.title")}
        // Undo and redo are the one pair nobody should have to open a menu for.
        leading={historyControls}
        className="w-full"
      />
    </>
  );
};
