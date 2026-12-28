import type { LexicalEditor } from "lexical";
import {
  type MouseEvent,
  type ReactNode,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import { useEditorValue } from "@/ui/editor/editor-hooks/use-editor-value";
import { headerFooterOn } from "@/ui/editor/extensions/header-footer-extension";
import {
  $getPageSetup,
  NORMAL_MARGINS,
  PAPERS,
  type PageMargins,
  type PageSetup,
  type PageSize,
} from "@/ui/editor/extensions/page-setup-extension";
import type { HeaderFooterEditing } from "@/ui/editor/header-footer";
import { HEADER_DISTANCE, type Laid, mostTaken, type PageArea } from "@/ui/editor/page-flow";
import { GRID_CHOICES, PageGrid, useGridSpacings } from "@/ui/editor/page-grid";
import { $isMarkdownSource } from "@/ui/editor/plugins/actions/markdown-toggle-plugin";
import { host, useMetric } from "@/ui/host";
import { PX_PER_TWIP, useLengthUnit } from "@/ui/lib/length";
import { useRegionWidthClass } from "@/ui/lib/useWidthClass";
import { cn } from "@/ui/lib/utils";

/** How a document is laid out to its reader: on its page, across the width
 *  there is, or in a column of a comfortable width to read. */
export const PAGE_LAYOUTS = ["page", "web", "read"] as const;
export type PageLayout = (typeof PAGE_LAYOUTS)[number];

/** A size the page is drawn at, 1 being its own; `width`, as wide as there is
 *  room for; null, its own size, or smaller where that does not fit. */
type Zoom = number | "width" | null;

export const ZOOM_LIMITS = [0.5, 2] as const;

/** What a reader has chosen to see around every document, kept on the device. */
interface Shown {
  ruler: boolean;
  /** The lines of a table's cells that have none of their own. */
  gridlines: boolean;
  /** The page grid, by which of its spacings it has (`useGridSpacings`), so
   *  it fits the reader's unit; null for none. */
  grid: number | null;
  /** Whether what is moved or resized over the page grid snaps to it. */
  snap: boolean;
  zoom: Zoom;
}

const SHOWN_KEY = "initiative.documentView";

const readShown = (): Shown => {
  let kept: Partial<Shown> = {};
  try {
    kept = JSON.parse(host.storage.getItem(SHOWN_KEY) ?? "{}") ?? {};
  } catch {
    // Written by something else: the defaults stand.
  }
  const { zoom, grid } = kept;
  return {
    ruler: kept.ruler === true,
    gridlines: kept.gridlines !== false,
    grid:
      typeof grid === "number" && Number.isInteger(grid) && grid >= 0 && grid < GRID_CHOICES
        ? grid
        : null,
    snap: kept.snap !== false,
    zoom:
      zoom === "width" ||
      (typeof zoom === "number" && zoom >= ZOOM_LIMITS[0] && zoom <= ZOOM_LIMITS[1])
        ? zoom
        : null,
  };
};

/** The space around a page on its desk, and the width of Read mode's column. */
const DESK = 24;
const READ_WIDTH = 720;

/** Wider than any scroll bar: the room one takes as it comes and goes must
 *  not make the page change size, which would make it come and go. */
const SCROLL_BAR = 20;

export interface PageView extends Shown {
  layout: PageLayout;
  /** Whether the body is its Markdown source, which has no page. */
  source: boolean;
  setLayout: (layout: PageLayout) => void;
  show: (change: Partial<Shown>) => void;
  /** The page as the document sets it. */
  setup: PageSetup;
  /** The page it is drawn on: its own, or the reader's usual paper. */
  size: PageSize;
  margins: PageMargins;
  /** The paper a page starts as: Letter, or A4 where the reader measures in
   *  metric. */
  paper: PageSize;
  /** What it is drawn at now. */
  scale: number;
  /** Too narrow for a page, as a phone is. */
  narrow: boolean;
  /** The widest its text runs off a page, in px; 0 is all the width there
   *  is. */
  column: number;
  /** How far in from the left of the text's area the room for the handle
   *  beside a block starts: a page's is the end of its margin. */
  inset: number;
}

/** What the text off a page has on its left, in px (`px-8`). */
const TEXT_PADDING = 32;

/**
 * How a document is shown to whoever has it open: theirs alone, whatever
 * others see. A document that sets a page opens on it, where there is the
 * width for one, and any other across the width there is, or the `measure`
 * the page around it keeps to.
 */
export function usePageView(
  editor: LexicalEditor,
  area: HTMLElement | null,
  measure = 0
): PageView {
  const setup = useEditorValue(editor, $getPageSetup);
  const source = useEditorValue(editor, $isMarkdownSource);
  const paper = useMetric() ? PAPERS.a4 : PAPERS.letter;
  const narrow = useRegionWidthClass(area) === "base";
  const [picked, setPicked] = useState<PageLayout | null>(null);
  const [shown, setShown] = useState(readShown);
  const [room, setRoom] = useState(0);

  useEffect(() => {
    if (!area || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() =>
      setRoom((was) => {
        const now = area.clientWidth;
        return now < was || now > was + SCROLL_BAR ? now : was;
      })
    );
    observer.observe(area);
    return () => observer.disconnect();
  }, [area]);

  const layout = source ? "web" : (picked ?? (setup.size && !narrow ? "page" : "web"));
  const size = setup.size ?? paper;
  const margins = setup.margins ?? NORMAL_MARGINS;
  const column = layout === "read" ? READ_WIDTH : measure;
  const width = layout === "page" ? size.w * PX_PER_TWIP : column;
  const fit = width && room ? (room - 2 * (narrow ? 0 : DESK)) / width : 1;
  const scale =
    shown.zoom === "width"
      ? layout === "page"
        ? fit
        : 1
      : (shown.zoom ?? (layout === "page" ? Math.min(1, fit) : 1));
  const beside = width ? Math.max(0, (room - width * scale) / 2) : 0;

  return {
    ...shown,
    layout,
    source,
    setLayout: setPicked,
    show: (change) => {
      const next = { ...shown, ...change };
      setShown(next);
      try {
        host.storage.setItem(SHOWN_KEY, JSON.stringify(next));
      } catch {
        // A browser that refuses storage still shows it so this time.
      }
    },
    setup,
    size,
    margins,
    paper,
    scale,
    narrow,
    column,
    inset: Math.max(
      0,
      beside + (layout === "page" ? margins.left * PX_PER_TWIP * scale - TEXT_PADDING : 0)
    ),
  };
}

/** How much of a page its text has, and its margins, in px. */
export const pageRoom = ({ size, margins }: Pick<PageView, "size" | "margins">) => ({
  height: (size.h - margins.top - margins.bottom) * PX_PER_TWIP,
  between: (margins.top + margins.bottom) * PX_PER_TWIP + DESK,
  margins: { top: margins.top * PX_PER_TWIP, bottom: margins.bottom * PX_PER_TWIP },
});

/** All of an element but a band across it, for a clip. */
const around = (from: number, to: number) =>
  `polygon(evenodd, 0 0, 100% 0, 100% 100%, 0 100%, 0 0, 0 ${from}px, 100% ${from}px, 100% ${to}px, 0 ${to}px, 0 ${from}px)`;

/** A copy of what the editor drew, shown again on a page. */
const Copied = ({ of }: { of: HTMLElement }) => {
  const shown = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => shown.current?.replaceChildren(of.cloneNode(true)), [of]);
  return (
    <div
      ref={shown}
      className="whitespace-pre-wrap [font-family:var(--theme-body)] [word-break:break-word]"
    />
  );
};

/** What the text sits on: its pages, each a sheet with its margins, or the
 *  column it runs in. Around the text rather than on it, so the editor
 *  measures its own column as it does anywhere. */
export function PageSheet({
  view,
  laid: { pages, parts, setup: numbering },
  headers: { enabled, edited, open, close },
  fileName,
  onSheet,
  children,
}: {
  view: PageView;
  laid: Laid;
  headers: HeaderFooterEditing;
  fileName?: string;
  onSheet: (sheet: HTMLDivElement | null) => void;
  children: ReactNode;
}) {
  const { t, i18n } = useTranslation("editor");
  const { layout, size, margins, scale, setup, gridlines, grid, snap, column } = view;
  const spacings = useGridSpacings();
  const px = (twips: number) => `${twips * PX_PER_TWIP}px`;
  const { top, right, bottom, left } = margins;
  const { height } = pageRoom(view);
  // Laid out in the first effect, a page is there to write on before it.
  const areas: readonly PageArea[] = pages.length ? pages : [{ top: 0, height }];
  const last = areas[areas.length - 1];
  const [head, foot] = [top * PX_PER_TWIP, bottom * PX_PER_TWIP];
  // The first page's text starts under its margin and its header.
  const start = head + (areas[0].above ?? 0);
  const sheets = areas.map((area) => {
    const { above = 0, below = 0 } = area;
    return {
      ...area,
      above,
      below,
      sheetTop: start + area.top - above - head,
      sheetHeight: head + above + area.height + below + foot,
    };
  });
  const onPage = layout === "page";
  const quoted = (words: string | number) => JSON.stringify(String(words));
  const openAt = (event: MouseEvent<HTMLElement>) => {
    if (!onPage || !enabled || (event.target as Element).closest("[data-editing]")) return;
    const y = (event.clientY - event.currentTarget.getBoundingClientRect().top) / scale;
    const page = sheets.findIndex(
      ({ sheetTop, sheetHeight }) => y >= sheetTop && y <= sheetTop + sheetHeight
    );
    if (page < 0) return;
    const text = start + sheets[page].top;
    if (y < text) open("header", { page });
    else if (y > text + sheets[page].height) open("footer", { page });
  };
  const editing = edited && sheets[edited.page];
  // Where the one written in is: from its distance to the edge of the page, to
  // the text.
  const band =
    edited && editing
      ? edited.part === "header"
        ? { from: editing.sheetTop + HEADER_DISTANCE, to: start + editing.top }
        : {
            from: start + editing.top + editing.height,
            to: editing.sheetTop + editing.sheetHeight - HEADER_DISTANCE,
          }
      : null;
  return (
    <div
      ref={onSheet}
      onDoubleClick={openAt}
      data-gridlines={gridlines || undefined}
      data-pages={layout === "page" || undefined}
      // The words are the reader's: a browser splits them by the language
      // the page says they are in.
      lang={setup.hyphenate ? i18n.resolvedLanguage : undefined}
      className={cn(
        "relative grid grid-cols-1",
        (layout === "page" || column > 0) && "mx-auto",
        layout === "page" && "text-foreground"
      )}
      style={{
        zoom: scale === 1 ? undefined : scale,
        hyphens: setup.hyphenate ? "auto" : undefined,
        ["--page-break-label" as string]: JSON.stringify(t("page.break")),
        ["--field-filename" as string]: fileName ? quoted(fileName) : undefined,
        ...(layout === "page"
          ? {
              width: px(size.w),
              minHeight: start + last.top + last.height + (last.below ?? 0) + foot,
              padding: `${start}px ${px(right)} ${px(bottom)} ${px(left)}`,
              ["--field-numpages" as string]: pages.length ? quoted(pages.length) : undefined,
            }
          : { maxWidth: column || undefined }),
      }}
    >
      {layout === "page"
        ? sheets.map((sheet) => (
            <div
              key={sheet.top}
              data-page-sheet
              className="absolute inset-x-0 bg-background shadow-md"
              style={{
                top: sheet.sheetTop,
                height: sheet.sheetHeight,
                padding: `${head + sheet.above}px ${px(right)} 0 ${px(left)}`,
              }}
            >
              {grid === null ? null : (
                <PageGrid
                  step={spacings[grid].px}
                  width={(size.w - left - right) * PX_PER_TWIP}
                  height={sheet.height}
                  snap={snap}
                />
              )}
            </div>
          ))
        : null}
      {onPage
        ? sheets.map(({ sheetTop, sheetHeight }, index) =>
            (["header", "footer"] as const).map((part) => {
              const type = headerFooterOn(index, numbering);
              const copy = parts[`${part}-${type}`];
              if (!copy || (edited?.page === index && edited.part === part)) return null;
              return (
                <div
                  key={`${index}-${part}`}
                  data-page-part={part}
                  aria-hidden
                  inert
                  className={cn(
                    "pointer-events-none absolute z-2 select-none overflow-hidden",
                    part === "footer" && "-translate-y-full",
                    // Written in on their own, they step back from the text.
                    enabled && "opacity-60"
                  )}
                  style={{
                    top:
                      part === "header"
                        ? sheetTop + HEADER_DISTANCE
                        : sheetTop + sheetHeight - HEADER_DISTANCE,
                    left: px(left),
                    right: px(right),
                    // Cut off where it would run over the text.
                    maxHeight: Math.max(
                      0,
                      (part === "header" ? head : foot) - HEADER_DISTANCE + mostTaken(height)
                    ),
                    ["--field-page" as string]: quoted(numbering.start + index),
                  }}
                >
                  <Copied of={copy} />
                </div>
              );
            })
          )
        : null}
      {edited && editing ? (
        // Where the text starts or ends, and which header or footer this is.
        <div
          className="absolute inset-x-0 z-2 border-primary/60 border-t border-dashed"
          style={{
            top:
              edited.part === "header" ? start + editing.top : start + editing.top + editing.height,
          }}
        >
          <div
            className={cn(
              "absolute left-2 flex items-center gap-1 rounded-sm bg-accent pl-2 text-accent-foreground text-xs",
              edited.part === "header" ? "top-0.5" : "bottom-0.5"
            )}
          >
            {t(`headerFooter.${edited.part}On.${edited.pages}`)}
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="h-6 px-2 text-xs"
              onClick={close}
            >
              {t("headerFooter.close")}
            </Button>
          </div>
        </div>
      ) : null}
      {layout === "page"
        ? sheets.map(({ top: from, above, table }, index) =>
            table ? (
              // Over a table's lines between its pages: the end of one sheet
              // and the start of the next, closed and opened by its own line,
              // with its header rows again above the row it goes on with.
              <div
                key={from}
                aria-hidden
                inert
                className="pointer-events-none absolute z-1 overflow-hidden bg-muted"
                style={{
                  top: table.top + start,
                  left: table.left + left * PX_PER_TWIP,
                  width: table.width,
                  height: from + (table.header?.height ?? 0) - table.top,
                  // Open where a header or a footer is written in under it.
                  clipPath:
                    band &&
                    index === (edited?.part === "header" ? edited.page : (edited?.page ?? 0) + 1)
                      ? around(band.from - table.top - start, band.to - table.top - start)
                      : undefined,
                }}
              >
                <div
                  className="absolute -inset-x-2 top-0 bg-background shadow-md"
                  style={{
                    height:
                      sheets[index - 1].top +
                      sheets[index - 1].height +
                      sheets[index - 1].below +
                      foot -
                      table.top,
                    borderTop: table.line,
                  }}
                />
                <div
                  className="absolute -inset-x-2 bottom-0 bg-background"
                  style={{
                    height: head + above + (table.header?.height ?? 0),
                    borderBottom: table.line,
                  }}
                />
                {table.header ? (
                  <div
                    className={cn("absolute bottom-0", edited && "opacity-50")}
                    style={{ left: -table.header.scrolled }}
                  >
                    <Copied of={table.header.copy} />
                  </div>
                ) : null}
              </div>
            ) : null
          )
        : null}
      <div
        data-editing-part={edited?.part}
        className="relative grid min-w-0 grid-cols-1"
        style={
          band && edited
            ? {
                ["--part-top" as string]: `${(edited.part === "header" ? band.from : band.to) - start}px`,
                ["--part-height" as string]: `${Math.max(0, (edited.part === "header" ? head : foot) - HEADER_DISTANCE)}px`,
                ["--field-page" as string]: quoted(numbering.start + edited.page),
              }
            : undefined
        }
      >
        {children}
      </div>
    </div>
  );
}

const RULER_HEIGHT = 20;

/** Where the sheet is across the ruler, as it is scrolled and resized. */
const usePlace = (sheet: HTMLElement | null, ruler: HTMLElement | null) => {
  const [place, setPlace] = useState({ left: 0, width: 0 });
  useEffect(() => {
    if (!sheet || !ruler || typeof ResizeObserver === "undefined") return;
    const measure = () => {
      const at = sheet.getBoundingClientRect();
      const left = at.left - ruler.getBoundingClientRect().left;
      setPlace((was) =>
        was.left === left && was.width === at.width ? was : { left, width: at.width }
      );
    };
    const observer = new ResizeObserver(measure);
    for (const element of [sheet, ruler]) observer.observe(element);
    const { parentElement } = sheet;
    parentElement?.addEventListener("scroll", measure);
    return () => {
      observer.disconnect();
      parentElement?.removeEventListener("scroll", measure);
    };
  }, [sheet, ruler]);
  return place;
};

/** Word's ruler, over the page: the reader's unit counted both ways from the
 *  left margin, the margins shaded. */
export function Ruler({ view, sheet }: { view: PageView; sheet: HTMLElement | null }) {
  const unit = useLengthUnit();
  const [ruler, setRuler] = useState<HTMLElement | null>(null);
  const { left, width } = usePlace(sheet, ruler);
  const { layout, margins, scale } = view;
  const margin = (twips: number) => (layout === "page" ? twips * PX_PER_TWIP * scale : 0);
  const start = margin(margins.left);
  const end = width - margin(margins.right);
  // Four marks to the unit, the longer one at its half.
  const step = (unit.px * scale) / 4;
  const first = -Math.floor(start / step);
  const last = Math.floor((width - start) / step);
  return (
    <div ref={setRuler} aria-hidden className="h-5 overflow-hidden border-t">
      <svg
        width={width}
        height={RULER_HEIGHT}
        className="relative block text-2xs text-muted-foreground"
        style={{ left }}
      >
        <rect width={width} height={RULER_HEIGHT} className="fill-muted" />
        <rect
          x={start}
          width={Math.max(0, end - start)}
          height={RULER_HEIGHT}
          className="fill-background"
        />
        {Array.from({ length: Math.max(0, last - first + 1) }, (_, index) => {
          const mark = first + index;
          const x = start + mark * step;
          if (mark === 0) return null;
          if (mark % 4 === 0) {
            return (
              <text key={mark} x={x} y={14} textAnchor="middle" className="fill-current">
                {Math.abs(mark / 4)}
              </text>
            );
          }
          const half = mark % 2 === 0 ? 4 : 2;
          return (
            <path
              key={mark}
              d={`M${x} ${RULER_HEIGHT / 2 - half}v${half * 2}`}
              className="stroke-current"
            />
          );
        })}
      </svg>
    </div>
  );
}
