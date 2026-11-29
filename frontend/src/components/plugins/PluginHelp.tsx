/**
 * A plug-in's own help, behind a "?" where it is connected: how to set it up,
 * in markdown, in the reader's language. Nothing when it wrote none.
 */

import { CircleHelp } from "lucide-react";
import { useTranslation } from "react-i18next";

import { Markdown } from "@/components/markdown/Markdown";
import { Button } from "@/ui/button";
import { type LocalizedText, localized } from "@/ui/lib/localized";
import { Popover, PopoverContent, PopoverTrigger } from "@/ui/popover";

export function PluginHelp({
  definition,
  name,
}: {
  /** The plug-in's pinned definition, whose `help` this shows. */
  definition: object;
  /** What the community calls the plug-in. */
  name: string;
}) {
  const { t, i18n } = useTranslation("plugins");
  const text = localized((definition as { help?: LocalizedText }).help, i18n.language);
  if (!text) return null;
  const label = t("help.open", { name });
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button
          size="icon"
          variant="ghost"
          className="h-7 w-7 shrink-0"
          aria-label={label}
          title={label}
        >
          <CircleHelp className="h-4 w-4" aria-hidden />
        </Button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-80">
        <Markdown content={text} surface="comment" />
      </PopoverContent>
    </Popover>
  );
}
