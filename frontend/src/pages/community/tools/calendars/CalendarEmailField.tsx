import { EmailAddressField } from "@/components/email/EmailAddressField";
import { useToolSettings } from "@/pages/community/tools/settings/ToolSettingsContext";

/** A calendar's email address, inside its settings' Details card. */
export const CalendarEmailField = () => {
  const { entity } = useToolSettings();
  return (
    <EmailAddressField target={{ kind: "calendar_id", id: entity.id }} canEdit={entity.can.edit} />
  );
};
