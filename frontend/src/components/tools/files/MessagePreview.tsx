import type { TFunction } from "i18next";
import { Loader2, Paperclip } from "lucide-react";
import { useTranslation } from "react-i18next";

import type { FilePreviewRead } from "@/api/generated/initiativeAPI.schemas";
import { useFilePreview } from "@/hooks/useFiles";
import { getErrorMessage } from "@/lib/errorMessage";
import { formatDateTime } from "@/ui/lib/formatDate";

/** Who an email is from and to, and when it was sent: the lines above it. */
export const messageFacts = (data: FilePreviewRead, t: TFunction<"files">) =>
  [
    [t("viewer.from"), data.sender],
    [t("viewer.to"), data.to],
    [t("viewer.cc"), data.cc],
    [t("viewer.sent"), data.sent_at ? formatDateTime(data.sent_at) : null],
  ].filter((fact): fact is [string, string] => Boolean(fact[1]));

/** What a saved email or web page shows. The page is whatever the file says,
 *  so its frame runs no scripts, and the page itself names what it may load:
 *  only what is written into it. */
export const MessagePreview = ({
  fileId,
  versionId,
  title,
}: {
  fileId: number;
  versionId: number;
  title: string;
}) => {
  const { t } = useTranslation("files");
  const { data, error } = useFilePreview(fileId, versionId);

  if (error) {
    return (
      <p role="alert" className="p-6 text-center text-muted-foreground text-sm">
        {getErrorMessage(error, "files:viewer.unknownFileType")}
      </p>
    );
  }
  if (!data) {
    return (
      <p
        role="status"
        className="flex items-center justify-center gap-2 p-6 text-muted-foreground text-sm"
      >
        <Loader2 className="h-4 w-4 animate-spin" />
        {t("viewer.loading")}
      </p>
    );
  }

  const facts = messageFacts(data, t);
  const attachments = data.attachments ?? [];

  return (
    <div>
      {data.subject || facts.length > 0 || attachments.length > 0 ? (
        <div className="space-y-2 border-b p-4 text-sm">
          {data.subject ? (
            <h3 className="wrap-anywhere font-semibold text-lg">{data.subject}</h3>
          ) : null}
          <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
            {facts.map(([label, value]) => (
              <div key={label} className="contents">
                <dt className="text-muted-foreground">{label}</dt>
                <dd className="wrap-anywhere">{value}</dd>
              </div>
            ))}
          </dl>
          {attachments.length > 0 ? (
            <div className="flex flex-wrap items-center gap-2">
              <Paperclip className="h-4 w-4 text-muted-foreground" aria-hidden />
              <span className="wrap-anywhere">{attachments.join(", ")}</span>
              <span className="text-muted-foreground">{t("viewer.attachmentsInDownload")}</span>
            </div>
          ) : null}
        </div>
      ) : null}
      <iframe
        srcDoc={data.html}
        className="w-full bg-white"
        style={{ height: "70vh", minHeight: 500 }}
        title={title}
        sandbox=""
        referrerPolicy="no-referrer"
      />
      <p className="border-t px-4 py-2 text-muted-foreground text-xs">
        {t("viewer.nothingLoaded")}
      </p>
    </div>
  );
};
