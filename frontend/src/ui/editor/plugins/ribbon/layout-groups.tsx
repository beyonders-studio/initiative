import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import type { JSX } from "react";
import { useTranslation } from "react-i18next";

import { DropdownMenuLabel } from "@/ui/dropdown-menu";
import { useToolbarContext } from "@/ui/editor/context/toolbar-context";
import { useEditorValue } from "@/ui/editor/editor-hooks/use-editor-value";
import {
  $canBreakColumn,
  $insertColumnBreak,
  $insertPageBreak,
  $setHyphenation,
  $setPage,
  MARGIN_PRESETS,
  marginsNamed,
  PAPERS,
  type PageSize,
  type PaperName,
  paperOf,
  turned,
} from "@/ui/editor/extensions/page-setup-extension";
import {
  $leftIndent,
  $selectedTextBlocks,
  $setIndent,
  $setSpacing,
  PT_PER_PX,
  SPACING_LIMITS,
} from "@/ui/editor/extensions/paragraph-spacing-extension";
import type { PageView } from "@/ui/editor/page-view";
import { $caretSpacing } from "@/ui/editor/plugins/toolbar/spacing-toolbar-plugin";
import { useColumnActions, useWrapActions } from "@/ui/editor/plugins/toolbar/toolbar-actions";
import { useLengthUnit } from "@/ui/lib/length";
import { RibbonChoices, RibbonField, type RibbonGroup, RibbonMenu, RibbonRows } from "@/ui/ribbon";
import { RibbonIcon, TwoTone } from "@/ui/ribbon-icons";

/** Lines of text at these heights, `width` long from `x`. */
const lines = (x: number, width: number, heights: readonly number[]) =>
  heights.map((y) => `M${x} ${y}h${width}`).join("");

/** A page of a size, in the middle of a 24px drawing. */
const pageOf = (width: number, height: number) =>
  `M${12 - width / 2} ${12 - height / 2}h${width}v${height}h${-width}z`;

/** Columns of text with the widths of a grid template. */
const ColumnsIcon = ({ template }: { template: string }) => {
  const shares = template.split(" ").map(Number.parseFloat);
  const gap = 2;
  const share = (20 - gap * (shares.length - 1)) / shares.reduce((total, each) => total + each, 0);
  let x = 2;
  const text = shares.map((each) => {
    const column = lines(x, each * share, [4, 8, 12, 16, 20]);
    x += each * share + gap;
    return column;
  });
  return <TwoTone thing="" act={text.join("")} />;
};

const PageSetupGroup = ({ view }: { view: PageView }) => {
  const { t } = useTranslation("editor");
  const [editor] = useLexicalComposerContext();
  const unit = useLengthUnit();
  const columns = useColumnActions() ?? [];
  const canBreakColumn = useEditorValue(editor, $canBreakColumn);
  const { setup, size, paper } = view;
  const length = (twips: number) => unit.format(twips / unit.twips);

  // The page is shown as it is set, where there is the width for one.
  const setPage = (change: Parameters<typeof $setPage>[0]) => {
    editor.update(() => $setPage(change, paper));
    if (!view.narrow) view.setLayout("page");
  };

  // The reader's own papers first: A4 and its kin, or Letter and its.
  const names = Object.keys(PAPERS) as PaperName[];
  const metric = names.indexOf("a4");
  const papers =
    paperOf(paper) === "a4" ? [...names.slice(metric), ...names.slice(0, metric)] : names;
  const named = setup.margins && marginsNamed(setup.margins);
  const orientation = (landscape: boolean) => {
    const page: PageSize = turned(size, landscape);
    return {
      id: landscape ? "landscape" : "portrait",
      label: t(`page.${landscape ? "landscape" : "portrait"}`),
      icon: landscape ? (
        <TwoTone thing={pageOf(20, 14)} act={lines(5, 14, [9, 12.5, 16])} />
      ) : (
        <TwoTone thing={pageOf(14, 20)} act={lines(8, 8, [7, 11, 15])} />
      ),
      active: setup.size !== undefined && landscape === (setup.size.orient === "landscape"),
      run: () => setPage({ size: page }),
    };
  };

  return (
    <>
      <RibbonMenu icon={<RibbonIcon name="margins" />} label={t("page.margins")}>
        <RibbonChoices
          large
          choices={(Object.keys(MARGIN_PRESETS) as (keyof typeof MARGIN_PRESETS)[]).map((name) => {
            const margins = MARGIN_PRESETS[name];
            const [side, end] = [margins.left / 480, margins.top / 480];
            return {
              id: name,
              label: t(`page.marginsNamed.${name}`),
              note:
                margins.top === margins.left
                  ? t("page.everySide", { size: length(margins.top) })
                  : t("page.endsAndSides", {
                      ends: length(margins.top),
                      sides: length(margins.left),
                    }),
              icon: (
                <TwoTone
                  thing="M4 1.5h16v21H4z"
                  act={`M${4 + side} 1.5v21M${20 - side} 1.5v21M4 ${1.5 + end}h16M4 ${22.5 - end}h16`}
                />
              ),
              active: named === name,
              run: () => setPage({ margins }),
            };
          })}
        />
      </RibbonMenu>
      <RibbonMenu icon={<RibbonIcon name="orientation" />} label={t("page.orientation")}>
        <RibbonChoices large choices={[orientation(false), orientation(true)]} />
      </RibbonMenu>
      <RibbonMenu icon={<RibbonIcon name="paper" />} label={t("page.size")}>
        <RibbonChoices
          large
          choices={papers.map((name) => {
            const { w, h } = PAPERS[name];
            return {
              id: name,
              label: t(`page.papers.${name}`),
              note: `${length(w)} × ${length(h)}`,
              icon: <TwoTone thing={pageOf(w / 1200, h / 1200)} act="" />,
              active: setup.size !== undefined && paperOf(setup.size) === name,
              run: () => setPage({ size: turned(PAPERS[name], size.orient === "landscape") }),
            };
          })}
        />
      </RibbonMenu>
      <RibbonMenu icon={<RibbonIcon name="columns" />} label={t("columnsLayout")}>
        <RibbonChoices
          large
          choices={columns.map((action) => ({
            ...action,
            icon: <ColumnsIcon template={action.id} />,
          }))}
        />
      </RibbonMenu>
      <RibbonRows>
        <RibbonMenu look="small" icon={<RibbonIcon name="pageBreak" />} label={t("page.breaks")}>
          <RibbonChoices
            choices={[
              {
                id: "page",
                label: t("page.break"),
                note: t("page.breakNote"),
                icon: <RibbonIcon name="pageBreak" />,
                run: () => editor.update($insertPageBreak),
              },
              {
                id: "column",
                label: t("page.columnBreak"),
                note: t("page.columnBreakNote"),
                icon: <RibbonIcon name="columnBreak" />,
                disabled: !canBreakColumn,
                run: () => editor.update($insertColumnBreak),
              },
            ]}
          />
        </RibbonMenu>
        <RibbonMenu
          look="small"
          icon={
            <span aria-hidden className="text-primary text-xs">
              a‑b
            </span>
          }
          label={t("page.hyphenation")}
        >
          <RibbonChoices
            choices={([false, true] as const).map((hyphenate) => ({
              id: String(hyphenate),
              label: t(hyphenate ? "page.hyphenate" : "page.noHyphens"),
              note: t(hyphenate ? "page.hyphenateNote" : "page.noHyphensNote"),
              active: setup.hyphenate === hyphenate,
              run: () => editor.update(() => $setHyphenation(hyphenate)),
            }))}
          />
        </RibbonMenu>
      </RibbonRows>
    </>
  );
};

/** Word's Indent and Spacing boxes, for each paragraph the selection touches. */
const ParagraphGroup = () => {
  const { t } = useTranslation("editor");
  const { activeEditor } = useToolbarContext();
  const unit = useLengthUnit();
  const now = useEditorValue(activeEditor, () => {
    const caret = $caretSpacing(activeEditor);
    return (
      caret && {
        indentLeft: $leftIndent(caret.block),
        indentRight: caret.own.indentRight ?? 0,
        spaceBefore: caret.drawn.spaceBefore,
        spaceAfter: caret.drawn.spaceAfter,
      }
    );
  });
  const set = (change: (block: ReturnType<typeof $selectedTextBlocks>[number]) => void) =>
    activeEditor.update(() => $selectedTextBlocks().forEach(change));
  const indent = (key: "indentLeft" | "indentRight", side: "left" | "right") => (
    <RibbonField
      icon={<RibbonIcon name={key} />}
      label={t(`page.${side}`)}
      name={t(`page.${key}`)}
      value={(now?.[key] ?? 0) / unit.px}
      format={unit.format}
      step={unit.step}
      max={SPACING_LIMITS[key][1] / unit.px}
      disabled={!now}
      onChange={(value) => set((block) => $setIndent(block, side, Math.round(value * unit.px)))}
    />
  );
  const spacing = (key: "spaceBefore" | "spaceAfter", side: "before" | "after") => (
    <RibbonField
      icon={<RibbonIcon name={key} />}
      label={t(`page.${side}`)}
      name={t(`spacing.${key}`)}
      value={Math.round((now?.[key] ?? 0) * PT_PER_PX)}
      format={(points) => t("outlinePoints", { points })}
      step={2}
      max={SPACING_LIMITS[key][1] * PT_PER_PX}
      disabled={!now}
      onChange={(points) =>
        set((block) => $setSpacing(block, { [key]: Math.round(points / PT_PER_PX) }))
      }
    />
  );
  return (
    <>
      <RibbonRows>
        {indent("indentLeft", "left")}
        {indent("indentRight", "right")}
      </RibbonRows>
      <RibbonRows>
        {spacing("spaceBefore", "before")}
        {spacing("spaceAfter", "after")}
      </RibbonRows>
    </>
  );
};

/** Word's Wrap Text, while a picture or a shape is selected, saying why where
 *  it can only be in line. */
const WrapMenu = () => {
  const { t } = useTranslation("editor");
  const wrap = useWrapActions();
  return (
    <RibbonMenu
      icon={<RibbonIcon name="wrap" />}
      label={t("wrap.command")}
      title={wrap ? undefined : t("wrap.selectFirst")}
      disabled={!wrap}
    >
      {wrap?.[0]?.disabled ? (
        <DropdownMenuLabel className="max-w-60 font-normal text-muted-foreground text-xs">
          {t("wrap.nested")}
        </DropdownMenuLabel>
      ) : null}
      <RibbonChoices choices={wrap ?? []} />
    </RibbonMenu>
  );
};

/** Layout: the page, and how paragraphs and pictures sit on it. */
export function useLayoutGroups(view: PageView): RibbonGroup[] {
  const { t } = useTranslation("editor");
  const group = (id: "pageSetup" | "paragraph" | "arrange", node: JSX.Element) => ({
    id,
    label: t(`ribbon.${id}`),
    node,
  });
  return [
    group("pageSetup", <PageSetupGroup view={view} />),
    group("paragraph", <ParagraphGroup />),
    group("arrange", <WrapMenu />),
  ];
}
