import { useExtensionDependency } from "@lexical/react/useExtensionComponent";
import { LayersIcon, PanelRightOpen } from "lucide-react";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import { LayersExtension } from "@/ui/editor/extensions/layers-extension";
import { useArrangeActions } from "@/ui/editor/plugins/toolbar/toolbar-actions";

/** The bar of commands under what is selected on the page, kept from running
 *  off the page's right (`OverPage` has how much room there is). */
export const PopUpBar = ({ children }: { children: ReactNode }) => (
  <div className="pointer-events-auto absolute top-full left-0 mt-3 flex w-max translate-x-[min(0px,calc(var(--room)-100%-0.5rem))] gap-0.5 rounded-md border bg-popover p-0.5 shadow-sm">
    {children}
  </div>
);

/** The commands every such bar ends with: where the selection is among the
 *  layers, with `grouping` making it a group, and the panel's two tabs. */
export const ArrangeButtons = ({ grouping = false }: { grouping?: boolean }) => {
  const { t } = useTranslation("editor");
  const { panel } = useExtensionDependency(LayersExtension).output;
  const shown = grouping ? ["group", "ungroup", "forward", "backward"] : ["forward", "backward"];
  const actions = useArrangeActions()?.filter(
    ({ id, disabled }) => shown.includes(id) && !(disabled && (id === "group" || id === "ungroup"))
  );
  const button = (label: string, icon: ReactNode, run: () => void, disabled = false) => (
    <Button
      key={label}
      type="button"
      variant="ghost"
      size="icon-sm"
      aria-label={label}
      title={label}
      disabled={disabled}
      onClick={run}
    >
      {icon}
    </Button>
  );
  return (
    <>
      {actions?.map(({ label, icon, run, disabled }) => button(label, icon, run, disabled))}
      {button(t("arrange.layers"), <LayersIcon />, () => {
        panel.value = "layers";
      })}
      {button(t("format"), <PanelRightOpen />, () => {
        panel.value = "format";
      })}
    </>
  );
};
