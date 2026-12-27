import { useExtensionDependency } from "@lexical/react/useExtensionComponent";
import { DRAG_DROP_PASTE } from "@lexical/rich-text";
import type { LexicalCommand } from "lexical";
import type { JSX } from "react";
import { useTranslation } from "react-i18next";

import { DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator } from "@/ui/dropdown-menu";
import { useToolbarContext } from "@/ui/editor/context/toolbar-context";
import { INSERT_CALLOUT_COMMAND } from "@/ui/editor/extensions/callout-extension";
import { INSERT_EXCALIDRAW_COMMAND } from "@/ui/editor/extensions/excalidraw-extension";
import { ImagesExtension } from "@/ui/editor/extensions/images-extension";
import { INSERT_STATUS_COMMAND } from "@/ui/editor/extensions/status-extension";
import { CALLOUT_VARIANTS } from "@/ui/editor/nodes/callout-node";
import { CalloutIcon } from "@/ui/editor/plugins/callout-icon";
import { InsertSymbolGallery } from "@/ui/editor/plugins/picker/symbol-picker-plugin";
import { TableSizeGrid } from "@/ui/editor/plugins/table-plugin";
import { InsertShapeGallery, takesShapes } from "@/ui/editor/plugins/toolbar/shapes-toolbar-plugin";
import {
  type HostAction,
  shortcutOf,
  useEmbedActions,
  useHostActions,
  useInsertTableDialog,
  useToggleLink,
} from "@/ui/editor/plugins/toolbar/toolbar-actions";
import { host } from "@/ui/host";
import { usePhotoCapture } from "@/ui/image-picker";
import {
  RibbonButton,
  type RibbonChoice,
  RibbonChoices,
  type RibbonGroup,
  RibbonMenu,
  RibbonPanel,
} from "@/ui/ribbon";
import { RibbonIcon, type RibbonIconName } from "@/ui/ribbon-icons";

const TableMenu = () => {
  const { t } = useTranslation("editor");
  const { activeEditor } = useToolbarContext();
  const insertTable = useInsertTableDialog();
  return (
    <RibbonMenu icon={<RibbonIcon name="table" />} label={t("table")}>
      <TableSizeGrid editor={activeEditor} />
      <DropdownMenuItem onSelect={insertTable}>{t("tableGrid.custom")}</DropdownMenuItem>
    </RibbonMenu>
  );
};

/** Word's Insert Picture From: this device, then wherever the host keeps
 *  pictures. */
const PictureMenu = ({ from }: { from: readonly HostAction[] }) => {
  const { t } = useTranslation("editor");
  const { activeEditor } = useToolbarContext();
  const stores = useExtensionDependency(ImagesExtension).config.useUpload() !== null;
  // Stored and put in at the caret, as pictures pasted into the page are.
  const insert = (files: File[]) => activeEditor.dispatchCommand(DRAG_DROP_PASTE, files);
  const { capture } = usePhotoCapture((file) => void insert([file]));
  const browse = () => {
    const input = document.createElement("input");
    input.type = "file";
    input.accept = "image/*";
    input.multiple = true;
    input.onchange = () => insert([...(input.files ?? [])]);
    input.click();
  };
  const source = (id: "camera" | "library" | "computer", run: () => void): RibbonChoice => ({
    id,
    label: t(`pictureFrom.${id}`),
    note: id === "computer" ? t("pictureFrom.computerNote") : undefined,
    icon: <RibbonIcon name={id} />,
    run,
  });
  const device = host.camera
    ? (["camera", "library"] as const).map((id) => source(id, () => void capture(id)))
    : [source("computer", browse)];
  const choices = [...(stores ? device : []), ...useHostActions(from)];
  if (choices.length === 0) return null;
  return (
    <RibbonMenu icon={<RibbonIcon name="picture" />} label={t("picture")}>
      <DropdownMenuLabel>{t("pictureFrom.label")}</DropdownMenuLabel>
      <RibbonChoices choices={choices} />
    </RibbonMenu>
  );
};

const ShapesPanel = () => {
  const { t } = useTranslation("editor");
  const { activeEditor } = useToolbarContext();
  return (
    <RibbonPanel
      icon={<RibbonIcon name="shapes" />}
      label={t("shapes")}
      disabled={!takesShapes(activeEditor)}
    >
      {(close) => <InsertShapeGallery editor={activeEditor} onInserted={close} />}
    </RibbonPanel>
  );
};

const SymbolPanel = () => {
  const { t } = useTranslation("editor");
  const { activeEditor } = useToolbarContext();
  return (
    <RibbonPanel icon={<RibbonIcon name="symbol" />} label={t("symbol")}>
      {(close) => <InsertSymbolGallery editor={activeEditor} onInserted={close} />}
    </RibbonPanel>
  );
};

const VideoMenu = () => {
  const { t } = useTranslation("editor");
  return (
    <RibbonMenu icon={<RibbonIcon name="video" />} label={t("video")}>
      <RibbonChoices choices={useEmbedActions()} />
    </RibbonMenu>
  );
};

/** What goes in at once, with nothing to choose first. */
const Insert = ({
  icon,
  label,
  command,
}: {
  icon: RibbonIconName;
  label: string;
  command: LexicalCommand<void>;
}) => {
  const { activeEditor } = useToolbarContext();
  return (
    <RibbonButton
      icon={<RibbonIcon name={icon} />}
      label={label}
      onClick={() => activeEditor.dispatchCommand(command, undefined)}
    />
  );
};

/** What the host puts in: each at once, or from its choices. */
const HostInserts = ({ actions }: { actions: readonly HostAction[] }) =>
  useHostActions(actions).map(({ id, icon, label, choices, run }) =>
    choices ? (
      <RibbonMenu key={id} icon={icon} label={label}>
        <RibbonChoices choices={choices} />
      </RibbonMenu>
    ) : (
      <RibbonButton key={id} icon={icon} label={label} onClick={run} />
    )
  );

/** A link: to what the host offers, or to an address typed. */
const LinkCommand = ({
  to,
  setIsLinkEditMode,
}: {
  to: readonly HostAction[];
  setIsLinkEditMode: (value: boolean) => void;
}) => {
  const { t } = useTranslation("editor");
  const toggleLink = useToggleLink(setIsLinkEditMode);
  const recent = useHostActions(to);
  const link = {
    icon: <RibbonIcon name="link" />,
    label: t("menus.link"),
    title: `${t("menus.link")} (${shortcutOf("K")})`,
  };
  if (recent.length === 0) return <RibbonButton {...link} onClick={toggleLink} />;
  return (
    <RibbonMenu {...link} contentClassName="max-w-80">
      <DropdownMenuLabel>{t("linkTo.recent")}</DropdownMenuLabel>
      <div className="max-h-72 overflow-y-auto">
        <RibbonChoices choices={recent} />
      </div>
      <DropdownMenuSeparator />
      <RibbonChoices
        choices={[
          {
            id: "address",
            icon: <RibbonIcon name="globe" />,
            label: t("linkTo.address"),
            note: t("linkTo.addressNote"),
            run: toggleLink,
          },
        ]}
      />
    </RibbonMenu>
  );
};

const CalloutMenu = () => {
  const { t } = useTranslation("editor");
  const { activeEditor } = useToolbarContext();
  return (
    <RibbonMenu
      icon={<RibbonIcon name="callout" />}
      label={t("callout")}
      contentClassName="flex min-w-48 flex-col gap-1"
    >
      {CALLOUT_VARIANTS.map((variant) => (
        // Each drawn as the callout it makes.
        <DropdownMenuItem
          key={variant}
          data-callout={variant}
          className="border border-[color-mix(in_srgb,var(--callout-color)_35%,transparent)] bg-[color-mix(in_srgb,var(--callout-color)_10%,transparent)] focus:bg-[color-mix(in_srgb,var(--callout-color)_25%,transparent)]"
          onSelect={() => activeEditor.dispatchCommand(INSERT_CALLOUT_COMMAND, variant)}
        >
          <CalloutIcon variant={variant} className="text-(--callout-color)" />
          {t(`calloutKinds.${variant}`)}
        </DropdownMenuItem>
      ))}
    </RibbonMenu>
  );
};

/** What the host offers to put in a document. */
export interface HostInsertActions {
  inserts: readonly HostAction[];
  /** Where else a picture can come from. */
  pictures: readonly HostAction[];
  /** What a link can go to, ahead of an address typed. */
  links: readonly HostAction[];
}

/** `slim` for suggesting, which carries words: the symbols alone. */
export function useInsertGroups(
  { inserts, pictures, links }: HostInsertActions,
  setIsLinkEditMode: (value: boolean) => void,
  slim: boolean
): RibbonGroup[] {
  const { t } = useTranslation("editor");
  const group = (
    id: "tables" | "illustrations" | "live" | "text" | "symbols",
    node: JSX.Element
  ) => ({
    id,
    label: t(`ribbon.${id}`),
    node,
  });
  const symbols = group("symbols", <SymbolPanel />);
  if (slim) return [symbols];
  return [
    group("tables", <TableMenu />),
    group(
      "illustrations",
      <>
        <PictureMenu from={pictures} />
        <ShapesPanel />
        <Insert icon="drawing" label={t("drawing")} command={INSERT_EXCALIDRAW_COMMAND} />
        <VideoMenu />
      </>
    ),
    group(
      "live",
      <>
        <Insert icon="status" label={t("status")} command={INSERT_STATUS_COMMAND} />
        <HostInserts actions={inserts} />
      </>
    ),
    group(
      "text",
      <>
        <LinkCommand to={links} setIsLinkEditMode={setIsLinkEditMode} />
        <CalloutMenu />
      </>
    ),
    symbols,
  ];
}
