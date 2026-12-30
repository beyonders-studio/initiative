import { EraserIcon, ListChevronsUpDownIcon } from "lucide-react";
import type { CSSProperties, JSX } from "react";
import { useTranslation } from "react-i18next";

import { DropdownMenuSeparator } from "@/ui/dropdown-menu";
import { useToolbarContext } from "@/ui/editor/context/toolbar-context";
import { BulletMenu } from "@/ui/editor/plugins/ribbon/bullet-menu";
import type { HostPicture } from "@/ui/editor/plugins/ribbon/picture-choices";
import { CodeLanguageToolbarPlugin } from "@/ui/editor/plugins/toolbar/code-language-toolbar-plugin";
import { useCurrentAlignment } from "@/ui/editor/plugins/toolbar/element-format-toolbar-plugin";
import { FontColorToolbarPlugin } from "@/ui/editor/plugins/toolbar/font-color-toolbar-plugin";
import { FontFamilyToolbarPlugin } from "@/ui/editor/plugins/toolbar/font-family-toolbar-plugin";
import { FontSizeToolbarPlugin } from "@/ui/editor/plugins/toolbar/font-size-toolbar-plugin";
import { ListStartItem } from "@/ui/editor/plugins/toolbar/list-start-item";
import { SpacingItems } from "@/ui/editor/plugins/toolbar/spacing-toolbar-plugin";
import {
  BLOCK_FORMAT_ORDER,
  type EditorAction,
  LIST_TYPES,
  useAlignmentActions,
  useBlockFormatActions,
  useClearFormatting,
  useIndentActions,
  useNumberFormatActions,
  useSubSuperActions,
  useTextFormatActions,
} from "@/ui/editor/plugins/toolbar/toolbar-actions";
import {
  RibbonButton,
  RibbonChoices,
  RibbonGallery,
  type RibbonGroup,
  RibbonMenu,
  RibbonRow,
  RibbonRows,
} from "@/ui/ribbon";

const Icons = ({ actions }: { actions: readonly EditorAction[] }) =>
  actions.map(({ id, icon, label, title, active, run }) => (
    <RibbonButton
      key={id}
      look="icon"
      icon={icon}
      label={label}
      title={title}
      pressed={active}
      onClick={run}
    />
  ));

/** `suggesting` leaves out clearing, which takes paragraphs' formatting too. */
const FontGroup = ({ suggesting = false }: { suggesting?: boolean }) => {
  const { t } = useTranslation("editor");
  const clearFormatting = useClearFormatting();
  return (
    <RibbonRows>
      <RibbonRow>
        <FontFamilyToolbarPlugin />
        <FontSizeToolbarPlugin />
      </RibbonRow>
      <RibbonRow>
        <Icons actions={useTextFormatActions()} />
        <Icons actions={useSubSuperActions()} />
        <FontColorToolbarPlugin highlight />
        <FontColorToolbarPlugin />
        {suggesting ? null : (
          <RibbonButton
            look="icon"
            icon={<EraserIcon />}
            label={t("clearFormatting")}
            onClick={clearFormatting}
          />
        )}
      </RibbonRow>
    </RibbonRows>
  );
};

const ParagraphGroup = ({ pictures }: { pictures: readonly HostPicture[] }) => {
  const { t } = useTranslation("editor");
  const lists = useBlockFormatActions(LIST_TYPES);
  const numberFormats = useNumberFormatActions();
  const [indent, outdent] = useIndentActions();
  const alignments = useAlignmentActions(useCurrentAlignment());
  return (
    <RibbonRows>
      <RibbonRow>
        <Icons actions={lists.slice(0, 1)} />
        <BulletMenu pictures={pictures} />
        <Icons actions={lists.slice(1, 2)} />
        <RibbonMenu
          look="icon"
          icon={null}
          label={t("numberFormats.label")}
          disabled={numberFormats.length === 0}
          className="-ml-1 min-w-5 px-0.5 has-[>svg]:px-0.5"
        >
          <RibbonChoices choices={numberFormats} />
          <DropdownMenuSeparator />
          <ListStartItem />
        </RibbonMenu>
        <Icons actions={[...lists.slice(2), outdent, indent]} />
      </RibbonRow>
      <RibbonRow>
        <Icons actions={alignments} />
        <RibbonMenu look="icon" icon={<ListChevronsUpDownIcon />} label={t("spacing.label")}>
          <SpacingItems />
        </RibbonMenu>
      </RibbonRow>
    </RibbonRows>
  );
};

const heading: CSSProperties = { fontFamily: "var(--theme-heading)" };
const body: CSSProperties = { fontFamily: "var(--theme-body)" };

/** Each text style as it looks on the page, small enough for a tile. */
const LOOKS: Record<string, [className: string, CSSProperties]> = {
  paragraph: ["text-sm", body],
  title: ["font-bold text-xl", heading],
  subtitle: ["text-base text-muted-foreground", heading],
  h1: ["font-semibold text-lg", heading],
  h2: ["font-semibold text-base", heading],
  h3: ["font-semibold text-sm", heading],
  h4: ["font-semibold text-sm", heading],
  h5: ["font-semibold text-xs", heading],
  h6: ["font-semibold text-muted-foreground text-xs", heading],
  quote: ["border-l-2 pl-2 text-sm italic", body],
  code: ["rounded-sm bg-muted px-1.5 py-0.5 font-mono text-xs", {}],
} satisfies Record<(typeof BLOCK_FORMAT_ORDER)[number], [string, CSSProperties]>;

const StylesGroup = () => {
  const { t } = useTranslation("editor");
  const styles = useBlockFormatActions(BLOCK_FORMAT_ORDER);
  return (
    <RibbonGallery
      label={t("textStyle")}
      beside={6}
      current={styles.find(({ active }) => active)?.label ?? t("blockNormal")}
      tiles={styles.map(({ id, label, active, run }) => {
        const [className, style] = LOOKS[id];
        return {
          id,
          label,
          active,
          // Picking the style a block has keeps it.
          run: active ? () => undefined : run,
          node: (
            <span className={`max-w-full truncate ${className}`} style={style}>
              {label}
            </span>
          ),
        };
      })}
    />
  );
};

/** Home: how words and paragraphs look. While suggesting, only what a
 *  suggestion carries; in a code block, the language it is written in.
 *  `pictures` is where the host keeps pictures, for a list's bullet. */
export function useHomeGroups(
  suggesting: boolean,
  pictures: readonly HostPicture[]
): RibbonGroup[] {
  const { t } = useTranslation("editor");
  const { blockType } = useToolbarContext();
  const group = (id: "font" | "paragraph" | "styles" | "code", node: JSX.Element) => ({
    id,
    label: t(`ribbon.${id}`),
    node,
  });
  if (suggesting) return [group("font", <FontGroup suggesting />)];
  if (blockType === "code") {
    return [group("code", <CodeLanguageToolbarPlugin />), group("styles", <StylesGroup />)];
  }
  return [
    group("font", <FontGroup />),
    group("paragraph", <ParagraphGroup pictures={pictures} />),
    group("styles", <StylesGroup />),
  ];
}
