import { useExtensionDependency } from "@lexical/react/useExtensionComponent";
import { useTranslation } from "react-i18next";

import { useToolbarContext } from "@/ui/editor/context/toolbar-context";
import type { ShowModal } from "@/ui/editor/editor-hooks/use-modal";
import { ImagesExtension, type InsertImagePayload } from "@/ui/editor/extensions/images-extension";
import { usePictureSources } from "@/ui/picture-sources";
import type { RibbonChoice } from "@/ui/ribbon";
import { RibbonIcon } from "@/ui/ribbon-icons";

/** Somewhere the host keeps pictures: it asks for one and gives it to
 *  `onPick`. */
export interface HostPicture extends Pick<RibbonChoice, "id" | "label" | "note" | "icon"> {
  run: (showModal: ShowModal, onPick: (picture: InsertImagePayload) => void) => void;
}

/** Where a picture can come from: this device, where the host stores what it
 *  sends, then wherever the host keeps pictures. */
export const usePictureChoices = (
  from: readonly HostPicture[],
  {
    multiple = true,
    onFiles,
    onPicture,
  }: {
    multiple?: boolean;
    onFiles: (files: File[]) => void;
    onPicture: (picture: InsertImagePayload) => void;
  }
): RibbonChoice[] => {
  const { t } = useTranslation("editor");
  const { showModal } = useToolbarContext();
  const stores = useExtensionDependency(ImagesExtension).config.useUpload() !== null;
  const device = usePictureSources(onFiles, multiple).map((source) => ({
    ...source,
    note: source.id === "computer" ? t("pictureFrom.computerNote") : undefined,
    icon: <RibbonIcon name={source.id} />,
  }));
  return [
    ...(stores ? device : []),
    ...from.map(({ run, ...choice }) => ({ ...choice, run: () => run(showModal, onPicture) })),
  ];
};
