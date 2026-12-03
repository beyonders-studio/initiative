import { EraserIcon } from "lucide-react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import { useClearFormatting } from "@/ui/editor/plugins/toolbar/toolbar-actions";

export function ClearFormattingToolbarPlugin() {
  const clearFormatting = useClearFormatting();
  const { t } = useTranslation("editor");

  return (
    <Button
      variant="ghost"
      size="icon-sm"
      onClick={clearFormatting}
      title={t("clearFormatting")}
      aria-label={t("clearFormatting")}
      type="button"
    >
      <EraserIcon className="size-4" />
    </Button>
  );
}
