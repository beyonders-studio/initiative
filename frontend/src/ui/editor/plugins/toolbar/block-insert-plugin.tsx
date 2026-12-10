import { PlusIcon } from "lucide-react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuTrigger } from "@/ui/dropdown-menu";
import { entry } from "@/ui/editor/plugins/toolbar/menu-bar-plugin";
import {
  type InsertAction,
  useBlockInsertActions,
} from "@/ui/editor/plugins/toolbar/toolbar-actions";

/** The insert menu: pictures, tables, embeds and the rest. */
export function BlockInsertPlugin(props: { rich: boolean; hostActions: readonly InsertAction[] }) {
  const { t } = useTranslation("editor");
  const actions = useBlockInsertActions(props);

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="icon-sm"
          aria-label={t("insert")}
          title={t("insert")}
        >
          <PlusIcon className="size-4" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">{actions.map(entry)}</DropdownMenuContent>
    </DropdownMenu>
  );
}
