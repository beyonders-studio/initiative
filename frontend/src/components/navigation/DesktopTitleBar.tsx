import { useLocation, useRouter } from "@tanstack/react-router";
import { ArrowLeft, ArrowRight, type LucideIcon, RotateCw, Share2 } from "lucide-react";
import { Suspense, useEffect, useLayoutEffect, useState, useSyncExternalStore } from "react";
import { useTranslation } from "react-i18next";

import { LogoIcon } from "@/components/icons/LogoIcon";
import { HelpButton } from "@/components/support/HelpButton";
import { UpdateButton } from "@/components/updates/UpdateButton";
import { useCopyLink } from "@/hooks/useCopyLink";
import { themeColor } from "@/lib/cssColor";
import Desktop from "@/plugins/desktop";
import { PortalContainer } from "@/ui/lib/portalContainer";
import { useTitleBarHeight } from "@/ui/lib/titleBar";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/ui/tooltip";

/** Colour the window's own buttons to the bar, and again whenever the theme or accent changes. */
const useWindowButtonColors = (shown: boolean) => {
  useEffect(() => {
    if (!shown) {
      return;
    }
    let sent = "";
    const send = () => {
      const colors = {
        color: themeColor("--sidebar", "#ffffff"),
        symbolColor: themeColor("--sidebar-foreground", "#020618"),
      };
      const key = `${colors.color} ${colors.symbolColor}`;
      if (key === sent) {
        return;
      }
      sent = key;
      void Desktop.setTitleBarColors(colors).catch(() => {});
    };
    send();
    // The theme is a class on the root, and an accent its inline style.
    const observer = new MutationObserver(send);
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["class", "style"],
    });
    return () => observer.disconnect();
  }, [shown]);
};

/** One of the bar's icon buttons, named by its tooltip. */
const TitleBarButton = ({
  icon: Icon,
  label,
  onClick,
  disabled,
}: {
  icon: LucideIcon;
  label: string;
  onClick: () => void;
  disabled?: boolean;
}) => (
  <TooltipProvider delayDuration={300}>
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          className="text-muted-foreground transition-colors enabled:cursor-pointer enabled:hover:text-foreground disabled:opacity-50"
          aria-label={label}
          onClick={onClick}
          disabled={disabled}
        >
          <Icon className="size-4" />
        </button>
      </TooltipTrigger>
      <TooltipContent>
        <p>{label}</p>
      </TooltipContent>
    </Tooltip>
  </TooltipProvider>
);

const onEntryChange = (onChange: () => void) => {
  navigation.addEventListener("currententrychange", onChange);
  return () => navigation.removeEventListener("currententrychange", onChange);
};

/**
 * Back, Forward and Reload, which a browser's toolbar offers and the desktop
 * app's window does not. The bar draws only in Chromium, so the window's own
 * history says whether there is a page either way.
 */
const NavigationButtons = () => {
  const { t } = useTranslation("common");
  const router = useRouter();
  const canGoBack = useSyncExternalStore(onEntryChange, () => navigation.canGoBack);
  const canGoForward = useSyncExternalStore(onEntryChange, () => navigation.canGoForward);

  return (
    <div className="flex items-center gap-2 [app-region:no-drag]">
      <TitleBarButton
        icon={ArrowLeft}
        label={t("back")}
        disabled={!canGoBack}
        onClick={() => router.history.back()}
      />
      <TitleBarButton
        icon={ArrowRight}
        label={t("forward")}
        disabled={!canGoForward}
        onClick={() => router.history.forward()}
      />
      <TitleBarButton
        icon={RotateCw}
        label={t("reloadPage")}
        onClick={() => window.location.reload()}
      />
    </div>
  );
};

/**
 * Copies the page's address, which a browser's address bar shows and the
 * desktop app's window does not: the route on the server the app is signed in
 * to, so the link opens the same page in a browser or another app.
 */
const ShareButton = () => {
  const { t } = useTranslation("common");
  const href = useLocation({ select: (location) => location.href });
  const copyLink = useCopyLink();

  return (
    <TitleBarButton icon={Share2} label={t("copyPageLink")} onClick={() => void copyLink(href)} />
  );
};

/**
 * The desktop app's title bar, which the window leaves to the page: Back,
 * Forward and Reload, the app's name, then the update it is waiting on, Share
 * and Help, with the computer's own window buttons drawn at its end. The bar
 * drags the window and a double click maximizes it. Everything under it, pop-ups included, is placed and sized by
 * `--title-bar-height` (`top-app`, `h-app`, `min-h-app`, `max-h-app`), and
 * the kit's menus and tooltips keep clear of it (`useCollisionPadding`). The
 * bar paints above every layer all the same, so nothing can draw over it.
 *
 * It renders on every page, the web included, so it reads only the preloaded
 * `common` namespace; its buttons' translations load inside a boundary.
 */
export const DesktopTitleBar = () => {
  const { t } = useTranslation("common");
  const height = useTitleBarHeight();
  const [buttons, setButtons] = useState<HTMLElement | null>(null);
  useWindowButtonColors(height > 0);

  // Before paint, so the page is never laid out a bar too tall.
  useLayoutEffect(() => {
    if (!height) {
      return;
    }
    const root = document.documentElement;
    root.style.setProperty("--title-bar-height", `${height}px`);
    return () => {
      root.style.removeProperty("--title-bar-height");
    };
  }, [height]);

  if (!height) {
    return null;
  }

  return (
    // The highest layer there is: nothing the page opens draws over the bar.
    <header
      className="relative z-[2147483647] shrink-0 border-b bg-sidebar [app-region:drag]"
      style={{ height }}
    >
      {/* The stretch of the bar the window's buttons leave free: from the
          Mac's traffic lights to the Windows and Linux buttons. */}
      <div className="absolute inset-y-0 left-[env(titlebar-area-x,0px)] flex w-[env(titlebar-area-width,100%)] items-center gap-2 px-3">
        {/* Its tooltips open in the bar's layer, as the bar is above the body's. */}
        <PortalContainer value={buttons}>
          <NavigationButtons />
          <LogoIcon className="size-4 shrink-0" aria-hidden="true" focusable="false" />
          <span className="truncate font-medium text-sidebar-foreground text-xs">
            {t("appName")}
          </span>
          <Suspense fallback={null}>
            <div ref={setButtons} className="ml-auto flex items-center gap-3 [app-region:no-drag]">
              <UpdateButton />
              <ShareButton />
              <HelpButton />
            </div>
          </Suspense>
        </PortalContainer>
      </div>
    </header>
  );
};
