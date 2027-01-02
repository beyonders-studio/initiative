/**
 * What Initiative adds to a document's Insert tab: live chips, embeds and
 * widgets, where else a picture can come from, and what a link can go to.
 */

import { $createLinkNode, TOGGLE_LINK_COMMAND } from "@lexical/link";
import type { TFunction } from "i18next";
import { $createTextNode, $getSelection, $insertNodes, $isRangeSelection } from "lexical";
import { useTranslation } from "react-i18next";

import { SmartChipKind, SmartChipTone } from "@/api/generated/initiativeAPI.schemas";
import { $createEntityMentionNode } from "@/components/editor/nodes/entity-mention-node";
import {
  InsertImageFromFilesDialogBody,
  InsertImageUriDialogBody,
} from "@/components/editor/plugins/images-plugin";
import { LazyEmbedDialog } from "@/components/editor/plugins/lazy-embed-dialog";
import { SmartChipInsertDialog } from "@/components/editor/plugins/smart-chip-insert-dialog";
import { SMART_CHIP_MENU } from "@/components/editor/plugins/smart-chip-menu";
import { widgetInsertAction } from "@/components/editor/plugins/widget-plugin";
import { LogoOutlineIcon } from "@/components/icons/LogoIcon";
import { askForMention, useMentionPickers } from "@/components/mentions/pickers";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useServerUrl } from "@/hooks/useCopyLink";
import { useRecents } from "@/hooks/usePersonalItems";
import { renderRecentIcon } from "@/lib/recentIcon";
import { recentRoute } from "@/lib/recentRoute";
import { chipAspect, referenceRef, SMART_CHIP_KINDS } from "@/lib/smartChips";
import { CHIP_TONE_CLASSES } from "@/ui/editor/editor-ui/chip-tones";
import type { InsertImagePayload } from "@/ui/editor/extensions/images-extension";
import type { HostInsertMenu } from "@/ui/editor/plugins/ribbon/insert-groups";
import type { HostPicture } from "@/ui/editor/plugins/ribbon/picture-choices";
import type { HostAction } from "@/ui/editor/plugins/toolbar/toolbar-actions";
import { cn } from "@/ui/lib/utils";
import { RibbonIcon } from "@/ui/ribbon-icons";

/** The tone each chip's example is drawn in, where it is not a plain one. */
const SAMPLE_TONES: Partial<Record<SmartChipKind, SmartChipTone>> = {
  [SmartChipKind["task:status"]]: SmartChipTone.good,
  [SmartChipKind["task:due"]]: SmartChipTone.warn,
  [SmartChipKind["task:priority"]]: SmartChipTone.danger,
  [SmartChipKind["task:checklist"]]: SmartChipTone.good,
};

/** A link to a person or a thing by name, which the picker finds. */
export const useSmartLinkAction = (): HostAction => {
  const { t } = useTranslation("comments");
  const pickers = useMentionPickers();
  return {
    id: "smart-link",
    label: t("insertSmartLink"),
    icon: <RibbonIcon name="link" />,
    run: () => undefined,
    choices: pickers.map(({ id, trigger, label, Icon }) => ({
      id,
      label,
      icon: <Icon aria-hidden />,
      run: (editor) => askForMention(editor, trigger),
    })),
  };
};

/** A chip, an embed and a widget: what shows something of this initiative. */
export const insertActions = (
  t: TFunction<"editor">,
  initiativeId: number | null
): HostAction[] => [
  {
    id: "smart-chip",
    label: t("smartChips.insert"),
    icon: <RibbonIcon name="smartChip" />,
    run: () => undefined,
    choices: SMART_CHIP_KINDS.map((kind) => {
      const { icon, labelKey } = SMART_CHIP_MENU[kind];
      const label = t(labelKey as never) as string;
      return {
        id: kind,
        label,
        icon,
        // The chip it makes, with example words in it.
        sample: (
          <span
            className={cn(
              "rounded px-1.5 text-xs",
              CHIP_TONE_CLASSES[SAMPLE_TONES[kind] ?? SmartChipTone.neutral]
            )}
          >
            {t(`smartChips.samples.${chipAspect(kind)}` as never) as string}
          </span>
        ),
        run: (editor, showModal) =>
          showModal(label, (onClose) => (
            <SmartChipInsertDialog
              chipKind={kind}
              initiativeId={initiativeId}
              activeEditor={editor}
              onClose={onClose}
            />
          )),
      };
    }),
  },
  // A thing shown in full, or the tasks a filter matches: what `![[ ]]` and
  // the `/` menu's Embed make.
  {
    id: "reference-embed",
    label: t("embeds.insert"),
    icon: <RibbonIcon name="embed" />,
    run: (editor, showModal) =>
      showModal(t("embeds.insert"), (onClose) => (
        <LazyEmbedDialog activeEditor={editor} onClose={onClose} />
      )),
  },
  // A dashboard widget, set up with the dashboard's own picker and settings.
  widgetInsertAction(t),
];

/** What holds those on a phone. */
export const useInsertMenu = (): HostInsertMenu => {
  const { t } = useTranslation("comments");
  return { label: t("insertFromInitiative"), icon: <LogoOutlineIcon /> };
};

/** Where a picture can come from besides this device: the initiative's Files,
 *  for a page in one, and the web. */
export const pictureActions = (
  t: TFunction<"editor">,
  initiativeId: number | null
): HostPicture[] => {
  const from = (
    id: "initiative" | "web",
    icon: "files" | "globe",
    Body: (props: { onClick: (payload: InsertImagePayload) => void }) => React.JSX.Element
  ): HostPicture => ({
    id,
    label: t(`pictureFrom.${id}`),
    note: t(`pictureFrom.${id}Note`),
    icon: <RibbonIcon name={icon} />,
    run: (showModal, onPick) =>
      showModal(t("insertImage"), (onClose) => (
        <Body
          onClick={(payload) => {
            onPick(payload);
            onClose();
          }}
        />
      )),
  });
  return [
    ...(initiativeId === null
      ? []
      : [
          from("initiative", "files", (props) => (
            <InsertImageFromFilesDialogBody initiativeId={initiativeId} {...props} />
          )),
        ]),
    from("web", "globe", InsertImageUriDialogBody),
  ];
};

/**
 * What the reader opened last in this community, to link to. The words
 * selected become the link. With none selected, something of the document's
 * own initiative goes in as a reference, which follows its name, and anything
 * else as a link with its name.
 */
export const useLinkActions = (
  initiativeId: number | null,
  subject: string | null
): HostAction[] => {
  const communityId = useActiveCommunityId();
  const toUrl = useServerUrl();
  const { data: recents = [] } = useRecents();
  return recents.flatMap((item): HostAction[] => {
    const ref = referenceRef(item.entity_type, item.entity_id);
    // A page does not point at itself.
    if (item.community_id !== communityId || ref === subject) return [];
    return [
      {
        id: ref,
        label: item.name,
        icon: renderRecentIcon(item),
        run: (editor) =>
          editor.update(() => {
            const selection = $getSelection();
            const url = toUrl(recentRoute(item));
            if ($isRangeSelection(selection) && !selection.isCollapsed()) {
              editor.dispatchCommand(TOGGLE_LINK_COMMAND, url);
            } else if (initiativeId !== null && item.initiative_id === initiativeId) {
              $insertNodes([$createEntityMentionNode(item.entity_type, item.entity_id, item.name)]);
            } else {
              $insertNodes([$createLinkNode(url).append($createTextNode(item.name))]);
            }
          }),
      },
    ];
  });
};
