import { $isListNode } from "@lexical/list";
import { useExtensionDependency } from "@lexical/react/useExtensionComponent";
import { $getNodeByKey } from "lexical";
import { ImageIcon, OmegaIcon } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { DropdownMenuItem, DropdownMenuSeparator } from "@/ui/dropdown-menu";
import { useToolbarContext } from "@/ui/editor/context/toolbar-context";
import { useUpdateToolbarHandler } from "@/ui/editor/editor-hooks/use-update-toolbar";
import { ImagesExtension } from "@/ui/editor/extensions/images-extension";
import { $selectedBulletList, $selectedList } from "@/ui/editor/extensions/list-extension";
import { $bullet, $setBullet, type Bullet } from "@/ui/editor/nodes/list-markers";
import { SymbolGallery } from "@/ui/editor/plugins/picker/symbol-picker-plugin";
import { type HostPicture, usePictureChoices } from "@/ui/editor/plugins/ribbon/picture-choices";
import { $editFormatting } from "@/ui/editor/suggestions/suggestions-extension";
import { host } from "@/ui/host";
import { RibbonChoices, RibbonMenu, RibbonSubmenu } from "@/ui/ribbon";

/** Word's bullet library. The disc is the theme's own, which a list has until
 *  it is given another. */
const BULLETS = {
  disc: "•",
  circle: "◦",
  square: "▪",
  diamonds: "❖",
  arrow: "➢",
  check: "✓",
  dash: "–",
} as const;

/** The bullets a list can have, then a symbol or a picture for one of its own.
 *  Outside a bulleted list, picking one makes it. */
export function BulletMenu({ pictures }: { pictures: readonly HostPicture[] }) {
  const { t } = useTranslation("editor");
  const { activeEditor, showModal } = useToolbarContext();
  const upload = useExtensionDependency(ImagesExtension).config.useUpload();
  const [current, setCurrent] = useState<Bullet | null>(null);
  useUpdateToolbarHandler(() => {
    const list = $selectedList();
    setCurrent(list?.getListType() === "bullet" ? ($bullet(list) ?? BULLETS.disc) : null);
  });

  const mark = (bullet: Bullet | undefined) =>
    activeEditor.update(() => {
      $editFormatting(() => {
        const list = $selectedBulletList();
        if (list) $setBullet(list, bullet);
      });
    });
  const sources = usePictureChoices(pictures, {
    multiple: false,
    onPicture: ({ src }) => mark({ src }),
    onFiles: ([file]) => {
      if (!file || !upload) return;
      // The list it was picked for, wherever the caret is once it is stored.
      // Outside one, nothing changes until then.
      const key = activeEditor.read(() => {
        const list = $selectedList();
        return list?.getListType() === "bullet" ? list.getKey() : null;
      });
      upload(file).then(
        (src) =>
          activeEditor.update(() => {
            $editFormatting(() => {
              const list = key ? $getNodeByKey(key) : $selectedBulletList();
              if ($isListNode(list)) $setBullet(list, { src });
            });
          }),
        () => host.toast.error(t("pictureNotAdded"))
      );
    },
  });

  return (
    <RibbonMenu
      look="icon"
      icon={null}
      label={t("bullets.label")}
      className="-ml-1 min-w-5 px-0.5 has-[>svg]:px-0.5"
    >
      <RibbonChoices
        choices={(Object.keys(BULLETS) as (keyof typeof BULLETS)[]).map((id) => ({
          id,
          label: t(`bullets.${id}`),
          icon: (
            <span aria-hidden className="w-4 text-center text-base leading-none">
              {BULLETS[id]}
            </span>
          ),
          active: current === BULLETS[id],
          run: () => mark(id === "disc" ? undefined : BULLETS[id]),
        }))}
      />
      <DropdownMenuSeparator />
      <DropdownMenuItem
        onSelect={() =>
          showModal(t("bullets.symbolTitle"), (onClose) => (
            <SymbolGallery
              onPick={(symbol) => {
                mark(symbol);
                onClose();
              }}
            />
          ))
        }
      >
        <OmegaIcon />
        {t("bullets.symbol")}
      </DropdownMenuItem>
      {sources.length > 0 ? (
        <RibbonSubmenu icon={<ImageIcon />} label={t("picture")}>
          <RibbonChoices choices={sources} />
        </RibbonSubmenu>
      ) : null}
    </RibbonMenu>
  );
}
