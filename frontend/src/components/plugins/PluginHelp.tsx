/**
 * A plug-in's own help, behind a "?": what its publisher wrote about using it,
 * in markdown, in the reader's language. Drawn on the plug-in's settings and
 * on the headers of its parts, and nowhere when it wrote none.
 */

import { CircleHelp } from "lucide-react";
import { useTranslation } from "react-i18next";

import { Markdown } from "@/components/markdown/Markdown";
import { Button } from "@/ui/button";
import { type LocalizedText, localized } from "@/ui/lib/localized";
import { cn } from "@/ui/lib/utils";
import { Popover, PopoverContent, PopoverTrigger } from "@/ui/popover";

/** The help a plug-in's pinned definition carries, when it carries any. */
export const pluginHelp = (definition: object): LocalizedText | undefined => {
  const help = (definition as { help?: unknown }).help;
  return help && typeof help === "object" ? (help as LocalizedText) : undefined;
};

export function PluginHelp({
  help,
  name,
  className,
}: {
  help: LocalizedText | undefined;
  /** What the community calls the plug-in. */
  name: string;
  className?: string;
}) {
  const { t, i18n } = useTranslation("plugins");
  const text = localized(help, i18n.language);
  if (!text) return null;
  const label = t("help.open", { name });
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button
          size="icon"
          variant="ghost"
          className={cn("h-7 w-7 shrink-0", className)}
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
