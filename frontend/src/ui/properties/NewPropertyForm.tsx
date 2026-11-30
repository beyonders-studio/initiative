import { Plus, Trash2 } from "lucide-react";
import { type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  type CounterSettingsInput,
  type CurrencyCode,
  MetadataType,
  type PropertyOption,
} from "@/api/generated/initiativeAPI.schemas";
import { Button } from "@/ui/button";
import { ColorPickerPopover } from "@/ui/color-picker-popover";
import { Field } from "@/ui/field";
import { Input } from "@/ui/input";
import { Label } from "@/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger } from "@/ui/select";

import { CounterSettingsFields, counterSettingsValid } from "./CounterSettingsFields";
import { CurrencySelect, useDefaultCurrency } from "./CurrencySelect";
import {
  type MetadataOwner,
  normalizeOptionList,
  ownerColumns,
  type PropertyDefinition,
  typeRequiresOptions,
} from "./propertyHelpers";
import { iconForPropertyType } from "./propertyTypeIcons";

/** The types people define a property or metadata as, in the order they are
 *  offered. The rest of {@link MetadataType} are a plug-in's alone. */
export const PROPERTY_TYPES: MetadataType[] = [
  MetadataType.text,
  MetadataType.number,
  MetadataType.checkbox,
  MetadataType.date,
  MetadataType.datetime,
  MetadataType.url,
  MetadataType.select,
  MetadataType.multi_select,
  MetadataType.user_reference,
  MetadataType.currency,
  MetadataType.scale,
  MetadataType.counter,
  MetadataType.file,
  MetadataType.signature,
];

/** A property as it is made: an initiative's names the initiative, and
 *  metadata its project or collection. A plug-in's names neither. */
export interface NewProperty {
  name: string;
  type: MetadataType;
  options?: PropertyOption[] | null;
  currency?: CurrencyCode | null;
  counter?: CounterSettingsInput | null;
  initiative_id?: number;
  project_id?: number | null;
  collection_id?: number | null;
}

/** Makes a property, answering with it as made (`D`). A failure is told by
 *  this, and rejects. A method, whose parameter TypeScript checks both ways:
 *  one that makes only an initiative's is taken where an initiative is given. */
export type CreateProperty<D extends PropertyDefinition = PropertyDefinition> = {
  create(property: NewProperty): Promise<D>;
}["create"];

/** What a property is defined as besides its name: its type, and what that
 *  type asks for. */
export type DefinitionSettings = Pick<NewProperty, "type" | "options" | "currency" | "counter">;

/** Why a definition can't be made as it stands, or null: a select that
 *  offers no option with a label, or a counter whose settings don't hold. */
export const definitionProblem = ({
  type,
  options,
  counter,
}: DefinitionSettings): "noOptions" | "counter" | null => {
  if (typeRequiresOptions(type) && !(options ?? []).some((option) => option.label.trim())) {
    return "noOptions";
  }
  if (type === MetadataType.counter && !counterSettingsValid(counter ?? {})) return "counter";
  return null;
};

/** The colour an option without one of its own is shown in. */
const OPTION_COLOR = "#64748B";

/**
 * A property's type, picked from `types` beside its `name` field, and what
 * the type asks for under them: a select's options, money's currency, a
 * counter's step and bounds. Changing the type keeps what the new type uses
 * and drops the rest; a select starts with one option to fill in. A type
 * offered alone (an existing property's, which can't change) can't be
 * changed here. A new option's value is `optionValue`'s, or none, for its
 * label to name it as it is made; with `optionColors`, each option has a
 * colour too, where there is room for a picker beside it.
 */
export const DefinitionFields = <D extends DefinitionSettings>({
  name,
  value,
  onChange,
  types = PROPERTY_TYPES,
  optionValue = () => "",
  optionColors = false,
}: {
  name: ReactNode;
  value: D;
  onChange: (next: D) => void;
  types?: readonly MetadataType[];
  optionValue?: () => string;
  optionColors?: boolean;
}) => {
  const { t } = useTranslation("properties");
  const defaultCurrency = useDefaultCurrency();
  const TypeIcon = iconForPropertyType(value.type);
  const options = value.options ?? [];
  const newOption = (): PropertyOption => ({ value: optionValue(), label: "" });
  const setOptions = (next: PropertyOption[]) => onChange({ ...value, options: next });
  const setType = (type: MetadataType) =>
    onChange({
      ...value,
      type,
      options: typeRequiresOptions(type) ? (options.length > 0 ? options : [newOption()]) : null,
      currency: type === MetadataType.currency ? (value.currency ?? defaultCurrency) : null,
      counter: type === MetadataType.counter ? (value.counter ?? {}) : null,
    });

  return (
    <div className="space-y-3">
      <div className="grid grid-cols-pair gap-3">
        {name}
        <Field label={t("picker.typeLabel")}>
          <Select
            value={value.type}
            onValueChange={(next) => setType(next as MetadataType)}
            disabled={types.length < 2}
          >
            <SelectTrigger>
              <span className="flex min-w-0 items-center gap-2">
                <TypeIcon className="h-4 w-4 shrink-0" />
                <span className="truncate">{t(`types.${value.type}`)}</span>
              </span>
            </SelectTrigger>
            <SelectContent>
              {types.map((type) => {
                const Icon = iconForPropertyType(type);
                const label = t(`types.${type}`);
                return (
                  <SelectItem key={type} value={type} textValue={label}>
                    <span className="flex items-center gap-2">
                      <Icon className="h-4 w-4 shrink-0" />
                      {label}
                    </span>
                  </SelectItem>
                );
              })}
            </SelectContent>
          </Select>
        </Field>
      </div>

      {value.type === MetadataType.currency ? (
        <Field label={t("currency.label")}>
          <CurrencySelect
            value={value.currency ?? defaultCurrency}
            onChange={(currency) => onChange({ ...value, currency })}
          />
        </Field>
      ) : null}

      {value.type === MetadataType.counter ? (
        <CounterSettingsFields
          value={value.counter ?? {}}
          onChange={(counter) => onChange({ ...value, counter })}
        />
      ) : null}

      {typeRequiresOptions(value.type) ? (
        <fieldset className="space-y-2">
          <legend className="font-medium text-sm">{t("manager.optionsLabel")}</legend>
          {options.length === 0 ? (
            <p className="text-muted-foreground text-sm">{t("picker.optionsRequired")}</p>
          ) : null}
          <ul className="space-y-2">
            {options.map((option, index) => (
              // Keyed by place, not by what is typed: keying on the label
              // remounts the input on every keystroke and steals focus.
              <li key={index} className="flex items-center gap-2">
                <Input
                  value={option.label}
                  onChange={(event) =>
                    setOptions(
                      options.map((each, i) =>
                        i === index ? { ...each, label: event.target.value } : each
                      )
                    )
                  }
                  placeholder={t("picker.optionLabelPlaceholder")}
                  aria-label={t("picker.optionLabelPlaceholder")}
                  maxLength={100}
                  className="h-8 flex-1"
                />
                {optionColors ? (
                  <ColorPickerPopover
                    value={option.color ?? OPTION_COLOR}
                    onChangeComplete={(color) =>
                      setOptions(
                        options.map((each, i) => (i === index ? { ...each, color } : each))
                      )
                    }
                    triggerLabel={t("manager.colorLabel")}
                    className="w-32 shrink-0"
                  />
                ) : null}
                <Button
                  type="button"
                  variant="ghost"
                  size="icon-sm"
                  onClick={() => setOptions(options.filter((_, i) => i !== index))}
                  aria-label={t("picker.removeOption")}
                >
                  <Trash2 className="h-4 w-4" />
                </Button>
              </li>
            ))}
          </ul>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => setOptions([...options, newOption()])}
          >
            <Plus className="h-4 w-4" />
            {t("picker.addOption")}
          </Button>
        </fieldset>
      ) : null}
    </div>
  );
};

/**
 * A new property for an initiative, or metadata of one of its projects or
 * collections: its name, its type and, for a select, its options, for money
 * its currency, for a counter its step and bounds. Where an item's properties
 * are added to, and where a layout adds a field, it is the one way either is
 * made there.
 *
 * Given an `owner` that may also hold it, it asks whose it is: the owner's
 * metadata, or the initiative's property.
 */
export const NewPropertyForm = ({
  initiativeId,
  owner,
  create,
  name: startName = "",
  type: startType = MetadataType.text,
  onCreated,
  onCancel,
  onPendingChange,
}: {
  /** The initiative it is made in; none for a plug-in's own. */
  initiativeId?: number;
  /** The project or collection it may be metadata of; left out, it is the
   *  initiative's property. */
  owner?: MetadataOwner;
  create: CreateProperty;
  /** What the name starts as: what was searched for, say. */
  name?: string;
  /** The type it starts as. */
  type?: MetadataType;
  onCreated: (definition: PropertyDefinition) => void;
  onCancel: () => void;
  /** Told when creating starts and ends. */
  onPendingChange?: (pending: boolean) => void;
}) => {
  const { t } = useTranslation(["properties", "ui"]);
  const [newName, setNewName] = useState(startName);
  // An owner's metadata, until the initiative's property is asked for.
  const [owned, setOwned] = useState(owner !== undefined);
  const defaultCurrency = useDefaultCurrency();
  const [definition, setDefinition] = useState<DefinitionSettings>(() => ({
    type: startType,
    options: typeRequiresOptions(startType) ? [{ value: "", label: "" }] : null,
    currency: startType === MetadataType.currency ? defaultCurrency : null,
    counter: startType === MetadataType.counter ? {} : null,
  }));
  const [pending, setPending] = useState(false);
  const canSubmit = newName.trim() !== "" && definitionProblem(definition) === null;

  const handleCreate = async () => {
    const name = newName.trim();
    if (!canSubmit) return;
    const { type, options, currency, counter } = definition;
    const payload: NewProperty = {
      name,
      type,
      ...(initiativeId === undefined ? {} : { initiative_id: initiativeId }),
      ...ownerColumns(owned ? owner : undefined),
      options: typeRequiresOptions(type) ? normalizeOptionList(options ?? []) : undefined,
      ...(type === MetadataType.currency ? { currency } : {}),
      ...(type === MetadataType.counter ? { counter } : {}),
    };
    setPending(true);
    onPendingChange?.(true);
    try {
      onCreated(await create(payload));
    } catch {
      // `create` tells of the failure.
    } finally {
      setPending(false);
      onPendingChange?.(false);
    }
  };

  return (
    <div className="space-y-3 p-3">
      <div className="font-medium text-sm">
        {t(owned ? "properties:picker.createPropertyHeading" : "properties:picker.createHeading")}
      </div>
      {owner !== undefined ? (
        <div className="space-y-2">
          <Label htmlFor="property-new-owner" className="font-normal text-xs">
            {t("properties:picker.ownerLabel")}
          </Label>
          <Select
            value={owned ? owner.kind : "initiative"}
            onValueChange={(value) => setOwned(value !== "initiative")}
          >
            <SelectTrigger id="property-new-owner">
              <span className="truncate">
                {t(`properties:picker.owner.${owned ? owner.kind : "initiative"}`)}
              </span>
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={owner.kind}>
                {t(`properties:picker.owner.${owner.kind}`)}
              </SelectItem>
              <SelectItem value="initiative">{t("properties:picker.owner.initiative")}</SelectItem>
            </SelectContent>
          </Select>
        </div>
      ) : null}
      <DefinitionFields
        name={
          <Field label={t("properties:picker.namePlaceholder")}>
            <Input
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              placeholder={t("properties:picker.namePlaceholder")}
              autoFocus
            />
          </Field>
        }
        value={definition}
        onChange={setDefinition}
      />

      <div className="flex gap-2">
        <Button
          type="button"
          size="sm"
          className="flex-1"
          onClick={() => void handleCreate()}
          disabled={!canSubmit || pending}
        >
          {t("properties:picker.createButton")}
        </Button>
        <Button type="button" size="sm" variant="outline" onClick={onCancel} disabled={pending}>
          {t("ui:cancel")}
        </Button>
      </div>
    </div>
  );
};
