import { Tool } from "@/api/generated/initiativeAPI.schemas";
import { ToolIndexPage } from "@/pages/community/tools/ToolIndexPage";

type ContactsViewProps = {
  /** The initiative this list belongs to. */
  fixedInitiativeId: number;
  canCreate?: boolean;
};

/** An initiative's contacts: a table by name, as cards, or by tag. */
export const ContactsView = (props: ContactsViewProps) => (
  <ToolIndexPage tool={Tool.contact} {...props} />
);
