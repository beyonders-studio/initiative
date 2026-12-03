/**
 * The Home widgets popped out of the desktop app into windows of their own.
 *
 * Each is drawn by this app into a window it opens, through a portal, so it
 * shares the app's sign-in, its data and its live updates: a second copy of
 * the app would hold a sign-in of its own. They open again when the app
 * starts, where they were, and close with it.
 */
import { Pin, PinOff, Settings2, X } from "lucide-react";
import { useEffect, useState, useSyncExternalStore } from "react";
import { createPortal } from "react-dom";
import { useTranslation } from "react-i18next";

import { HomeWidgetSettingsDialog } from "@/components/home/HomeWidgetSettingsDialog";
import { WidgetBoundary } from "@/components/home/WidgetBoundary";
import { HOME_WIDGETS } from "@/components/home/widgets";
import { useHomeViewLayout } from "@/hooks/useHomeViews";
import { type HomeWidgetOptions, setWidgetOptions } from "@/lib/home/layout";
import {
  closePopOut,
  type HomePopOut,
  homePopOuts,
  popOutName,
  subscribeHomePopOuts,
  updatePopOut,
} from "@/lib/homePopOuts";
import Desktop from "@/plugins/desktop";
import { Button } from "@/ui/button";
import { PortalContainer } from "@/ui/lib/portalContainer";

/** Where a first pop-out opens, and how big. */
const FIRST_BOUNDS = { left: 80, top: 80, width: 380, height: 460 };

export function HomePopOuts() {
  const entries = useSyncExternalStore(subscribeHomePopOuts, homePopOuts);
  const [pin, setPin] = useState<boolean | null>(null);

  useEffect(() => {
    void Desktop.allowPopOuts()
      .then((allowed) => setPin(allowed.pin))
      .catch(() => undefined);
  }, []);

  if (pin === null) return null;
  return entries.map((entry) => (
    <PopOutWindow key={popOutName(entry)} entry={entry} canPin={pin} />
  ));
}

function PopOutWindow({ entry, canPin }: { entry: HomePopOut; canPin: boolean }) {
  const { t } = useTranslation("home");
  const [root, setRoot] = useState<HTMLElement | null>(null);
  const [configuring, setConfiguring] = useState(false);
  const { view, id } = entry;
  const name = popOutName(entry);
  const { layout, isRead, save } = useHomeViewLayout(view);
  const widget = layout?.widgets.find((each) => each.id === id) ?? null;

  // Opened once, where it was; its bounds are kept as the app goes.
  // biome-ignore lint/correctness/useExhaustiveDependencies: the window opens once per pop-out
  useEffect(() => {
    const { left, top, width, height } = entry.bounds ?? FIRST_BOUNDS;
    const child = window.open(
      "",
      name,
      `popup,left=${left},top=${top},width=${width},height=${height}`
    );
    if (!child) {
      closePopOut(view, id);
      return;
    }
    const page = child.document;
    for (const sheet of document.head.querySelectorAll('link[rel="stylesheet"], style')) {
      page.head.appendChild(page.importNode(sheet, true));
    }
    // The theme follows the app's: its class and its colours on the root.
    const mirror = () => {
      page.documentElement.className = document.documentElement.className;
      page.documentElement.style.cssText = document.documentElement.style.cssText;
    };
    mirror();
    const theme = new MutationObserver(mirror);
    theme.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["class", "style"],
    });
    page.body.className = "overflow-hidden bg-background text-foreground";
    const mount = page.createElement("div");
    mount.className = "h-screen";
    page.body.appendChild(mount);
    // A link followed in the window shows the app's own window, where it opens.
    mount.addEventListener("click", (event) => {
      if ((event.target as Element).closest("a[href]"))
        void Desktop.showMain().catch(() => undefined);
    });

    let leaving = false;
    // The person closed it; the app closing it on its way out keeps it.
    child.addEventListener("beforeunload", () => {
      if (!leaving) closePopOut(view, id);
    });
    const leave = () => {
      leaving = true;
      updatePopOut(view, id, {
        bounds: {
          left: child.screenX,
          top: child.screenY,
          width: child.innerWidth,
          height: child.innerHeight,
        },
      });
      child.close();
    };
    window.addEventListener("pagehide", leave);
    setRoot(mount);
    return () => {
      theme.disconnect();
      window.removeEventListener("pagehide", leave);
      leaving = true;
      child.close();
    };
  }, [name]);

  // A widget taken off Home, or its view deleted, takes its window with it;
  // a read that failed closes nothing.
  useEffect(() => {
    if (isRead && widget === null) closePopOut(view, id);
  }, [isRead, widget, view, id]);

  useEffect(() => {
    if (canPin && root) {
      void Desktop.pinPopOut({ name, pinned: Boolean(entry.pinned) }).catch(() => undefined);
    }
  }, [canPin, root, name, entry.pinned]);

  if (!root || !widget) return null;
  const { Component, Settings } = HOME_WIDGETS[widget.type];
  const title = t(`widgets.${widget.type}.title`);
  root.ownerDocument.title = title;
  const setOptions = (options: HomeWidgetOptions) =>
    layout && save(setWidgetOptions(layout, id, options));

  return createPortal(
    // Its menus, popovers and dialogs open in its own window.
    <PortalContainer value={root.ownerDocument.body}>
      <div className="flex h-full flex-col">
        <div className="flex shrink-0 items-center gap-2 py-1 pr-1 pl-3 [app-region:drag]">
          <span className="min-w-0 flex-1 truncate text-muted-foreground text-xs">{title}</span>
          <div className="flex items-center [app-region:no-drag]">
            {Settings ? (
              <Button
                variant="ghost"
                size="icon"
                aria-label={t("tile.settings", { title })}
                onClick={() => setConfiguring(true)}
              >
                <Settings2 className="size-4" />
              </Button>
            ) : null}
            {canPin ? (
              <Button
                variant="ghost"
                size="icon"
                aria-pressed={Boolean(entry.pinned)}
                aria-label={entry.pinned ? t("popOut.unpin") : t("popOut.pin")}
                title={entry.pinned ? t("popOut.unpin") : t("popOut.pin")}
                onClick={() => updatePopOut(view, id, { pinned: !entry.pinned })}
              >
                {entry.pinned ? <PinOff className="size-4" /> : <Pin className="size-4" />}
              </Button>
            ) : null}
            <Button
              variant="ghost"
              size="icon"
              aria-label={t("popOut.close")}
              onClick={() => closePopOut(view, id)}
            >
              <X className="size-4" />
            </Button>
          </div>
        </div>
        <div className="min-h-0 flex-1 overflow-auto px-2 pb-2">
          <WidgetBoundary title={title}>
            <Component
              widget={widget}
              options={widget.options ?? {}}
              onOptionsChange={setOptions}
              stacked={false}
              onConfigure={() => setConfiguring(true)}
              onRemove={() => closePopOut(view, id)}
            />
          </WidgetBoundary>
        </div>
      </div>
      <HomeWidgetSettingsDialog
        widget={configuring ? widget : null}
        onClose={() => setConfiguring(false)}
        onChange={(_, options) => setOptions(options)}
      />
    </PortalContainer>,
    root
  );
}
