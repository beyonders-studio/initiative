import { AxiosError, AxiosHeaders } from "axios";
import { describe, expect, it } from "vitest";

import { getErrorCode, getErrorMessage } from "./errorMessage";

/** An AxiosError carrying the body the API actually returns. */
function apiError(status: number, data: unknown): AxiosError {
  const error = new AxiosError("request failed", "ERR_BAD_REQUEST");
  error.response = {
    status,
    statusText: "",
    data,
    headers: new AxiosHeaders(),
    config: { headers: new AxiosHeaders() },
  };
  return error;
}

/** A request the API could not read, or one a validator refused by name. */
const invalid = (code = "REQUEST_INVALID") =>
  apiError(422, { code, detail: "English", errors: [{ pointer: "#/title", detail: "Too long" }] });

describe("getErrorMessage", () => {
  it("localizes the code", () => {
    const refused = apiError(400, { code: "RESERVED_SIGIL_IN_NAME", detail: "English" });
    expect(getErrorMessage(refused)).toBe("Names and titles can’t contain # or @.");
    expect(getErrorMessage(invalid("RESERVED_SIGIL_IN_NAME"), "errors:fallback")).toBe(
      "Names and titles can’t contain # or @."
    );
  });

  it("says the caller's fallback for a request the API could not read", () => {
    expect(getErrorMessage(invalid(), "errors:fallback")).toBe(
      "Something went wrong. Please try again."
    );
    expect(getErrorMessage(invalid())).toBe("Something in that request isn't right.");
  });

  it("says the API's own wording for a code it has none for", () => {
    const refused = apiError(400, { code: "NEWER_THAN_THIS_BUILD", detail: "Something specific" });
    expect(getErrorMessage(refused, "errors:fallback")).toBe("Something specific");
  });

  it("falls back when nothing came back to read", () => {
    const lost = new AxiosError("Network Error", "ERR_NETWORK");
    expect(getErrorMessage(lost)).toBe("Something went wrong. Please try again.");
    expect(getErrorMessage(null, "errors:RATE_LIMITED")).toBe(
      "Too many requests. Please wait a moment and try again."
    );
  });

  it("names the kind a shared refusal is about", () => {
    expect(getErrorMessage(apiError(404, { code: "NOT_FOUND", params: { kind: "file" } }))).toBe(
      "File not found"
    );
    expect(
      getErrorMessage(apiError(403, { code: "NO_ACCESS", params: { kind: "calendar_event" } }))
    ).toBe("You don't have access to this event");
  });

  it("names the fields a person left empty, built-ins in the reader's words", () => {
    expect(
      getErrorMessage(
        apiError(400, { code: "REQUIRED_FIELDS_MISSING", params: { fields: "dates\nSize" } })
      )
    ).toBe("Fill in what is required first: Start and due dates and Size.");
  });
});

describe("getErrorCode", () => {
  it("reads the code, and is null for an error without one", () => {
    expect(getErrorCode(apiError(403, { code: "FORBIDDEN", detail: "English" }))).toBe("FORBIDDEN");
    expect(getErrorCode(apiError(404, { detail: "Not Found" }))).toBeNull();
    expect(getErrorCode(new AxiosError("Network Error", "ERR_NETWORK"))).toBeNull();
  });
});
