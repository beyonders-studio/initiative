import type { LexicalEditor } from "lexical";
import { type ReactNode, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { useEditorValue } from "@/ui/editor/editor-hooks/use-editor-value";
import {
  $getPageSetup,
  NORMAL_MARGINS,
  PAPERS,
  type PageMargins,
  type PageSetup,
  type PageSize,
} from "@/ui/editor/extensions/page-setup-extension";
import type { PageArea } from "@/ui/editor/page-flow";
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
  gridlines: boolean;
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
  const { zoom } = kept;
  return {
    ruler: kept.ruler === true,
    gridlines: kept.gridlines !== false,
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
  /** How far in from the left of the text's area its column starts. */
  inset: number;
}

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
    inset: beside + (layout === "page" ? margins.left * PX_PER_TWIP * scale : 0),
  };
}

/** How much of a page its text has, and how far the next page's starts below
 *  it: past both margins and the desk between the sheets. */
export const pageRoom = ({ size, margins }: Pick<PageView, "size" | "margins">) => ({
  height: (size.h - margins.top - margins.bottom) * PX_PER_TWIP,
  between: (margins.top + margins.bottom) * PX_PER_TWIP + DESK,
});

/** What the text sits on: its pages, each a sheet with its margins, or the
 *  column it runs in. Around the text rather than on it, so the editor
 *  measures its own column as it does anywhere. */
export function PageSheet({
  view,
  pages,
  onSheet,
  children,
}: {
  view: PageView;
  pages: readonly PageArea[];
  onSheet: (sheet: HTMLDivElement | null) => void;
  children: ReactNode;
}) {
  const { t, i18n } = useTranslation("editor");
  const { layout, size, margins, scale, setup, gridlines, column } = view;
  const px = (twips: number) => `${twips * PX_PER_TWIP}px`;
  const { top, right, bottom, left } = margins;
  const { height } = pageRoom(view);
  // Laid out in the first effect, a page is there to write on before it.
  const sheets = pages.length ? pages : [{ top: 0, height }];
  const last = sheets[sheets.length - 1];
  const ends = (top + bottom) * PX_PER_TWIP;
  return (
    <div
      ref={onSheet}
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
        ...(layout === "page"
          ? {
              width: px(size.w),
              minHeight: last.top + last.height + ends,
              padding: [top, right, bottom, left].map(px).join(" "),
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
              style={{ top: sheet.top, height: sheet.height + ends }}
            />
          ))
        : null}
      {layout === "page"
        ? sheets.map(({ top: start, table }, index) =>
            table ? (
              // Over a table's lines between its pages: the end of one sheet
              // and the start of the next, closed and opened by its own line,
              // with its header rows again above the row it goes on with.
              <div
                key={start}
                aria-hidden
                inert
                className="pointer-events-none absolute z-1 overflow-hidden bg-muted"
                style={{
                  top: table.top + top * PX_PER_TWIP,
                  left: table.left + left * PX_PER_TWIP,
                  width: table.width,
                  height: start + (table.header?.height ?? 0) - table.top,
                }}
              >
                <div
                  className="absolute -inset-x-2 top-0 bg-background shadow-md"
                  style={{
                    height:
                      sheets[index - 1].top +
                      sheets[index - 1].height +
                      bottom * PX_PER_TWIP -
                      table.top,
                    borderTop: table.line,
                  }}
                />
                <div
                  className="absolute -inset-x-2 bottom-0 bg-background"
                  style={{
                    height: top * PX_PER_TWIP + (table.header?.height ?? 0),
                    borderBottom: table.line,
                  }}
                />
                {table.header ? (
                  <div
                    ref={(shown) =>
                      shown?.replaceChildren(table.header?.copy.cloneNode(true) ?? "")
                    }
                    className="absolute bottom-0 [font-family:var(--theme-body)]"
                    style={{ left: -table.header.scrolled }}
                  />
                ) : null}
              </div>
            ) : null
          )
        : null}
      <div className="relative grid min-w-0 grid-cols-1">{children}</div>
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
