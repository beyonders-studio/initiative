/**
 * Where signing in should land, when the trip started somewhere else.
 *
 * A sign-in that interrupted something carries the interrupted address along
 * as `next`, and three places read it back: the guard that put it there, the
 * login page, and the provider URL an SSO sign-in leaves for. They agree on
 * one reading, here, so a path one of them carries is a path the others honour.
 *
 * Somewhere in this app only. The value arrives from a URL, so it is resolved
 * against this origin and kept only if it still points at this origin — which
 * is also what the server's own reading of `next` asks of it.
 */
export const returnPath = (next: string | null | undefined): string | null => {
  if (!next?.startsWith("/")) return null;
  try {
    const resolved = new URL(next, window.location.origin);
    if (resolved.origin !== window.location.origin) return null;
    return `${resolved.pathname}${resolved.search}${resolved.hash}`;
  } catch {
    return null;
  }
};

/** Where a provider's sign-in starts, carrying the path to land on after it.
 *  With `reauth`, it is a proof: the provider signs the person in afresh. With
 *  `invite`, the sign-in can make the account the invite is for. */
export const providerSignInHref = (
  loginUrl: string,
  next: string | null | undefined,
  { reauth = false, invite }: { reauth?: boolean; invite?: string | null } = {}
): string => {
  const path = returnPath(next);
  const query = [
    path && `next=${encodeURIComponent(path)}`,
    reauth && "reauth=true",
    invite && `invite=${encodeURIComponent(invite)}`,
  ]
    .filter(Boolean)
    .join("&");
  return query ? `${loginUrl}?${query}` : loginUrl;
};

/** Where a provider's sign-in made as a proof in a window of its own returns:
 *  the callback page reports it to the page that asked, rather than going on. */
export const PROVIDER_PROOF_RETURN = "/provider-proof";

/** The path a provider's sign-in should return to: the page it began on. */
export const currentSpaPath = (): string => `${window.location.pathname}${window.location.search}`;
