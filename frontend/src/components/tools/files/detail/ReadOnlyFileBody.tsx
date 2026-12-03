import { Loader2 } from "lucide-react";
import { Suspense, useMemo } from "react";
import { useTranslation } from "react-i18next";

import { type FileRead, ItemMode } from "@/api/generated/initiativeAPI.schemas";
import type { CellTints } from "@/components/tools/history/bodies";
import { useCollaboration } from "@/hooks/useCollaboration";
import { FileThemeProvider } from "@/ui/theme";

import { fileBody } from "./fileBodies";

const ignore = () => {};

/** Whether a file reads best across a wide column: everything that is not
 * written prose. */
export const isWideFile = (file: FileRead | undefined) =>
  file !== undefined && !fileBody(file.file_type).prose;

/**
 * A file shown where it does not live (a wiki, a file field), drawn by the
 * body its own page draws it with — a file in its viewer, a whiteboard on its
 * canvas, a spreadsheet in its grid — and never edited there. Writing happens
 * at the file's own address, so the body joins no room and its edits go
 * nowhere. A document or a spreadsheet is drawn in its theme, as there.
 */
export const ReadOnlyFileBody = ({
  file,
  className,
  marks,
}: {
  file: FileRead;
  className?: string;
  /** A spreadsheet's cells tinted where they changed, in the colour of
   *  whoever changed them: a version of it, as its history shows it. */
  marks?: CellTints | null;
}) => {
  // What the file page holds for a body that joins no room.
  const { t } = useTranslation("files");
  const collaboration = useCollaboration({ socketPath: null, enabled: false });
  const { Body, saved, themed } = fileBody(file.file_type);
  const content = useMemo(() => saved(file), [saved, file]);
  const body = (
    <Body
      key={file.id}
      file={file}
      saved={content}
      canEdit={false}
      mode={ItemMode.viewing}
      onModeChange={ignore}
      collaboration={collaboration}
      live={false}
      settled
      title={file.name}
      className={className}
      compact
      onChange={ignore}
      marks={marks}
    />
  );

  return (
    <Suspense
      fallback={
        <div className="flex h-96 items-center justify-center">
          <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
        </div>
      }
    >
      {themed ? (
        // Its variables reach the body without a box of its own in the layout.
        <FileThemeProvider theme={file.theme} brandName={t("theme.brand")} className="contents">
          {body}
        </FileThemeProvider>
      ) : (
        body
      )}
    </Suspense>
  );
};
