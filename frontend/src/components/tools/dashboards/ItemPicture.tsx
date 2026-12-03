import { useMemo } from "react";

import { FileType } from "@/api/generated/initiativeAPI.schemas";
import { useFile } from "@/hooks/useFiles";
import { resolveFileDownloadUrl } from "@/lib/uploadUrl";
import { parseScene, useDrawingPicture } from "@/ui/editor/editor-ui/excalidraw-component";
import type { ItemRef } from "@/ui/scene/sceneSpec";

/** A file's picture, which a widget's scene names: a whiteboard drawn as its
 *  export draws it, or a picture from the file's own download. Either way the
 *  reader's own access to the file decides. */
export function ItemPicture({ item }: { item: ItemRef }) {
  const { data: file } = useFile(item.kind === "file" ? item.id : null);
  const whiteboard = file?.file_type === FileType.excalidraw;
  const content = whiteboard ? file?.content : null;
  const drawing = useDrawingPicture(useMemo(() => parseScene(content), [content]));
  if (!file) return null;
  const src = whiteboard ? drawing : resolveFileDownloadUrl(item.id, item.community_id, true);
  return src ? (
    <img
      src={src}
      alt={file.name}
      className="mx-auto block max-h-full max-w-full object-contain"
      referrerPolicy="no-referrer"
      draggable={false}
    />
  ) : null;
}
