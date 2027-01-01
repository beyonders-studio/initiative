import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { PaintBucket } from "lucide-react";
import type { JSX } from "react";
import { useTranslation } from "react-i18next";

import type { CellStyle } from "@/ui/cell-format";
import {
  CellBorderControls,
  CellPlaceGrid,
  CellStyleGallery,
  ColorTrigger,
} from "@/ui/cell-format-controls";
import { useEditorValue } from "@/ui/editor/editor-hooks/use-editor-value";
import { PAGE_LIMITS } from "@/ui/editor/extensions/page-setup-extension";
import {
  $borderCells,
  $getCellStyle,
  $setCellStyle,
  previewCellStyle,
  previewTableFormat,
} from "@/ui/editor/extensions/table-cell-format-extension";
import {
  $columnWidths,
  $getAutoFit,
  $setAutoFit,
  $setColumnWidth,
  AUTO_FITS,
  type AutoFit,
} from "@/ui/editor/extensions/table-commands-extension";
import { $getTableFormat, $setTableFormat } from "@/ui/editor/extensions/table-style";
import {
  type EditorAction,
  type TableActionId,
  useTableActions,
} from "@/ui/editor/plugins/toolbar/toolbar-actions";
import { useLengthUnit } from "@/ui/lib/length";
import {
  RibbonButton,
  type RibbonButtonProps,
  RibbonChoices,
  RibbonField,
  type RibbonGroup,
  RibbonMenu,
  RibbonRows,
} from "@/ui/ribbon";
import { RibbonIcon, type RibbonIconName } from "@/ui/ribbon-icons";
import { $selectedCells, $selectedTable } from "@/ui/table-editing";
import { TableStyleGallery, TableSwitches } from "@/ui/table-style-controls";

/** The table's commands by id. One that cannot be used where the selection
 *  is, such as merging a single cell, is there but disabled. */
const useTableCommand = () => {
  const { t } = useTranslation("editor");
  const actions = new Map(
    useTableActions()
      ?.flat()
      .map((action) => [action.id, action])
  );
  return (id: TableActionId): EditorAction =>
    actions.get(id) ?? {
      id,
      label: t(`tableCommands.${id}`, { count: 1 }),
      disabled: true,
      run: () => undefined,
    };
};

const Command = ({
  action,
  icon,
  look,
}: {
  action: EditorAction;
  icon: RibbonIconName;
  look?: RibbonButtonProps["look"];
}) => (
  <RibbonButton
    icon={<RibbonIcon name={icon} />}
    label={action.label}
    look={look}
    disabled={action.disabled}
    onClick={action.run}
  />
);

/** The first selected cell's format, and what changes every selected cell's. */
const useCellFormat = () => {
  const [editor] = useLexicalComposerContext();
  const style = useEditorValue(editor, (): CellStyle => {
    const [first] = $selectedCells();
    return first ? $getCellStyle(first) : {};
  });
  const onChange = (patch: Partial<CellStyle>) =>
    editor.update(() => {
      for (const cell of $selectedCells()) $setCellStyle(cell, patch);
    });
  return { style, onChange };
};

/** The selected table's style, and what changes it. */
const useTableFormat = () => {
  const [editor] = useLexicalComposerContext();
  const format = useEditorValue(editor, () => {
    const selected = $selectedTable();
    return selected ? $getTableFormat(selected.table) : {};
  });
  const onChange = (patch: Parameters<typeof $setTableFormat>[1]) =>
    editor.update(() => {
      const selected = $selectedTable();
      if (selected) $setTableFormat(selected.table, patch);
    });
  return { format, onChange };
};

/** Word's Table Style Options. The headers are the cells' own, set as the
 *  table's menu sets them. */
const Options = () => {
  const command = useTableCommand();
  const { format, onChange } = useTableFormat();
  return (
    <TableSwitches
      format={format}
      onToggle={(part, on) => {
        if (part === "headerRow") command("headerRow").run();
        else if (part === "firstColumn") command("headerColumn").run();
        else onChange({ [part]: on });
      }}
    />
  );
};

const TableStyles = () => {
  const [editor] = useLexicalComposerContext();
  const { format, onChange } = useTableFormat();
  return (
    <TableStyleGallery
      // What a first style comes with, drawn on the tiles that offer it.
      format={format.style ? format : { ...format, rowStripes: true }}
      onPick={(style) => onChange({ style })}
      onPreview={(preview) => previewTableFormat(editor, preview)}
    />
  );
};

const CellStyles = () => {
  const { t } = useTranslation("editor");
  const [editor] = useLexicalComposerContext();
  const { style, onChange } = useCellFormat();
  return (
    <>
      <CellStyleGallery
        style={style}
        onChange={onChange}
        onPreview={(patch) => previewCellStyle(editor, patch)}
      />
      <ColorTrigger
        icon={<PaintBucket className="stroke-[1.5]" />}
        label={t("shading")}
        look="big"
        value={style.fill ?? ""}
        active={Boolean(style.fill)}
        alpha
        onPick={(fill) => onChange({ fill: fill || undefined })}
      />
    </>
  );
};

const Borders = () => {
  const [editor] = useLexicalComposerContext();
  return (
    <CellBorderControls
      onBorder={(preset, edge) => editor.update(() => $borderCells($selectedCells(), preset, edge))}
    />
  );
};

const RowsAndColumns = () => {
  const { t } = useTranslation("ui");
  const command = useTableCommand();
  return (
    <>
      <RibbonMenu icon={<RibbonIcon name="delete" />} label={t("delete")}>
        <RibbonChoices
          choices={(["deleteColumns", "deleteRows", "deleteTable"] as const).map(command)}
        />
      </RibbonMenu>
      <Command action={command("insertRowsAbove")} icon="insertAbove" />
      <Command action={command("insertRowsBelow")} icon="insertBelow" />
      <Command action={command("insertColumnsLeft")} icon="insertLeft" />
      <Command action={command("insertColumnsRight")} icon="insertRight" />
    </>
  );
};

const Merge = () => {
  const command = useTableCommand();
  return (
    <RibbonRows>
      <Command look="small" action={command("mergeCells")} icon="merge" />
      <Command look="small" action={command("unmergeCells")} icon="split" />
    </RibbonRows>
  );
};

const FIT_ICONS = {
  contents: "fitContents",
  window: "fitPage",
  fixed: "fixedWidth",
} as const satisfies Record<AutoFit, RibbonIconName>;

const CellSize = () => {
  const { t } = useTranslation("editor");
  const [editor] = useLexicalComposerContext();
  const command = useTableCommand();
  const unit = useLengthUnit();
  const now = useEditorValue(editor, () => {
    const selected = $selectedTable();
    return (
      selected && {
        fit: $getAutoFit(selected.table),
        width: $columnWidths(editor, selected.table)[selected.left] ?? 0,
      }
    );
  });
  const onTable = (change: (selected: NonNullable<ReturnType<typeof $selectedTable>>) => void) =>
    editor.update(() => {
      const selected = $selectedTable();
      if (selected) change(selected);
    });
  return (
    <>
      <RibbonMenu icon={<RibbonIcon name="fitContents" />} label={t("autoFit.label")}>
        <RibbonChoices
          choices={AUTO_FITS.map((fit) => ({
            id: fit,
            label: t(`autoFit.${fit}`),
            note: t(`autoFit.${fit}Note`),
            icon: <RibbonIcon name={FIT_ICONS[fit]} />,
            active: now?.fit === fit,
            run: () => onTable(({ table }) => $setAutoFit(editor, table, fit)),
          }))}
        />
      </RibbonMenu>
      <RibbonRows>
        <RibbonField
          icon={<RibbonIcon name="fixedWidth" />}
          label={t("formatPanel.width")}
          name={t("columnWidth")}
          value={(now?.width ?? 0) / unit.px}
          format={unit.format}
          step={unit.step}
          max={PAGE_LIMITS[1] / unit.twips}
          onChange={(width) =>
            onTable(({ table, left, right }) =>
              $setColumnWidth(editor, table, left, right, width * unit.px)
            )
          }
        />
        <Command look="small" action={command("distributeRows")} icon="evenRows" />
        <Command look="small" action={command("distributeColumns")} icon="evenColumns" />
      </RibbonRows>
    </>
  );
};

const Place = () => <CellPlaceGrid {...useCellFormat()} />;

const SortMenu = () => {
  const { t } = useTranslation("editor");
  const command = useTableCommand();
  return (
    <RibbonMenu icon={<RibbonIcon name="sort" />} label={t("sort")}>
      <RibbonChoices
        choices={[
          { ...command("sortAscending"), icon: <RibbonIcon name="sort" /> },
          { ...command("sortDescending"), icon: <RibbonIcon name="sortBack" /> },
        ]}
      />
    </RibbonMenu>
  );
};

/** The two tabs a table adds while the caret is in it. */
export function useTableGroups(): { design: RibbonGroup[]; layout: RibbonGroup[] } {
  const { t } = useTranslation(["editor", "ui"]);
  const group = (id: string, label: string, node: JSX.Element) => ({ id, label, node });
  return {
    design: [
      group("options", t("ribbon.options"), <Options />),
      group("tableStyles", t("ui:tableStyles.label"), <TableStyles />),
      group("cellStyles", t("ui:cellStyles.label"), <CellStyles />),
      group("borders", t("ui:cellFormat.borders"), <Borders />),
    ],
    layout: [
      group("rowsAndColumns", t("ribbon.rowsAndColumns"), <RowsAndColumns />),
      group("merge", t("ribbon.merge"), <Merge />),
      group("cellSize", t("ribbon.cellSize"), <CellSize />),
      group("place", t("ui:cellFormat.alignment"), <Place />),
      group("data", t("ribbon.data"), <SortMenu />),
    ],
  };
}
