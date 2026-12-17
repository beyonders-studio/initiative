import { App } from "@capacitor/app";
import { Capacitor } from "@capacitor/core";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { useServer } from "@/hooks/useServer";
import { localNetworkBlocked } from "@/lib/localNetwork";
import AppEnvironment from "@/plugins/appEnvironment";
import { Button } from "@/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/ui/dialog";

/** Says that the phone keeps the app from a server on its own network, and where to allow it. */
export const LocalNetworkDialog = ({ open, onClose }: { open: boolean; onClose: () => void }) => {
  const { t } = useTranslation("auth");
  return (
    <Dialog open={open} onOpenChange={(next) => !next && onClose()}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{t("server.localNetwork.title")}</DialogTitle>
          <DialogDescription>{t("server.localNetwork.description")}</DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>
            {t("server.localNetwork.notNow")}
          </Button>
          <Button
            onClick={() => {
              onClose();
              void AppEnvironment.openSettings();
            }}
          >
            {t("server.localNetwork.openSettings")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
};

/**
 * The dialog for the server the app is already on, shown once a launch, when
 * that server doesn't answer. The launch asked for the permission before
 * anything was sent (main.tsx), so here it has been refused.
 */
export const LocalNetworkNotice = () => {
  const { serverUrl, testServerConnection } = useServer();
  const [open, setOpen] = useState(false);

  useEffect(() => {
    if (Capacitor.getPlatform() !== "android" || !serverUrl) return;
    let current = true;
    // Of this server alone: another one starts afresh.
    let shown = false;
    const check = async () => {
      const blocked = await localNetworkBlocked(serverUrl);
      if (!blocked && !shown) return;
      const { valid } = await testServerConnection(serverUrl);
      if (!current) return;
      if (valid) {
        // Allowed since: what this launch could not load starts over.
        if (shown) window.location.reload();
      } else if (blocked && !shown) {
        shown = true;
        setOpen(true);
      }
    };
    void check();
    const listener = App.addListener("resume", () => void check());
    return () => {
      current = false;
      void listener.then((handle) => handle.remove());
    };
  }, [serverUrl, testServerConnection]);

  return <LocalNetworkDialog open={open} onClose={() => setOpen(false)} />;
};
