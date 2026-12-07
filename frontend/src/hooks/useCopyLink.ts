import { useCallback } from "react";
import { useTranslation } from "react-i18next";

import { useServer } from "@/hooks/useServer";
import { toast } from "@/lib/mascotToast";

/**
 * One of the app's routes as a link on the server the app is signed in to
 * rather than wherever the app itself is served from, so it opens the same
 * page in a browser or another app.
 */
export const useServerUrl = () => {
  const { getServerOrigin } = useServer();
  return useCallback(
    (path: string) => new URL(path, getServerOrigin() ?? window.location.origin).toString(),
    [getServerOrigin]
  );
};

/** Copies a link to one of the app's routes ({@link useServerUrl}), and says
 *  whether it worked. */
export const useCopyLink = () => {
  const { t } = useTranslation("common");
  const toUrl = useServerUrl();

  return useCallback(
    async (path: string) => {
      try {
        await navigator.clipboard.writeText(toUrl(path));
        toast.success(t("pageLinkCopied"));
      } catch {
        toast.error(t("pageLinkCopyFailed"));
      }
    },
    [toUrl, t]
  );
};
