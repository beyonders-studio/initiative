import { useCallback, useMemo } from "react";

import { useFileFieldFiles } from "@/components/tools/files/useFileFieldFiles";
import type { PropertyEnv } from "@/ui/layouts/fieldEditors";
import type { CreateProperty } from "@/ui/properties/NewPropertyForm";
import { type PropertyOwner, tagDefinition } from "@/ui/properties/propertyHelpers";

import { useAppendPropertyOption, useCreateProperty, useOwnedDefinitions } from "./useProperties";
import { useCreateTag } from "./useTags";
import { useSearchMembers } from "./useUsers";

/**
 * What a page's property editors read and change through: the properties an
 * item in `initiativeId` may hold, with `owner`'s properties, and the
 * community's ways to make a property or an option, find its members and find
 * and read the initiative's files. One made without a project or collection
 * is a tag of the initiative's holding a value.
 */
export const usePropertyEnv = ({
  initiativeId,
  owner,
  enabled,
}: {
  initiativeId: number | null;
  owner?: PropertyOwner;
  /** Whether the definitions are read: where the reader may change the item. */
  enabled: boolean;
}): PropertyEnv => {
  const definitions = useOwnedDefinitions({
    initiativeId: initiativeId ?? undefined,
    owner,
    // A community's own item has no initiative's tags, but its tool's own.
    enabled: enabled && (initiativeId !== null || owner !== undefined),
  });
  const { mutateAsync: createDefinition } = useCreateProperty();
  const { mutateAsync: createTag } = useCreateTag();
  const createProperty = useCallback<CreateProperty>(
    async ({ owner, owner_id, initiative_id, ...made }) =>
      owner !== undefined && owner_id !== undefined
        ? createDefinition({ ...made, owner, owner_id })
        : tagDefinition({ ...(await createTag({ ...made, initiative_id })), type: made.type }),
    [createDefinition, createTag]
  );
  const appendOption = useAppendPropertyOption();
  const searchMembers = useSearchMembers();
  const files = useFileFieldFiles(initiativeId);
  return useMemo(
    () => ({ definitions, createProperty, appendOption, searchMembers, files }),
    [definitions, createProperty, appendOption, searchMembers, files]
  );
};
