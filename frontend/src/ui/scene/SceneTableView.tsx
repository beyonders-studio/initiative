/**
 * The tabular twin of whatever a widget drew.
 *
 * Derived from the validated scene rather than from the widget, so it exists
 * for every widget — including ones this build has never seen — without any of
 * them doing anything. Drawn by the same trusted renderer as the scene, one
 * part under another as a long read is, so nothing new reaches the DOM.
 */

import { useTranslation } from "react-i18next";

import { SceneRenderer } from "./SceneRenderer";
import type { SceneNode } from "./sceneSpec";
import { sceneAsTables } from "./sceneTable";

export function SceneTableView({ node }: { node: SceneNode }) {
  const { t } = useTranslation("ui");
  const parts = sceneAsTables(node, t);

  if (parts.every((part) => part.kind === "table" && part.rows.length === 0)) {
    return (
      <div className="flex h-full w-full items-center justify-center p-2 text-center">
        <p className="text-muted-foreground text-sm">{t("scene.table.empty")}</p>
      </div>
    );
  }

  return (
    <SceneRenderer
      node={{
        kind: "stack",
        direction: "column",
        // Spaced as the scene itself was, so switching moves nothing but the
        // parts that change.
        gap: node.kind === "stack" ? node.gap : "md",
        scroll: true,
        children: parts,
      }}
    />
  );
}
