import { isAxiosError } from "axios";

import type { Problem } from "@/api/generated/initiativeAPI.schemas";
import i18n from "@/i18n";
import { kindNames } from "@/lib/tools";
import { listFormat } from "@/ui/lib/intl";

/** Loose translation function that accepts dynamic keys without strict type checking. */
const translate = i18n.t.bind(i18n) as (key: string, options?: Record<string, unknown>) => string;

/** The body of a refusal, empty for an error that carries none. */
const problemIn = (error: unknown): Partial<Problem> =>
  (error as { response?: { data?: Problem } } | null | undefined)?.response?.data ?? {};

/** The fields a refusal names, one a line: a built-in field by its id, in the
 *  reader's words, and a property by its own name. */
const fieldList = (fields: string): string =>
  listFormat(i18n.language).format(
    fields
      .split("\n")
      .map((field) => translate(`requiredFields.${field}`, { ns: "errors", defaultValue: field }))
  );

/** The people a refusal names, one a line: an empty one is someone who has
 *  left the community. */
const nameList = (names: string): string =>
  listFormat(i18n.language).format(
    names.split("\n").map((name) => name || translate("formerMember", { ns: "common" }))
  );

/**
 * What a refusal's `params` fill its wording with. A `kind` names the thing
 * refused — "Project not found" — in the forms `kindNames` gives; `fields`
 * names the fields it lacks, and `names` the people it waits on.
 */
function interpolation(params: Problem["params"]): Record<string, string | number> {
  if (!params) return {};
  return {
    ...params,
    ...(params.kind ? kindNames(String(params.kind), translate) : {}),
    ...(params.fields ? { fields: fieldList(String(params.fields)) } : {}),
    ...(params.names != null ? { names: nameList(String(params.names)) } : {}),
  };
}

/** An action on many things that stopped partway: `done` of the `total`
 *  things asked for went through before `reason` refused the rest. */
export class StoppedPartway extends Error {
  constructor(
    readonly done: number[],
    readonly total: number,
    readonly reason: unknown
  ) {
    super("stopped partway");
  }
}

/**
 * Extract a user-facing error message from an API error response.
 *
 * The refusal's code in the reader's language, then the API's own English for
 * a code this build has no wording for. A request the API could not read
 * (`REQUEST_INVALID`) says nothing a person can act on, so the caller's
 * fallback is said instead.
 */
export function getErrorMessage(error: unknown, fallbackKey?: string): string {
  if (error instanceof StoppedPartway) {
    return translate("stoppedPartway", {
      ns: "errors",
      count: error.done.length,
      total: error.total,
      reason: getErrorMessage(error.reason, fallbackKey),
    });
  }

  const { code, detail, params } = problemIn(error);
  if (fallbackKey && code === "REQUEST_INVALID") return translate(fallbackKey);
  const localized =
    code && translate(code, { ns: "errors", defaultValue: "", ...interpolation(params) });
  return localized || detail || translate(fallbackKey ?? "errors:fallback");
}

/**
 * What a change was refused for leaving empty that the page it would be on
 * requires (`REQUIRED_FIELDS_MISSING`), each by its key (`requiredKey`), for a
 * caller that asks for them and sends the change again; null for any other
 * failure.
 */
export function requiredKeysIn(error: unknown): string[] | null {
  const { code, params } = problemIn(error);
  const keys = code === "REQUIRED_FIELDS_MISSING" && params?.keys;
  return keys ? String(keys).split("\n") : null;
}

/** What each refusal until a form is answered is about: an answer to an
 *  event, or a join or request to join an initiative. */
const FORM_ASKED_SUBJECTS: Record<string, string> = {
  FORM_REQUIRED_TO_RSVP: "calendar_event",
  FORM_JOIN_FORM_UNANSWERED: "initiative",
};

/**
 * The form a change was refused for until the person answers it, and what
 * the answer is about, for a caller that opens it and sends the change again;
 * null for any other failure.
 */
export function formAskedIn(
  error: unknown
): { formId: number; subject: { kind: string; id: number } } | null {
  const { code, params } = problemIn(error);
  const kind = FORM_ASKED_SUBJECTS[code ?? ""];
  if (kind === undefined) return null;
  const formId = Number(params?.form_id);
  const id = Number(params?.subject_id);
  return formId > 0 && id > 0 ? { formId, subject: { kind, id } } : null;
}

/**
 * The backend error code an error carries, if it has one.
 *
 * For the callers that have to branch on *which* failure it was rather than
 * just show it — the codes (`app/core/messages.py`) are the machine-readable
 * half of the same contract `getErrorMessage` localizes.
 */
export const getErrorCode = (error: unknown): string | null => problemIn(error).code ?? null;

/**
 * A plug-in's own words in a refusal, by language: the `message` a vendor check
 * or a connection's `after_connect` refused with, which the API sends as JSON
 * in `params`. Empty when it sent none.
 */
export function pluginMessageIn(error: unknown): Record<string, string> {
  const raw = problemIn(error).params?.message;
  if (!raw) return {};
  try {
    const parsed: unknown = JSON.parse(String(raw));
    return parsed && typeof parsed === "object" ? (parsed as Record<string, string>) : {};
  } catch {
    // A message that is not JSON is shown as the code's own wording.
    return {};
  }
}

/**
 * The localized message for a backend code that did not arrive as an error.
 *
 * Some endpoints answer 200 and report the outcome in the body — a reachability
 * check says whether it reached rather than failing. The code means the same
 * thing either way, so it is looked up the same way.
 */
export function messageForCode(code: string | null | undefined, fallbackKey: string): string {
  if (code) {
    const translated = translate(`errors:${code}`);
    if (translated !== `errors:${code}`) return translated;
  }
  return translate(fallbackKey);
}

/**
 * Extract the HTTP status code from an error, if available.
 */
export function getHttpStatus(error: unknown): number | null {
  if (isAxiosError(error)) {
    return error.response?.status ?? null;
  }
  return null;
}
