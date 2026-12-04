import { useMemo } from "react";
import { useTranslation } from "react-i18next";

import type { SearchEntityType } from "@/api/generated/initiativeAPI.schemas";
import { EntityPicker, type LinkableSuggestion } from "@/components/entities/EntityPicker";
import { useCommunityTools } from "@/hooks/useCommunityTools";
import { useWidgetSummary } from "@/hooks/useSqlQuery";
import type { WidgetBinding } from "@/hooks/useWidgetData";
import { Field } from "@/ui/field";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";

type Section = NonNullable<WidgetBinding["section"]>;

/** Whatever the summary covers whole, as the section select's value. */
const WHOLE = "whole";

/**
 * What a summary shows: one thing, and of a page one section, or of a
 * workbook one sheet.
 *
 * The thing is any kind a summary takes, the catalog's and the tool plug-ins'
 * placed here. The sections offered are the ones the summary itself lists, so
 * the choice is made against the page as it reads now, as its reader.
 */
export function SummaryThingField({
  binding,
  initiativeId,
  kinds,
  onChange,
}: {
  binding: WidgetBinding;
  initiativeId: number | null;
  /** The built-in kinds a summary takes, from the widget catalog. */
  kinds: readonly string[];
  onChange: (patch: Partial<WidgetBinding>) => void;
}) {
  const { t } = useTranslation("dashboards");
  const tools = useCommunityTools(initiativeId ?? undefined);
  const plugins = tools.filter((tool) => !tool.builtIn);
  const ref = binding.ref ?? null;
  const preview = useWidgetSummary(ref, binding.section);
  const summary = preview.data?.summary;

  // What is chosen, said as the picker's rows say it, from the summary.
  const picked = useMemo((): LinkableSuggestion | null => {
    if (!ref || !summary) return null;
    const [kind, id] = ref.split(":");
    return { entity_type: kind, entity_id: Number(id), title: summary.name } as LinkableSuggestion;
  }, [ref, summary]);

  // A section is a heading, the nth with its words, or a sheet. Which the
  // list holds follows from what is chosen, or else from what the summary
  // drew: a workbook answers with a table and no words.
  const sections = summary?.sections ?? [];
  const sheets = binding.section
    ? binding.section.sheet !== undefined
    : Boolean(summary?.tables?.length) && !summary?.text;
  const choices = sections.map((name, index): { label: string; section: Section } => {
    if (sheets) return { label: name, section: { sheet: name } };
    const occurrence = sections.slice(0, index).filter((other) => other === name).length + 1;
    return {
      label: occurrence > 1 ? `${name} (${occurrence})` : name,
      section: { heading: name, occurrence },
    };
  });
  const current = choices.findIndex(
    ({ section }) => JSON.stringify(section) === JSON.stringify(binding.section)
  );

  return (
    <>
      <Field label={t("config.summaryThing")}>
        <EntityPicker
          initiativeId={initiativeId}
          types={[...kinds, ...plugins.map((tool) => tool.kind)] as SearchEntityType[]}
          kindLabel={(kind) => plugins.find((tool) => tool.kind === kind)?.name}
          value={picked}
          onChange={(next) =>
            onChange({
              ref: next ? `${next.entity_type}:${next.entity_id}` : null,
              section: null,
            })
          }
        />
      </Field>
      {choices.length > 0 && (
        <Field label={t("config.summarySection")}>
          <Select
            value={binding.section ? (current >= 0 ? String(current) : "") : WHOLE}
            onValueChange={(value) =>
              onChange({ section: value === WHOLE ? null : choices[Number(value)].section })
            }
          >
            <SelectTrigger>
              <SelectValue placeholder={t("config.summarySectionMissing")} />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={WHOLE}>
                {sheets ? t("config.summaryFirstSheet") : t("config.summaryWholePage")}
              </SelectItem>
              {choices.map((choice, index) => (
                <SelectItem key={JSON.stringify(choice.section)} value={String(index)}>
                  {choice.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Field>
      )}
    </>
  );
}
