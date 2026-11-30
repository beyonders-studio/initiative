import { useTranslation } from "react-i18next";

import { useCommunityForms } from "@/hooks/useForms";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";

/** The select's value for no form. */
const NO_FORM = "none";

/**
 * One of the community's own forms, or none: what an initiative's join form
 * and the community's entry form are picked from. One set by somebody who
 * can open a form the reader can't is said to be that.
 */
export const CommunityFormSelect = ({
  value,
  onChange,
  disabled = false,
  className,
}: {
  value: number | null;
  onChange: (next: number | null) => void;
  disabled?: boolean;
  className?: string;
}) => {
  const { t } = useTranslation("forms");
  const forms = useCommunityForms().data?.items ?? [];
  const unknown = value !== null && !forms.some((form) => form.id === value);
  return (
    <Select
      value={value === null ? NO_FORM : String(value)}
      onValueChange={(next) => onChange(next === NO_FORM ? null : Number(next))}
      disabled={disabled}
    >
      <SelectTrigger className={className}>
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        <SelectItem value={NO_FORM}>{t("pick.none")}</SelectItem>
        {unknown ? <SelectItem value={String(value)}>{t("pick.unreadable")}</SelectItem> : null}
        {forms.map((form) => (
          <SelectItem key={form.id} value={String(form.id)}>
            {form.name}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
};
