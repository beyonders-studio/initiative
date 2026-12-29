import { useCallback } from "react";
import { useTranslation } from "react-i18next";

import { toast } from "@/lib/mascotToast";

/** Copies what a comment or a message says, for its menu's Copy text, and
 *  says whether it worked. */
export const useCopyText = () => {
  const { t } = useTranslation("common");
  return useCallback(
    async (text: string) => {
      try {
        await navigator.clipboard.writeText(text);
        toast.success(t("itemMenu.textCopied"));
      } catch {
        toast.error(t("itemMenu.textCopyFailed"));
      }
    },
    [t]
  );
};
