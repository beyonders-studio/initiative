import { useExtensionDependency } from "@lexical/react/useExtensionComponent";
import { useTranslation } from "react-i18next";

import { useToolbarContext } from "@/ui/editor/context/toolbar-context";
import type { ShowModal } from "@/ui/editor/editor-hooks/use-modal";
import { ImagesExtension, type InsertImagePayload } from "@/ui/editor/extensions/images-extension";
import { host } from "@/ui/host";
import { usePhotoCapture } from "@/ui/image-picker";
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
  const { capture } = usePhotoCapture((file) => onFiles([file]));
  const browse = () => {
    const input = document.createElement("input");
    input.type = "file";
    input.accept = "image/*";
    input.multiple = multiple;
    input.onchange = () => onFiles([...(input.files ?? [])]);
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
  return [
    ...(stores ? device : []),
    ...from.map(({ run, ...choice }) => ({ ...choice, run: () => run(showModal, onPicture) })),
  ];
};
