import { useTranslation } from "react-i18next";

import { messageForCode } from "@/lib/errorMessage";
import { Checkbox } from "@/ui/checkbox";
import { Label } from "@/ui/label";

/** One row of the plan's `plugins` list: a plug-in the backup used.
 *
 * Declared here for the reason `PlanPerson` is: a job's `plan` crosses the
 * wire as a free-form object, so the generated client has no type for it. */
export interface PlanPlugin {
  listing_uid: string;
  name: string;
  plugin_kind: string;
  listing_version: string;
  /** The community has it already, and what it held is restored into it. */
  installed: boolean;
  /** Why the community can't install it now, as an error code. */
  unavailable: string | null;
}

/** The listings ticked by default: those the community lacks and can install. */
export const installableByDefault = (plugins: PlanPlugin[]): Set<string> =>
  new Set(
    plugins
      .filter((plugin) => !plugin.installed && plugin.unavailable == null)
      .map((plugin) => plugin.listing_uid)
  );

export interface BackupPluginsStepProps {
  plugins: PlanPlugin[];
  /** The listings ticked to install. */
  value: Set<string>;
  onChange: (next: Set<string>) => void;
}

/** The plug-ins a backup used, each with a tick box to install it here before
 * what it held is restored. One the community has already shows ticked and
 * fixed; one it can't install says why and can't be ticked. */
export function BackupPluginsStep({ plugins, value, onChange }: BackupPluginsStepProps) {
  const { t } = useTranslation("imports");

  return (
    <div className="space-y-1">
      <p className="font-medium text-sm">{t("wizard.plan.pluginsTitle")}</p>
      <p className="text-muted-foreground text-xs">{t("wizard.plan.pluginsHint")}</p>
      <ul className="max-h-48 space-y-0.5 overflow-y-auto rounded-lg border p-2 text-xs">
        {plugins.map((plugin) => {
          const id = `backup-plugin-${plugin.listing_uid}`;
          const reason = plugin.installed
            ? t("wizard.plan.pluginInstalled")
            : plugin.unavailable
              ? messageForCode(plugin.unavailable, "imports:wizard.plan.pluginUnavailable")
              : null;
          return (
            <li key={plugin.listing_uid} className="flex items-center gap-2 rounded px-1 py-1">
              <Checkbox
                id={id}
                checked={plugin.installed || value.has(plugin.listing_uid)}
                disabled={reason !== null}
                onCheckedChange={(checked) => {
                  const next = new Set(value);
                  if (checked === true) {
                    next.add(plugin.listing_uid);
                  } else {
                    next.delete(plugin.listing_uid);
                  }
                  onChange(next);
                }}
              />
              <Label htmlFor={id} className="flex flex-1 justify-between gap-2 font-normal">
                <span className="text-xs">{plugin.name}</span>
                {reason && <span className="text-muted-foreground text-xs">{reason}</span>}
              </Label>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
