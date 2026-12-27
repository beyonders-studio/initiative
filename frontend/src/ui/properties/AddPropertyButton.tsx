import { Plus } from "lucide-react";
import { type ComponentProps, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import { Combobox } from "@/ui/combobox";

import { type CreateProperty, NewPropertyForm } from "./NewPropertyForm";
import type { PropertyDefinition } from "./propertyHelpers";
import { iconForPropertyType } from "./propertyTypeIcons";

export interface AddPropertyButtonProps {
  /** What can be added: the owner's properties. */
  definitions: PropertyDefinition[];
  /** While the definitions are being read. */
  loading?: boolean;
  /** The initiative a property made from here is made in; none for a
   *  plug-in's own, which are its own. */
  initiativeId?: number;
  /** The project whose properties the item may also hold (a task's), offered
   *  beside the properties and made from here as well. */
  owner?: ComponentProps<typeof NewPropertyForm>["owner"];
  /** Makes a property named from here. */
  create: CreateProperty;
  currentPropertyIds: number[];
  onAdd: (definition: PropertyDefinition) => void;
  disabled?: boolean;
}

export const AddPropertyButton = ({
  definitions,
  loading = false,
  initiativeId,
  owner,
  create,
  currentPropertyIds,
  onAdd,
  disabled = false,
}: AddPropertyButtonProps) => {
  const { t } = useTranslation("properties");
  const [open, setOpen] = useState(false);
  // The new property's name while it is being made, in place of the list.
  const [newName, setNewName] = useState<string | null>(null);

  const candidates = useMemo(
    () => definitions.filter((definition) => !currentPropertyIds.includes(definition.id)),
    [definitions, currentPropertyIds]
  );

  const handleOpenChange = (next: boolean) => {
    setOpen(next);
    if (!next) setNewName(null);
  };

  return (
    <Combobox
      items={candidates.map((definition) => ({
        value: String(definition.id),
        label: definition.name,
        icon: iconForPropertyType(definition.type),
        sublabel: t(`types.${definition.type}`),
      }))}
      onValueChange={(value) => {
        const definition = candidates.find((each) => String(each.id) === value);
        if (definition) onAdd(definition);
      }}
      open={open}
      onOpenChange={handleOpenChange}
      // Offered whatever was typed: a new property starts from the search.
      typedLabel={() => t("picker.createPropertyHeading")}
      onCreate={setNewName}
      loading={loading}
      searchPlaceholder={t("picker.placeholder")}
      emptyMessage={t("picker.empty")}
      disabled={disabled}
      trigger={
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="w-full justify-start text-muted-foreground hover:text-foreground"
          disabled={disabled}
        >
          <Plus className="h-4 w-4" />
          {t("addProperty")}
        </Button>
      }
    >
      {newName !== null ? (
        <NewPropertyForm
          initiativeId={initiativeId}
          owner={owner}
          create={create}
          name={newName}
          onCreated={(created) => {
            onAdd(created);
            handleOpenChange(false);
          }}
          onCancel={() => setNewName(null)}
        />
      ) : null}
    </Combobox>
  );
};
