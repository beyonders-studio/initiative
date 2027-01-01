import { Square, SquareCheck, Table2 } from "lucide-react";
import { useTranslation } from "react-i18next";

import { cellInk, styleToCss } from "@/ui/cell-format";
import { host } from "@/ui/host";
import { cn } from "@/ui/lib/utils";
import { RibbonButton, RibbonPanel, RibbonRows, useRibbon } from "@/ui/ribbon";
import {
  type OwnTableStyles,
  TABLE_SWITCHES,
  type TableFormat,
  type TableStyleSpec,
  type TableSwitch,
  tableCellLook,
  tableStyleOf,
} from "@/ui/table-style";

const TILE_ROWS = 5;
const TILE_COLS = 4;

/** A table style drawn small, with the parts of it the table has on. */
const TableTile = ({ spec, format }: { spec: TableStyleSpec | undefined; format: TableFormat }) => {
  const shape = {
    ...format,
    rows: TILE_ROWS,
    cols: TILE_COLS,
    headerRows: format.headerRow ? 1 : 0,
  };
  return (
    <span
      aria-hidden
      className="grid h-10 w-14 grid-cols-4 grid-rows-5 bg-background text-foreground"
    >
      {Array.from({ length: TILE_ROWS * TILE_COLS }, (_, index) => {
        const top = Math.floor(index / TILE_COLS);
        const left = index % TILE_COLS;
        const at = { top, left, bottom: top, right: left };
        const { border, fill } = spec
          ? tableCellLook(spec, shape, at)
          : { border: undefined, fill: undefined };
        // One line between two cells, and every line thin at this size.
        const lines = Object.entries(border ?? {}).filter(
          ([side, edge]) =>
            edge.style !== "none" &&
            (side === "right" ? left === TILE_COLS - 1 : side !== "bottom" || top === TILE_ROWS - 1)
        );
        return (
          <span
            key={index}
            className={cn("grid place-items-center", !spec && "border border-border/60")}
            style={{
              ...styleToCss({
                fill,
                border: Object.fromEntries(
                  lines.map(([side, edge]) => [side, { ...edge, style: "thin" }])
                ),
              }),
              color: cellInk({ fill }),
            }}
          >
            <span className="h-px w-2 bg-current opacity-70" />
          </span>
        );
      })}
    </span>
  );
};

/** The styles a ribbon shows without opening the gallery: one of each look. */
const QUICK_STYLES = ["header-primary", "grid-gray", "lines-primary", "filled-secondary"];

/**
 * The table styles, for a document's table and a spreadsheet's alike: a few in
 * the ribbon, and behind the button all of them, a row for each look and a
 * column for each color. Pointing at one, or moving to it with the keyboard,
 * shows it on the table first, through `onPreview`.
 */
export const TableStyleGallery = ({
  format,
  label,
  big,
  own = {},
  onPick,
  onPreview,
}: {
  /** The table's style and the parts of it that are on. */
  format: TableFormat;
  label?: string;
  /** One big command that opens the gallery, with no styles beside it. */
  big?: boolean;
  /** Styles of the file's own, shown before the others. */
  own?: OwnTableStyles;
  /** The style picked, or undefined for none. */
  onPick: (style: string | undefined) => void;
  /** The format a style pointed at would give, or null when none is. */
  onPreview: (format: TableFormat | null) => void;
}) => {
  const { t } = useTranslation("ui");
  const { compact } = useRibbon();
  const tile = (spec: TableStyleSpec | undefined, done?: () => void) => {
    const name = spec
      ? spec.look === "own"
        ? spec.name
        : t("tableStyles.name", {
            look: t(`tableStyles.looks.${spec.look}` as never) as string,
            color:
              spec.role === "gray"
                ? t("tableStyles.gray")
                : (t(`themeRole.${spec.role}` as never) as string),
          })
      : t("tableStyles.none");
    const preview = () => onPreview({ ...format, style: spec?.name });
    const pressed = format.style === spec?.name;
    return (
      <button
        key={spec?.name ?? "none"}
        type="button"
        title={name}
        aria-label={name}
        aria-pressed={pressed}
        onClick={() => {
          onPreview(null);
          onPick(spec?.name);
          done?.();
        }}
        onPointerEnter={preview}
        // Not the focus the panel gives its first style as it opens.
        onFocus={(event) => {
          if (event.currentTarget.matches(":focus-visible")) preview();
        }}
        onPointerLeave={() => onPreview(null)}
        onBlur={() => onPreview(null)}
        className={cn(
          "rounded-sm border border-border p-0.5 outline-none hover:border-primary focus-visible:ring-2 focus-visible:ring-ring",
          pressed && "ring-2 ring-primary"
        )}
      >
        <TableTile spec={spec} format={format} />
      </button>
    );
  };
  const ownNames = Object.keys(own);
  const looks = [...new Set(host.tableStyles.map(({ look }) => look))];
  const colors = new Set(host.tableStyles.map(({ role }) => role)).size;
  const quick =
    compact || big ? [] : host.tableStyles.filter(({ name }) => QUICK_STYLES.includes(name));
  return (
    <>
      {quick.length ? (
        <div className="flex items-center gap-1 p-0.5">{quick.map((spec) => tile(spec))}</div>
      ) : null}
      <RibbonPanel
        icon={<Table2 className={big ? "stroke-[1.5]" : undefined} />}
        label={label ?? t("tableStyles.label")}
        look={big ? "big" : "icon"}
        contentClassName="max-w-(--radix-popover-content-available-width) overflow-x-auto p-3"
        onOpenChange={(open) => (open ? undefined : onPreview(null))}
      >
        {(close) => (
          <div className="flex flex-col gap-3">
            {ownNames.length ? (
              <div
                role="group"
                aria-label={t("tableStyles.own")}
                className="flex max-w-96 flex-wrap gap-1.5"
              >
                {ownNames.map((name) => tile(tableStyleOf(name, own), close))}
              </div>
            ) : null}
            {looks.map((look) => (
              <div
                key={look}
                role="group"
                aria-label={t(`tableStyles.looks.${look}` as never) as string}
                className="grid w-max gap-1.5"
                style={{ gridTemplateColumns: `repeat(${colors}, auto)` }}
              >
                {host.tableStyles
                  .filter((spec) => spec.look === look)
                  .map((spec) => tile(spec, close))}
              </div>
            ))}
            {format.style ? (
              <RibbonButton
                look="small"
                icon={<Square />}
                label={t("tableStyles.none")}
                onClick={() => {
                  onPick(undefined);
                  close();
                }}
              />
            ) : null}
          </div>
        )}
      </RibbonPanel>
    </>
  );
};

/** The parts of a table's style, each on or off, as Word's Table Style Options
 *  has them: the rows, then the columns. */
export const TableSwitches = ({
  format,
  onToggle,
}: {
  format: TableFormat;
  onToggle: (part: TableSwitch, on: boolean) => void;
}) => {
  const { t } = useTranslation("ui");
  return [TABLE_SWITCHES.slice(0, 3), TABLE_SWITCHES.slice(3)].map((parts) => (
    <RibbonRows key={parts[0]}>
      {parts.map((part) => {
        const on = Boolean(format[part]);
        return (
          <RibbonButton
            key={part}
            look="small"
            icon={on ? <SquareCheck /> : <Square />}
            label={t(`tableStyles.parts.${part}`)}
            pressed={on}
            onClick={() => onToggle(part, !on)}
          />
        );
      })}
    </RibbonRows>
  ));
};
