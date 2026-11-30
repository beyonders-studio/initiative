import { Tool } from "@/api/generated/initiativeAPI.schemas";
import { ToolIndexPage } from "@/pages/community/tools/ToolIndexPage";

type FormsViewProps = {
  /** The initiative this list belongs to. */
  fixedInitiativeId: number;
  canCreate?: boolean;
};

/** An initiative's forms: as cards, as a table, or by tag. */
export const FormsView = (props: FormsViewProps) => <ToolIndexPage tool={Tool.form} {...props} />;
