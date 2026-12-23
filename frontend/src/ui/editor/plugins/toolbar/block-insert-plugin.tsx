import { PlusIcon } from "lucide-react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuTrigger } from "@/ui/dropdown-menu";
import { entry } from "@/ui/editor/plugins/toolbar/action-menu";
import {
  type HostAction,
  useBlockInsertActions,
} from "@/ui/editor/plugins/toolbar/toolbar-actions";

/** A notice's insert menu: pictures, tables, embeds and what the host adds. */
export function BlockInsertPlugin({ hostActions }: { hostActions: readonly HostAction[] }) {
  const { t } = useTranslation("editor");
  const actions = useBlockInsertActions(hostActions);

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
