/** Whether a request to `/tasks` is a project's for the other projects' tasks
 *  that are part of it, beside the one for its own. */
export const asksForPartOf = (request: Request) =>
  new URL(request.url).searchParams.get("conditions")?.includes('"linked"') ?? false;
