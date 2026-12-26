import { HttpResponse } from "msw";

import { buildPropertyDefinition, buildPropertyGroup } from "@/__tests__/factories/properties";
import type { PropertyDefinitionRead } from "@/api/generated/initiativeAPI.schemas";

import { communityHttp } from "../communityHttp";

/**
 * The definitions list as the server answers it: `properties`, or, asked for
 * an `owner`, that owner's own.
 */
export const definitionsHandler = (
  properties: PropertyDefinitionRead[],
  /** Each owner's, by its kind: a project's, a collection's, a calendar's. */
  owned: Partial<Record<string, PropertyDefinitionRead[]>> = {}
) =>
  communityHttp.get("/property-definitions", ({ request }) => {
    const owner = new URL(request.url).searchParams.get("owner");
    if (owner !== null) return HttpResponse.json({ items: owned[owner] ?? [] });
    return HttpResponse.json({ items: properties });
  });

/**
 * Default MSW handlers for the property endpoints.
 *
 * These provide permissive defaults so components can render without
 * explicit setup; individual tests override via `server.use(...)` when
 * they need to assert on specific request bodies or inject fixtures.
 */
export const propertyHandlers = [
  // ── Property definitions ──────────────────────────────────────────────────
  definitionsHandler([]),

  communityHttp.get("/property-definitions/by-owner", () =>
    HttpResponse.json({ groups: [buildPropertyGroup()] })
  ),

  communityHttp.post("/property-definitions/bulk-delete", () => {
    return new HttpResponse(null, { status: 204 });
  }),

  communityHttp.get("/property-definitions/delete-preview", () =>
    HttpResponse.json({ saved_views: 0 })
  ),

  communityHttp.post("/property-definitions/promote", async ({ request }) => {
    const body = (await request.json()) as Record<string, unknown>;
    return HttpResponse.json(
      buildPropertyDefinition({
        name: String(body.name),
        initiative_id: typeof body.initiative_id === "number" ? body.initiative_id : 1,
      })
    );
  }),

  communityHttp.post("/property-definitions", async ({ request }) => {
    const body = (await request.json()) as Record<string, unknown>;
    return HttpResponse.json(
      buildPropertyDefinition({
        name: (body.name as string) ?? "New property",
        type: (body.type as never) ?? "text",
        initiative_id: typeof body.initiative_id === "number" ? body.initiative_id : 1,
        options: (body.options as never) ?? null,
      })
    );
  }),

  communityHttp.patch("/property-definitions/:definitionId", async ({ params, request }) => {
    const id = Number(params.definitionId);
    const body = (await request.json()) as Record<string, unknown>;
    return HttpResponse.json({
      definition: buildPropertyDefinition({
        id,
        ...(body as Partial<ReturnType<typeof buildPropertyDefinition>>),
      }),
      orphaned_value_count: 0,
    });
  }),

  communityHttp.delete("/property-definitions/:definitionId", () => {
    return new HttpResponse(null, { status: 204 });
  }),

  // ── Set values ────────────────────────────────────────────────────────────
  // One route for every target. Echoes nothing back: the components under
  // test refetch the row rather than read the answer.
  communityHttp.put("/properties/:target/:entityId", () => HttpResponse.json({ items: [] })),
];
