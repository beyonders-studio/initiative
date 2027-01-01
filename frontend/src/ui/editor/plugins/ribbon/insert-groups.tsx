import { DRAG_DROP_PASTE } from "@lexical/rich-text";
import {
  $createTextNode,
  $getSelection,
  $insertNodes,
  $isRangeSelection,
  type LexicalCommand,
} from "lexical";
import { type JSX, type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";

import { Checkbox } from "@/ui/checkbox";
import { DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator } from "@/ui/dropdown-menu";
import { useToolbarContext } from "@/ui/editor/context/toolbar-context";
import { useUpdateToolbarHandler } from "@/ui/editor/editor-hooks/use-update-toolbar";
import { INSERT_CALLOUT_COMMAND } from "@/ui/editor/extensions/callout-extension";
import { INSERT_EXCALIDRAW_COMMAND } from "@/ui/editor/extensions/excalidraw-extension";
import { $takesFootnote, INSERT_FOOTNOTE_COMMAND } from "@/ui/editor/extensions/footnote-extension";
import { INSERT_IMAGE_COMMAND } from "@/ui/editor/extensions/images-extension";
import { INSERT_SHAPE_COMMAND } from "@/ui/editor/extensions/shapes-extension";
import { INSERT_STATUS_COMMAND } from "@/ui/editor/extensions/status-extension";
import { dateFormats, writeDate } from "@/ui/editor/field-date";
import { CALLOUT_VARIANTS } from "@/ui/editor/nodes/callout-node";
import { CalloutIcon } from "@/ui/editor/plugins/callout-icon";
import { CodePickerPlugin } from "@/ui/editor/plugins/picker/code-picker-plugin";
import type { ComponentPickerOption } from "@/ui/editor/plugins/picker/component-picker-option";
import { DiagramPickerPlugin } from "@/ui/editor/plugins/picker/diagram-picker-plugin";
import { DividerPickerPlugin } from "@/ui/editor/plugins/picker/divider-picker-plugin";
import { QuotePickerPlugin } from "@/ui/editor/plugins/picker/quote-picker-plugin";
import { InsertSymbolGallery } from "@/ui/editor/plugins/picker/symbol-picker-plugin";
import {
  $insertField,
  HeaderFooterCommands,
  type HeaderFooterCommandsProps,
} from "@/ui/editor/plugins/ribbon/header-footer-groups";
import { type HostPicture, usePictureChoices } from "@/ui/editor/plugins/ribbon/picture-choices";
import { CommentButton } from "@/ui/editor/plugins/ribbon/review-groups";
import { InsertShapeGallery, takesShapes } from "@/ui/editor/plugins/toolbar/shapes-toolbar-plugin";
import {
  type HostAction,
  shortcutOf,
  useEmbedActions,
  useHostActions,
  useInsertTableDialog,
  useToggleLink,
} from "@/ui/editor/plugins/toolbar/toolbar-actions";
import {
  RibbonButton,
  RibbonChoices,
  type RibbonGroup,
  type RibbonLook,
  RibbonMenu,
  RibbonPanel,
  RibbonSubmenu,
  useRibbon,
} from "@/ui/ribbon";
import { RibbonIcon, type RibbonIconName } from "@/ui/ribbon-icons";
import { TableSizeGrid } from "@/ui/table-menu";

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
const PictureMenu = ({ from }: { from: readonly HostPicture[] }) => {
  const { t } = useTranslation("editor");
  const { activeEditor } = useToolbarContext();
  const choices = usePictureChoices(from, {
    // Stored and put in at the caret, as pictures pasted into the page are.
    onFiles: (files) => void activeEditor.dispatchCommand(DRAG_DROP_PASTE, files),
    onPicture: (picture) => void activeEditor.dispatchCommand(INSERT_IMAGE_COMMAND, picture),
  });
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
  look,
}: {
  look?: RibbonLook;
  icon: RibbonIconName;
  label: string;
  command: LexicalCommand<void>;
}) => {
  const { activeEditor } = useToolbarContext();
  return (
    <RibbonButton
      look={look}
      icon={<RibbonIcon name={icon} />}
      label={label}
      onClick={() => activeEditor.dispatchCommand(command, undefined)}
    />
  );
};

/** Word's Insert Footnote. */
const FootnoteButton = () => {
  const { t } = useTranslation("editor");
  const { activeEditor } = useToolbarContext();
  const [takes, setTakes] = useState(true);
  useUpdateToolbarHandler(() => setTakes($takesFootnote()));
  return (
    <RibbonButton
      icon={<RibbonIcon name="footnote" />}
      label={t("footnote")}
      disabled={!takes}
      title={takes ? undefined : t("footnoteNotHere")}
      onClick={() => activeEditor.dispatchCommand(INSERT_FOOTNOTE_COMMAND, undefined)}
    />
  );
};

/** What the host puts in: each at once, or from its choices. */
const HostInserts = ({ actions }: { actions: readonly HostAction[] }) =>
  useHostActions(actions).map(({ id, icon, label, choices, run }) =>
    choices ? (
      <RibbonMenu key={id} look="small" icon={icon} label={label}>
        <RibbonChoices choices={choices} />
      </RibbonMenu>
    ) : (
      <RibbonButton key={id} look="small" icon={icon} label={label} onClick={run} />
    )
  );

/** All of it in the host's menu, on a phone's one row. */
const LiveMenu = ({ actions, menu }: { actions: readonly HostAction[]; menu: HostInsertMenu }) => {
  const { t } = useTranslation("editor");
  const { activeEditor } = useToolbarContext();
  const pickers = useHostActions(menu.actions);
  const inserts = useHostActions(actions);
  return (
    <RibbonMenu look="icon" icon={menu.icon} label={menu.label}>
      {pickers.length > 0 && (
        <>
          <RibbonChoices choices={pickers} />
          <DropdownMenuSeparator />
        </>
      )}
      <RibbonChoices
        choices={[
          {
            id: "status",
            label: t("status"),
            icon: <RibbonIcon name="status" />,
            run: () => activeEditor.dispatchCommand(INSERT_STATUS_COMMAND, undefined),
          },
        ]}
      />
      {inserts.map((action) =>
        action.choices ? (
          <RibbonSubmenu key={action.id} icon={action.icon} label={action.label}>
            <RibbonChoices choices={action.choices} />
          </RibbonSubmenu>
        ) : (
          <RibbonChoices key={action.id} choices={[action]} />
        )
      )}
    </RibbonMenu>
  );
};

/** What stays up to date in the document, two rows of it, so all of it shows
 *  beside the other groups. */
const LiveInserts = ({
  actions,
  menu,
}: {
  actions: readonly HostAction[];
  menu?: HostInsertMenu;
}) => {
  const { t } = useTranslation("editor");
  const { compact } = useRibbon();
  if (compact && menu) return <LiveMenu actions={actions} menu={menu} />;
  const commands = (
    <>
      <Insert look="small" icon="status" label={t("status")} command={INSERT_STATUS_COMMAND} />
      <HostInserts actions={actions} />
    </>
  );
  return compact ? (
    commands
  ) : (
    <div className="grid grid-flow-col grid-rows-2 content-center gap-0.5">{commands}</div>
  );
};

/** In px, two lines of words with room around them. */
const TEXT_BOX = { width: 240, height: 80 };

const $insertWords = (words: string) => {
  const selection = $getSelection();
  if ($isRangeSelection(selection)) selection.insertText(words);
  else $insertNodes([$createTextNode(words)]);
};

/** Word's Date & Time: each way to write it, as it reads now, put in as words
 *  or as a date that keeps up with the day. */
const DateMenu = () => {
  const { t, i18n } = useTranslation("editor");
  const { activeEditor } = useToolbarContext();
  const [updates, setUpdates] = useState(false);
  const lang = i18n.resolvedLanguage ?? i18n.language;
  return (
    <RibbonSubmenu icon={<RibbonIcon name="date" className="size-4" />} label={t("blocks.date")}>
      <RibbonChoices
        choices={dateFormats(lang).map((format) => ({
          id: format,
          label: writeDate({ format, lang }),
          run: () =>
            activeEditor.update(() => {
              if (updates) $insertField("DATE", { format, lang });
              else $insertWords(writeDate({ format, lang }));
            }),
        }))}
      />
      <DropdownMenuSeparator />
      <DropdownMenuItem
        role="menuitemcheckbox"
        aria-checked={updates}
        onSelect={(event) => {
          event.preventDefault();
          setUpdates(!updates);
        }}
      >
        <Checkbox checked={updates} tabIndex={-1} aria-hidden className="pointer-events-none" />
        {t("blocks.dateUpdates")}
      </DropdownMenuItem>
    </RibbonSubmenu>
  );
};

/** What else goes in the text: a link, and the blocks that set some of it
 *  apart. */
const BlocksMenu = ({
  links,
  setIsLinkEditMode,
}: {
  links: readonly HostAction[];
  setIsLinkEditMode: (value: boolean) => void;
}) => {
  const { t } = useTranslation("editor");
  const { activeEditor, showModal } = useToolbarContext();
  const toggleLink = useToggleLink(setIsLinkEditMode);
  const recent = useHostActions(links);
  // What the `/` menu puts in, drawn as the ribbon's.
  const picked = (icon: RibbonIconName, { title, onSelect }: ComponentPickerOption) => ({
    id: icon,
    label: title,
    icon: <RibbonIcon name={icon} />,
    run: () => onSelect("", activeEditor, showModal),
  });
  return (
    <RibbonMenu icon={<RibbonIcon name="blocks" />} label={t("blocks.label")}>
      <RibbonSubmenu icon={<RibbonIcon name="link" className="size-4" />} label={t("menus.link")}>
        <div className="max-w-80">
          {recent.length ? (
            <>
              <DropdownMenuLabel>{t("linkTo.recent")}</DropdownMenuLabel>
              <div className="max-h-72 overflow-y-auto">
                <RibbonChoices choices={recent} />
              </div>
              <DropdownMenuSeparator />
            </>
          ) : null}
          <RibbonChoices
            choices={[
              {
                id: "address",
                icon: <RibbonIcon name="globe" />,
                label: `${t("linkTo.address")} (${shortcutOf("K")})`,
                note: t("linkTo.addressNote"),
                run: toggleLink,
              },
            ]}
          />
        </div>
      </RibbonSubmenu>
      <RibbonSubmenu icon={<RibbonIcon name="callout" className="size-4" />} label={t("callout")}>
        <div className="flex flex-col gap-1">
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
        </div>
      </RibbonSubmenu>
      <DropdownMenuSeparator />
      <RibbonChoices
        choices={[
          {
            id: "textBox",
            label: t("blocks.textBox"),
            icon: <RibbonIcon name="textBox" />,
            disabled: !takesShapes(activeEditor),
            // A shape with words in it, outlined and not filled.
            run: () =>
              activeEditor.dispatchCommand(INSERT_SHAPE_COMMAND, {
                shape: "rect",
                fill: "",
                outline: "gray",
                ...TEXT_BOX,
              }),
          },
          picked("quote", QuotePickerPlugin(t)),
          picked("codeBlock", CodePickerPlugin(t)),
          picked("diagram", DiagramPickerPlugin(t)),
          picked("divider", DividerPickerPlugin(t)),
        ]}
      />
      <DateMenu />
    </RibbonMenu>
  );
};

/** The host's own menu, which holds what it puts in where there is no room for
 *  a button each. */
export interface HostInsertMenu {
  label: string;
  icon: ReactNode;
  /** What is only in the menu, ahead of the rest. */
  actions: readonly HostAction[];
}

/** What the host offers to put in a document. */
export interface HostInsertActions {
  inserts: readonly HostAction[];
  insertMenu?: HostInsertMenu;
  /** Where else a picture can come from. */
  pictures: readonly HostPicture[];
  /** What a link can go to, ahead of an address typed. */
  links: readonly HostAction[];
}

/** `slim` for suggesting, which carries words: the symbols alone, and a
 *  comment. `comments` where the document takes comments on its words. */
export function useInsertGroups(
  { inserts, insertMenu, pictures, links }: HostInsertActions,
  setIsLinkEditMode: (value: boolean) => void,
  slim: boolean,
  headerFooter: HeaderFooterCommandsProps,
  comments: boolean
): RibbonGroup[] {
  const { t } = useTranslation("editor");
  const group = (
    id: "tables" | "illustrations" | "live" | "headerFooter" | "text" | "comments",
    node: JSX.Element
  ) => ({
    id,
    label: t(`ribbon.${id}`),
    node,
  });
  const commenting = comments ? [group("comments", <CommentButton />)] : [];
  if (slim) return [group("text", <SymbolPanel />), ...commenting];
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
    group("live", <LiveInserts actions={inserts} menu={insertMenu} />),
    group("headerFooter", <HeaderFooterCommands {...headerFooter} />),
    group(
      "text",
      <>
        <BlocksMenu links={links} setIsLinkEditMode={setIsLinkEditMode} />
        <FootnoteButton />
        <SymbolPanel />
      </>
    ),
    ...commenting,
  ];
}
