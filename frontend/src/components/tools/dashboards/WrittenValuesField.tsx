import { format } from "date-fns";
import { X } from "lucide-react";
import { useTranslation } from "react-i18next";

import type { WidgetBinding } from "@/hooks/useWidgetData";
import { Button } from "@/ui/button";
import { Field } from "@/ui/field";
import { Input } from "@/ui/input";
import { formatDate } from "@/ui/lib/formatDate";

/**
 * A widget's number written in by hand: today's, and the ones written before.
 *
 * Each is kept with the day it was written, so a target reads the trend from
 * them as it does from queried points. Typing today's replaces what was
 * written earlier today, which keeps it to one a day as the server stores it.
 */
export function WrittenValuesField({
  binding,
  onChange,
}: {
  binding: WidgetBinding;
  onChange: (patch: Partial<WidgetBinding>) => void;
}) {
  const { t } = useTranslation("dashboards");
  const today = format(new Date(), "yyyy-MM-dd");
  const values = binding.values ?? [];
  const current = values.find((entry) => entry.day === today);
  const earlier = values.filter((entry) => entry.day !== today);

  return (
    <div className="space-y-3">
      <Field label={t("written.today")} hint={t("written.todayHint")}>
        <Input
          type="number"
          value={current ? String(current.value) : ""}
          onChange={(event) => {
            const typed = event.target.value;
            onChange({ values: typed ? [...earlier, { day: today, value: typed }] : earlier });
          }}
        />
      </Field>
      {earlier.length > 0 && (
        <section className="space-y-1">
          <h4 className="text-muted-foreground text-xs">{t("written.earlier")}</h4>
          <ul className="max-h-40 overflow-y-auto">
            {earlier
              .slice()
              .sort((a, b) => b.day.localeCompare(a.day))
              .map((entry) => (
                <li key={entry.day} className="flex items-center gap-2 text-sm">
                  <span className="flex-1">{formatDate(entry.day)}</span>
                  <span className="tabular-nums">{entry.value}</span>
                  <Button
                    variant="ghost"
                    size="icon-sm"
                    aria-label={t("written.remove", { day: formatDate(entry.day) })}
                    onClick={() =>
                      onChange({ values: values.filter((other) => other.day !== entry.day) })
                    }
                  >
                    <X aria-hidden />
                  </Button>
                </li>
              ))}
          </ul>
        </section>
      )}
    </div>
  );
}
