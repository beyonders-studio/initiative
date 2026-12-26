import { type ReactNode, useMemo } from "react";
import { useTranslation } from "react-i18next";

import type {
  DetailLayoutRead,
  GetLayoutsParams,
  PropertyValueInput,
  TagSummary,
  TagValueInput,
} from "@/api/generated/initiativeAPI.schemas";
import { TagPicker } from "@/components/tags";
import { useFileFieldFiles } from "@/components/tools/files/useFileFieldFiles";
import { FormToAdd } from "@/components/tools/forms/FormPart";
import { useAppendPropertyOption } from "@/hooks/useProperties";
import { useToolLayouts } from "@/hooks/useToolLayouts";
import { useSearchMembers } from "@/hooks/useUsers";
import { type FormDraft, formDraftDone } from "@/lib/forms";
import { tagsIn } from "@/lib/tags";
import { Label } from "@/ui/label";
import {
  formOfKey,
  missingRequired,
  requiredKeys,
  type StoredRegions,
} from "@/ui/layouts/detailLayout";
import { fieldIdOf, PROPERTY_FIELD_PREFIX, TAG_FIELD_PREFIX } from "@/ui/layouts/fields";
import { detailLayoutOf } from "@/ui/layouts/layoutSet";
import { PropertyInput } from "@/ui/properties/PropertyInput";
import { isEmptyPropertyValue, type PropertyDefinition } from "@/ui/properties/propertyHelpers";

/** What a target's page of `kind` requires, in the order it places them:
 *  nothing while it is drawn as shipped. */
export const useRequiredKeys = (
  target: GetLayoutsParams | null,
  kind: DetailLayoutRead["kind"]
) => {
  const { data, isLoading } = useToolLayouts(target);
  const keys = useMemo(
    () => requiredKeys(detailLayoutOf(data, kind) as StoredRegions | null),
    [data, kind]
  );
  return { keys, isLoading };
};

/** The values asked for, by their field's key (a property's or a tag's), the
 *  tags, and the answers to each form required, by form id. */
export interface RequiredDraft {
  values: ReadonlyMap<string, unknown>;
  tags: TagSummary[];
  forms: ReadonlyMap<number, FormDraft>;
}

export const EMPTY_REQUIRED: RequiredDraft = { values: new Map(), tags: [], forms: new Map() };

/** The ids of the values a draft gives under `prefix`, with each value. */
const givenUnder = (draft: RequiredDraft, prefix: string) =>
  [...draft.values].flatMap(([key, value]) =>
    key.startsWith(prefix) ? [{ id: Number(key.slice(prefix.length)), value }] : []
  );

/** What of `keys` a draft leaves empty: a property or tag while
 *  `definitions` still has it, and a form until its required questions are
 *  answered. */
export const missingIn = (
  keys: readonly string[],
  draft: RequiredDraft,
  definitions: readonly PropertyDefinition[] | undefined
): string[] =>
  missingRequired(
    keys,
    (key) => {
      if (key === "tags") return draft.tags.length > 0;
      const formId = formOfKey(key);
      return formId !== null
        ? formDraftDone(draft.forms.get(formId))
        : !isEmptyPropertyValue(draft.values.get(key));
    },
    definitions
  );

/** The property values a draft gives, as a create sends them. */
export const valuesOf = (draft: RequiredDraft): PropertyValueInput[] =>
  givenUnder(draft, PROPERTY_FIELD_PREFIX).map(({ id, value }) => ({ property_id: id, value }));

/** The tags a draft gives, as a create sends them: those picked, and each
 *  asked for with its value. */
export const tagsOf = (draft: RequiredDraft): TagValueInput[] => {
  const valued = givenUnder(draft, TAG_FIELD_PREFIX).map(({ id, value }) => ({
    tag_id: id,
    value,
  }));
  const asked = new Set(valued.map((each) => each.tag_id));
  return [...tagsIn(draft.tags.filter((tag) => !asked.has(tag.id))), ...valued];
};

const Asked = ({
  id,
  label,
  locked,
  children,
}: {
  id: string;
  label: string;
  locked?: boolean;
  children: ReactNode;
}) => {
  const { t } = useTranslation("layouts");
  return (
    <div className="space-y-2">
      <div className="flex items-baseline justify-between gap-2">
        <Label id={`${id}-label`} htmlFor={id}>
          {label}
        </Label>
        <span className="text-muted-foreground text-xs">{t("required.label")}</span>
      </div>
      <fieldset aria-labelledby={`${id}-label`} className="min-w-0" disabled={locked}>
        {children}
      </fieldset>
    </div>
  );
};

/**
 * What a page requires of something being added, where the form adding it
 * asks for nothing else of the kind: its tags, each property or metadata by
 * its key, and each form's questions, as the layout places them. A key it
 * cannot ask for (a property since deleted) is left out.
 */
export const RequiredValues = ({
  keys,
  definitions,
  draft,
  onChange,
  initiativeId,
  idPrefix,
  locked,
}: {
  keys: readonly string[];
  definitions: readonly PropertyDefinition[];
  draft: RequiredDraft;
  onChange: (next: RequiredDraft) => void;
  initiativeId: number;
  idPrefix: string;
  /** The item is made: its tags and properties are as sent, and only its
   *  forms are left to answer. */
  locked?: boolean;
}) => {
  const { t } = useTranslation("common");
  const appendOption = useAppendPropertyOption();
  const searchMembers = useSearchMembers();
  const files = useFileFieldFiles(initiativeId);
  const byKey = new Map(definitions.map((definition) => [fieldIdOf(definition), definition]));
  return keys.map((key) => {
    const id = `${idPrefix}-${key.replace(":", "-")}`;
    if (key === "tags") {
      return (
        <Asked key={key} id={id} label={t("toolSettings.tags")} locked={locked}>
          <TagPicker
            id={id}
            initiativeId={initiativeId}
            selectedTags={draft.tags}
            onChange={(tags) => onChange({ ...draft, tags })}
          />
        </Asked>
      );
    }
    const formId = formOfKey(key);
    if (formId !== null) {
      return (
        <FormToAdd
          key={key}
          formId={formId}
          value={draft.forms.get(formId)}
          onChange={(answers) =>
            onChange({ ...draft, forms: new Map(draft.forms).set(formId, answers) })
          }
        />
      );
    }
    const definition = byKey.get(key);
    if (!definition) return null;
    return (
      <Asked key={key} id={id} label={definition.name} locked={locked}>
        <PropertyInput
          definition={definition}
          value={draft.values.get(key) ?? null}
          onChange={(value) =>
            onChange({ ...draft, values: new Map(draft.values).set(key, value) })
          }
          initiativeId={initiativeId}
          appendOption={appendOption}
          searchMembers={searchMembers}
          files={files}
        />
      </Asked>
    );
  });
};
