import { useTranslation } from "react-i18next";

import { host } from "@/ui/host";
import { usePhotoCapture } from "@/ui/image-picker";

export type PictureSource = "camera" | "library" | "computer";

/** Where this device has pictures: its camera and photos on the native app, and
 *  its files anywhere else. */
export const usePictureSources = (onFiles: (files: File[]) => void, multiple = true) => {
  const { t } = useTranslation("editor");
  const { capture } = usePhotoCapture((file) => onFiles([file]));
  const browse = () => {
    const input = document.createElement("input");
    input.type = "file";
    input.accept = "image/*";
    input.multiple = multiple;
    input.onchange = () => onFiles([...(input.files ?? [])]);
    input.click();
  };
  const from: PictureSource[] = host.camera ? ["camera", "library"] : ["computer"];
  return from.map((id) => ({
    id,
    label: t(`pictureFrom.${id}`),
    run: id === "computer" ? browse : () => void capture(id),
  }));
};
