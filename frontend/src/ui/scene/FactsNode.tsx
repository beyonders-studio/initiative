/**
 * A thing's facts, drawn the way its card draws them: who has it and when as
 * small muted lines, then a badge for each of the rest, worn as the card wears
 * it, so a priority's badge reads here as it does on a board.
 */

import { useTranslation } from "react-i18next";

import { Badge, type BadgeProps } from "@/ui/badge";
import { cn } from "@/ui/lib/utils";

import { factValue } from "./format";
import type { SceneNode, Tone } from "./sceneSpec";
import { toneTextClass } from "./tone";

type Node = Extract<SceneNode, { kind: "facts" }>;

const BADGES: Partial<Record<Tone, BadgeProps["variant"]>> = {
  accent: "default",
  warning: "warning",
  negative: "destructive",
};

export function FactsNode({ node }: { node: Node }) {
  const { t } = useTranslation("ui");
  const named = (label: string | undefined, text: string) =>
    label ? t("scene.fact", { label, value: text }) : text;

  return (
    <div className="space-y-2">
      {node.lines?.length ? (
        <ul className="space-y-0.5 text-muted-foreground text-sm">
          {node.lines.map((fact, index) => {
            const { text, tone } = factValue(fact);
            return (
              <li key={index} className={cn(tone && toneTextClass(tone))}>
                {named(fact.label, text)}
              </li>
            );
          })}
        </ul>
      ) : null}
      {node.badges?.length ? (
        <ul className="flex flex-wrap gap-1.5">
          {node.badges.map((fact, index) => {
            // Several values (its tags) are a badge each, as on a card, after
            // the name of the list where it has one.
            if (Array.isArray(fact.value)) {
              return (
                <li key={index} className="flex flex-wrap items-center gap-1.5">
                  {fact.label ? (
                    <span className="text-muted-foreground text-xs">{fact.label}</span>
                  ) : null}
                  {fact.value.map((entry, at) => (
                    <Badge key={at} variant="secondary">
                      {entry}
                    </Badge>
                  ))}
                </li>
              );
            }
            const { text, tone } = factValue(fact);
            return (
              <li key={index}>
                <Badge variant={(tone && BADGES[tone]) || "secondary"}>
                  {named(fact.label, text)}
                </Badge>
              </li>
            );
          })}
        </ul>
      ) : null}
    </div>
  );
}
