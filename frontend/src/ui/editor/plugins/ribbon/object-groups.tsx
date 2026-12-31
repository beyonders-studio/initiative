import { useLexicalComposerContext } from "@lexical/react/LexicalComposerContext";
import { useExtensionDependency } from "@lexical/react/useExtensionComponent";
import { useExtensionSignalValue } from "@lexical/react/useExtensionSignalValue";
import { PaintBucket } from "lucide-react";
import { Fragment, lazy, Suspense } from "react";
import { useTranslation } from "react-i18next";

import { ColorTrigger } from "@/ui/cell-format-controls";
import { DropdownMenuLabel, DropdownMenuSeparator } from "@/ui/dropdown-menu";
import { useEditorValue } from "@/ui/editor/editor-hooks/use-editor-value";
import { EDIT_PICTURE_COMMAND } from "@/ui/editor/editor-ui/format-controls";
import { ImagesExtension } from "@/ui/editor/extensions/images-extension";
import { LayersExtension, type ObjectPanel } from "@/ui/editor/extensions/layers-extension";
import {
  $changeFormat,
  $isOneGroup,
  $objectFormat,
  $selectedObjects,
  type ObjectFormat,
} from "@/ui/editor/layers";
import { $isImageNode } from "@/ui/editor/nodes/image-node";
import { $isShapeNode } from "@/ui/editor/nodes/shape-node";
import {
  type ARRANGE_ACTIONS,
  type EditorAction,
  useAlignActions,
  useArrangeActions,
  useWrapActions,
} from "@/ui/editor/plugins/toolbar/toolbar-actions";
import { useLengthUnit } from "@/ui/lib/length";
import { isPresetShape } from "@/ui/preset-shapes";
import {
  RibbonButton,
  RibbonChoices,
  RibbonField,
  type RibbonGroup,
  RibbonMenu,
  RibbonPanel,
  RibbonRows,
} from "@/ui/ribbon";
import { RibbonIcon } from "@/ui/ribbon-icons";

const ShapeGallery = lazy(() =>
  import("@/ui/shape-gallery").then(({ ShapeGallery }) => ({ default: ShapeGallery }))
);

/** What is selected, as the tab needs it, and what changes all of it. */
const useSelectedObjects = () => {
  const [editor] = useLexicalComposerContext();
  const about = useEditorValue(editor, () => {
    const nodes = $selectedObjects(true);
    const [first] = nodes;
    return first
      ? {
          format: $objectFormat(editor, first),
          only: nodes.length === 1 ? first.getKey() : null,
          pictures: nodes.every($isImageNode),
          shapes: nodes.every($isShapeNode),
        }
      : null;
  });
  const change = (patch: Partial<ObjectFormat>) =>
    editor.update(() => {
      for (const node of $selectedObjects(true)) $changeFormat(editor, node, patch);
    });
  return { editor, about, change };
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

/** Word's Align: along an edge or a middle, or evenly spaced. */
const AlignMenu = ({ paged }: { paged: boolean }) => {
  const { t } = useTranslation("editor");
  const align = useAlignActions(paged);
  return (
    <RibbonMenu
      icon={<RibbonIcon name="align" />}
      label={t("align")}
      disabled={!align?.flat().some(({ disabled }) => !disabled)}
    >
      {align?.map((choices, index) => (
        <Fragment key={choices[0].id}>
          {index ? <DropdownMenuSeparator /> : null}
          <RibbonChoices choices={choices} />
        </Fragment>
      ))}
    </RibbonMenu>
  );
};

/** Opens a tab of the panel beside the page, or closes it from the one it is
 *  on. */
const PanelButton = ({ tab }: { tab: Exclude<ObjectPanel, "altText"> }) => {
  const { t } = useTranslation("editor");
  const { panel } = useExtensionDependency(LayersExtension).output;
  const open = useExtensionSignalValue(LayersExtension, "panel");
  const pressed = open === tab || (tab === "format" && open === "altText");
  return (
    <RibbonButton
      icon={<RibbonIcon name={tab === "layers" ? "layers" : "formatPanel"} />}
      label={t(tab === "layers" ? "arrange.layers" : "format")}
      pressed={pressed}
      onClick={() => {
        panel.value = pressed ? null : tab;
      }}
    />
  );
};

/** What puts pictures and shapes over, under and beside each other. */
export const Arrange = ({ paged }: { paged: boolean }) => {
  const { t } = useTranslation("editor");
  const [editor] = useLexicalComposerContext();
  const actions = useArrangeActions();
  const grouped = useEditorValue(editor, () => $isOneGroup($selectedObjects()));
  const command = (id: (typeof ARRANGE_ACTIONS)[number]): EditorAction =>
    actions?.find((action) => action.id === id) ?? {
      id,
      label: t(`arrange.${id}`),
      disabled: true,
      run: () => undefined,
    };
  const menu = (one: "forward" | "backward", all: "front" | "back") => (
    <RibbonMenu
      icon={<RibbonIcon name={one} />}
      label={command(one).label}
      disabled={command(one).disabled}
    >
      <RibbonChoices choices={[command(one), command(all)]} />
    </RibbonMenu>
  );
  const group = command(grouped ? "ungroup" : "group");
  return (
    <>
      <WrapMenu />
      {menu("forward", "front")}
      {menu("backward", "back")}
      <AlignMenu paged={paged} />
      <RibbonButton
        icon={<RibbonIcon name={grouped ? "ungroup" : "group"} />}
        label={group.label}
        disabled={group.disabled}
        onClick={group.run}
      />
      <PanelButton tab="layers" />
    </>
  );
};

const ShapeCommands = () => {
  const { t } = useTranslation("editor");
  const { about, change } = useSelectedObjects();
  const { fill = "", shape = "" } = about?.format ?? {};
  return (
    <>
      <ColorTrigger
        icon={<PaintBucket className="stroke-[1.5]" />}
        label={t("shapeFill")}
        look="big"
        value={fill}
        active={Boolean(fill)}
        disabled={!about}
        onPick={(picked) => change({ fill: picked })}
      />
      <RibbonPanel
        icon={<RibbonIcon name="shapes" />}
        label={t("changeShape")}
        disabled={!about}
        contentClassName="w-80"
      >
        {(close) => (
          <Suspense fallback={null}>
            <ShapeGallery
              value={isPresetShape(shape) ? shape : null}
              withOpen
              onPick={(picked) => {
                close();
                change({ shape: picked });
              }}
            />
          </Suspense>
        )}
      </RibbonPanel>
    </>
  );
};

const PictureCommands = () => {
  const { t } = useTranslation("editor");
  const { editor, about } = useSelectedObjects();
  const only = about?.only;
  return (
    <RibbonButton
      icon={<RibbonIcon name="crop" />}
      label={t("cropPicture")}
      title={t("editPicture")}
      disabled={!only}
      onClick={() => only && editor.dispatchCommand(EDIT_PICTURE_COMMAND, only)}
    />
  );
};

const SizeFields = () => {
  const { t } = useTranslation("editor");
  const { about, change } = useSelectedObjects();
  const unit = useLengthUnit();
  const { width = 0, height = 0, lockAspect } = about?.format ?? {};
  const field = (side: "width" | "height") => (
    <RibbonField
      icon={<RibbonIcon name={side === "width" ? "fixedWidth" : "fixedHeight"} />}
      label={t(`formatPanel.${side}`)}
      name={t(`formatPanel.${side}`)}
      value={(side === "width" ? width : height) / unit.px}
      format={unit.format}
      step={unit.step}
      max={10_000 / unit.px}
      disabled={!about?.only}
      onChange={(value) => {
        const px = value * unit.px;
        const ratio = width / height;
        change(
          side === "width"
            ? { width: px, ...(lockAspect ? { height: px / ratio } : {}) }
            : { height: px, ...(lockAspect ? { width: px * ratio } : {}) }
        );
      }}
    />
  );
  return (
    <RibbonRows>
      {field("width")}
      {field("height")}
    </RibbonRows>
  );
};

/** The tab for what is selected: a picture's or a shape's own commands, its
 *  place among the others, its size and the Format panel. Null with none. */
export function useObjectTab(paged: boolean): { label: string; groups: RibbonGroup[] } | null {
  const { t } = useTranslation("editor");
  const [editor] = useLexicalComposerContext();
  const canEdit = useExtensionDependency(ImagesExtension).config.useUpload() !== null;
  const kind = useEditorValue(editor, () => {
    const selected = $selectedObjects();
    if (!selected.length) return null;
    return selected.every($isImageNode)
      ? "picture"
      : selected.every($isShapeNode)
        ? "shape"
        : "both";
  });
  if (!kind) return null;
  const label = t(kind === "picture" ? "ribbon.picture" : "ribbon.shape");
  return {
    label,
    groups: [
      ...(kind === "shape" ? [{ id: "shape", label, node: <ShapeCommands /> }] : []),
      ...(kind === "picture" && canEdit
        ? [{ id: "picture", label, node: <PictureCommands /> }]
        : []),
      { id: "arrange", label: t("ribbon.arrange"), node: <Arrange paged={paged} /> },
      { id: "size", label: t("formatPanel.size"), node: <SizeFields /> },
      { id: "options", label: t("ribbon.options"), node: <PanelButton tab="format" /> },
    ],
  };
}
