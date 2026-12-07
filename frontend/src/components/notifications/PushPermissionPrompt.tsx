import { X } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { useAuth } from "@/hooks/useAuth";
import { useFirstOpenTask } from "@/hooks/useOpenTaskCount";
import { usePushNotifications } from "@/hooks/usePushNotifications";
import { getItem, setItem } from "@/lib/storage";
import { Button } from "@/ui/button";

const DISMISS_STORAGE_KEY = "push-prompt-dismissed";

/**
 * On a phone, asks to send notifications once the reader has a task somebody
 * gave them: the moment the reason is plain. Dismissed, it stays away on this
 * device.
 */
export const PushPermissionPrompt = () => {
  const { permissionStatus, requestPermission, isSupported } = usePushNotifications();
  const { user } = useAuth();
  const { t } = useTranslation("communities");
  const [hidden, setHidden] = useState(() => Boolean(getItem(DISMISS_STORAGE_KEY)));
  const asks = isSupported && Boolean(user) && permissionStatus === "prompt" && !hidden;
  const assigned = useFirstOpenTask(asks).data;

  const handleDismiss = () => {
    setItem(DISMISS_STORAGE_KEY, "true");
    setHidden(true);
  };

  const handleEnable = async () => {
    try {
      await requestPermission();
      setHidden(true);
    } catch (err) {
      console.error("Failed to request push permission:", err);
    }
  };

  if (!asks || !assigned) {
    return null;
  }

  return (
    <div className="border-blue-200 border-b bg-blue-50 px-4 py-3 dark:border-blue-900 dark:bg-blue-950/30">
      <div className="mx-auto flex max-w-7xl items-center justify-between gap-4">
        <div className="min-w-0 flex-1">
          <p className="font-medium text-blue-900 text-sm dark:text-blue-100">
            {t("notifications.push.enableTitle")}
          </p>
          <p className="mt-0.5 text-blue-700 text-sm dark:text-blue-300">
            {t("notifications.push.enableDescription")}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button
            variant="ghost"
            size="sm"
            onClick={handleDismiss}
            className="text-blue-700 hover:text-blue-900 dark:text-blue-300 dark:hover:text-blue-100"
          >
            <X className="h-4 w-4" />
            {t("notifications.push.dismiss")}
          </Button>
          <Button
            size="sm"
            onClick={handleEnable}
            className="bg-blue-600 text-white hover:bg-blue-700 dark:bg-blue-700 dark:hover:bg-blue-600"
          >
            {t("notifications.push.enable")}
          </Button>
        </div>
      </div>
    </div>
  );
};
