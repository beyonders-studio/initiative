import { App } from "@capacitor/app";
import { useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { API_BASE_URL } from "@/api/client";
import { createMyApiKey } from "@/api/generated/users/users";
import { HOME_WIDGETS } from "@/components/home/widgets";
import { useAuth } from "@/hooks/useAuth";
import { useViewPreferenceMap } from "@/hooks/useViewPreference";
import { readHomeLayout } from "@/lib/home/layout";
import { DEFAULT_HOME_PRESET, presetLayout } from "@/lib/home/presets";
import { HOME_VIEWS_KEY, homeViewKey, initialHomeViews, readHomeViews } from "@/lib/home/views";
import {
  onPhone,
  PHONE_WIDGETS_KEYED,
  type PhoneWidgetEntry,
  PhoneWidgets,
  phoneWidgetsInTurn,
} from "@/lib/phoneWidgets";
import { getItem, setItem } from "@/lib/storage";

/**
 * Hand the phone's home-screen widgets the reader's Home widgets they can show,
 * each with what it asks the server for, whenever the app comes to the front
 * or the reader's Home changes. The device's key is made once a widget is
 * placed; where the server has phone widgets off, none is made and the widgets
 * say so.
 */
export function usePhoneWidgets(): void {
  const { user } = useAuth();
  const { t } = useTranslation("home");
  const { items, isLoaded } = useViewPreferenceMap();
  const [resumed, setResumed] = useState(0);
  const phone = onPhone();

  useEffect(() => {
    if (!phone) return;
    const listener = App.addListener("resume", () => setResumed((count) => count + 1));
    return () => {
      void listener.then((handle) => handle.remove());
    };
  }, [phone]);

  // As JSON, so the effect runs when what the phone is told changes rather
  // than on every new copy of the same list.
  const widgets = useMemo(() => {
    if (!phone || !isLoaded) return null;
    const preferences = items ?? {};
    const views =
      readHomeViews(preferences[HOME_VIEWS_KEY]) ?? initialHomeViews(t("views.defaultName"));
    const entries: PhoneWidgetEntry[] = views.views.flatMap((view) => {
      const layout =
        readHomeLayout(preferences[homeViewKey(view.id)]) ?? presetLayout(DEFAULT_HOME_PRESET);
      return layout.widgets.flatMap((widget) => {
        const ask = HOME_WIDGETS[widget.type].phone;
        return ask
          ? [
              {
                view: view.id,
                viewName: view.name,
                id: widget.id,
                type: widget.type,
                title: t(`widgets.${widget.type}.title`),
                query: ask(widget.options ?? {}, preferences),
              },
            ]
          : [];
      });
    });
    return JSON.stringify(entries);
  }, [phone, isLoaded, items, t]);
  const userId = user?.id;

  useEffect(() => {
    if (widgets === null || userId == null) return;
    void phoneWidgetsInTurn(async (current) => {
      let key: string | null = null;
      const { count } = await PhoneWidgets.placed();
      if (count > 0 && getItem(PHONE_WIDGETS_KEYED) !== String(userId)) {
        try {
          key = (await createMyApiKey({ name: "Phone widgets", device: true })).secret;
        } catch {
          // Off on this server: the widgets ask, and are told so.
        }
      }
      if (!current()) return;
      await PhoneWidgets.sync({ server: API_BASE_URL, key, widgets: JSON.parse(widgets) });
      // Noted once the phone holds it, so a key it never took is made again.
      if (key !== null && current()) setItem(PHONE_WIDGETS_KEYED, String(userId));
    });
    // `resumed` asks again each time the app comes to the front.
  }, [widgets, userId, resumed]);
}
