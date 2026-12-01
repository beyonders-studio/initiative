import { X } from "lucide-react";
import { useTranslation } from "react-i18next";

import { type InitiativePinRead, SearchEntityType } from "@/api/generated/initiativeAPI.schemas";
import { EntityPicker } from "@/components/entities/EntityPicker";
import { SettingsSection } from "@/components/settings/SettingsSection";
import { PinIcon } from "@/components/sidebar/pinnedTool";
import { useCommunityTools } from "@/hooks/useCommunityTools";
import { useInitiativePins, usePinTool, useUnpinTool } from "@/hooks/useInitiativePins";
import { isBuiltInTool } from "@/lib/tools";
import { Button } from "@/ui/button";
import { Field } from "@/ui/field";
import { cn } from "@/ui/lib/utils";

/** The built-in tools the picker offers to pin: no kind inside one. */
const BUILT_IN_PINNABLE: SearchEntityType[] = Object.values(SearchEntityType).filter(isBuiltInTool);

/**
 * The initiative's pins, edited together: what its sidebar lists for everyone
 * in it beneath each tool's row. Each change saves as it is made, as the tool
 * switches above do. The order is each person's own, the one they drag the
 * tool's list into. The list shows only the pins this manager can open; a pin
 * they cannot open is left as it is by every change made here.
 */
export const PinnedToolsSection = ({
  initiativeId,
  disabled = false,
}: {
  initiativeId: number;
  disabled?: boolean;
}) => {
  const { t } = useTranslation("initiatives");
  const listed = useInitiativePins(initiativeId).data;
  const pins = Array.isArray(listed) ? listed : [];
  const tools = useCommunityTools(initiativeId);
  const pin = usePinTool();
  const unpin = useUnpinTool();
  const busy = disabled || pin.isPending || unpin.isPending;

  // Each tool's pins, under its name, in the order the sidebar lists them
  // beneath that tool's row: the community's tools first, in their order.
  const groups = [
    ...tools.map((tool) => ({ kind: tool.kind, name: tool.name })),
    ...[...new Set(pins.map((one) => one.entity_type))]
      .filter((kind) => !tools.some((tool) => tool.kind === kind))
      .map((kind) => ({ kind, name: kind })),
  ]
    .map((group) => ({ ...group, pins: pins.filter((one) => one.entity_type === group.kind) }))
    .filter((group) => group.pins.length > 0);

  const target = (one: InitiativePinRead) => ({
    initiativeId,
    kind: one.entity_type,
    entityId: one.entity_id,
  });

  return (
    <SettingsSection title={t("pins.title")} description={t("pins.description")}>
      <div className="space-y-4">
        <Field label={t("pins.addPlaceholder")}>
          <EntityPicker
            initiativeId={initiativeId}
            // The built-in tools, then the tool plug-ins placed here, whose rows
            // the search finds by their kind.
            types={[
              ...BUILT_IN_PINNABLE,
              ...(tools
                .filter((tool) => !tool.builtIn)
                .map((tool) => tool.kind) as SearchEntityType[]),
            ]}
            kindLabel={(kind) => tools.find((tool) => !tool.builtIn && tool.kind === kind)?.name}
            value={null}
            disabled={busy}
            onChange={(picked) => {
              if (!picked) return;
              pin.mutate({ initiativeId, kind: picked.entity_type, entityId: picked.entity_id });
            }}
          />
        </Field>
        {pins.length === 0 ? (
          <p className="text-muted-foreground text-sm">{t("pins.empty")}</p>
        ) : (
          <div className="space-y-4">
            {groups.map((group) => (
              <section key={group.kind} className="space-y-1.5">
                <h4 className="font-medium text-muted-foreground text-xs">{group.name}</h4>
                <ol className="divide-y rounded-md border">
                  {group.pins.map((one) => (
                    <li
                      key={`${one.entity_type}:${one.entity_id}`}
                      className={cn(
                        "flex min-w-0 items-center gap-2 px-3 py-1.5",
                        one.archived && "text-muted-foreground"
                      )}
                    >
                      <PinIcon pin={one} />
                      <span className="min-w-0 flex-1 truncate text-sm">{one.name}</span>
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        className="size-8"
                        aria-label={t("pins.unpin", { name: one.name })}
                        title={t("pins.unpin", { name: one.name })}
                        disabled={busy}
                        onClick={() => unpin.mutate(target(one))}
                      >
                        <X className="size-4" aria-hidden />
                      </Button>
                    </li>
                  ))}
                </ol>
              </section>
            ))}
          </div>
        )}
      </div>
    </SettingsSection>
  );
};
