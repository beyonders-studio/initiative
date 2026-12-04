/**
 * The export card every tool's Advanced section carries.
 *
 * An export hands the whole thing over, so it is offered to whoever may also
 * delete it — the owner rung, which the server checks again. It opens the
 * export wizard for this one entity, as the Send dialog on its page does.
 */

import { useTranslation } from "react-i18next";

import { ItemExportButton, itemExportFormats } from "@/components/exports/ItemExportButton";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/ui/card";

import { useToolSettings } from "./ToolSettingsContext";

export const ToolExportCard = () => {
  const { t } = useTranslation("common");
  const { tool, entity, exportFormats } = useToolSettings();
  if (!entity.can.export || itemExportFormats(tool, entity, exportFormats).length === 0) {
    return null;
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>{t("toolSettings.export.title")}</CardTitle>
        <CardDescription>{t("toolSettings.export.description")}</CardDescription>
      </CardHeader>
      <CardContent>
        <ItemExportButton tool={tool} item={entity} formats={exportFormats} variant="default" />
      </CardContent>
    </Card>
  );
};
