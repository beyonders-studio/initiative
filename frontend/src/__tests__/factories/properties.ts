import {
  type PropertyDefinitionGroup,
  type PropertyDefinitionRead,
  type PropertyOption,
  type PropertySummary,
  PropertyType,
} from "@/api/generated/initiativeAPI.schemas";

let counter = 0;

export function resetCounter(): void {
  counter = 0;
}

export function buildPropertyDefinition(
  overrides: Partial<PropertyDefinitionRead> = {}
): PropertyDefinitionRead {
  counter++;
  return {
    id: counter,
    initiative_id: 1,
    name: "Priority",
    type: PropertyType.text,
    position: 0,
    color: null,
    options: null,
    currency: null,
    counter: null,
    owner: "project",
    owner_id: 1,
    own: false,
    created_at: "2026-04-22T00:00:00.000Z",
    updated_at: "2026-04-22T00:00:00.000Z",
    ...overrides,
  };
}

/** One owner's definitions, as the initiative's settings list them: a
 *  project's unless another owner is given. */
export function buildPropertyGroup(
  overrides: Partial<PropertyDefinitionGroup> = {}
): PropertyDefinitionGroup {
  return {
    owner: "project",
    owner_id: 1,
    own: false,
    name: "Launch",
    definitions: [],
    ...overrides,
  };
}

export function buildPropertyOption(overrides: Partial<PropertyOption> = {}): PropertyOption {
  return {
    value: "draft",
    label: "Draft",
    color: null,
    ...overrides,
  };
}

export function buildPropertySummary(overrides: Partial<PropertySummary> = {}): PropertySummary {
  counter++;
  return {
    property_id: counter,
    name: `Property ${counter}`,
    type: PropertyType.text,
    owner: null,
    owner_id: null,
    own: false,
    install_id: null,
    key: null,
    options: null,
    currency: null,
    counter: null,
    value: "",
    ...overrides,
  };
}
