/**
 * The version picker the form's tabs share.
 */

import { useTranslation } from "react-i18next";

import type { FormRead } from "@/api/generated/initiativeAPI.schemas";
import { useFormVersions } from "@/hooks/useForms";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";

/** Which published version a tab reads: the current one unless another is
 *  picked, newest first. */
export const VersionPicker = ({
  communityId,
  form,
  value,
  onChange,
}: {
  communityId: number;
  form: FormRead;
  value: number | null;
  onChange: (versionId: number) => void;
}) => {
  const { t } = useTranslation("forms");
  const versions = (useFormVersions(communityId, form.id).data?.items ?? []).filter(
    (version) => version.version_number != null
  );
  if (versions.length < 2) return null;
  return (
    <Select
      value={value === null ? undefined : String(value)}
      onValueChange={(v) => onChange(Number(v))}
    >
      <SelectTrigger className="w-auto min-w-44" aria-label={t("versions.pick")}>
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        {versions.map((version) => (
          <SelectItem key={version.id} value={String(version.id)}>
            {version.id === form.current_version_id
              ? t("versions.currentName", { number: version.version_number })
              : t("versions.name", { number: version.version_number })}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
};
