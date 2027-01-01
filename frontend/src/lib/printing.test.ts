import { Capacitor } from "@capacitor/core";
import { HttpResponse, http } from "msw";
import { describe, expect, it, vi } from "vitest";

import { server } from "@/__tests__/helpers/msw-server";

const previewPdf = vi.hoisted(() => vi.fn(async (_shown: { pdf: ArrayBuffer }) => {}));
vi.mock("@/plugins/desktop", () => ({ default: { previewPdf } }));

import { printPdf } from "./printing";

describe("printing a PDF in the desktop app", () => {
  it("hands the file to the preview window, and never an error page", async () => {
    vi.spyOn(Capacitor, "getPlatform").mockReturnValue("electron");
    server.use(
      http.get("*/stored.pdf", () => new HttpResponse("%PDF")),
      http.get("*/gone.pdf", () => new HttpResponse("gone", { status: 404 }))
    );
    await printPdf("http://localhost/stored.pdf", "Minutes");
    await printPdf(new Blob(["%PDF"]), "Notes");
    expect(previewPdf).toHaveBeenCalledWith({ pdf: expect.anything(), title: "Minutes" });
    expect(previewPdf).toHaveBeenCalledWith({ pdf: expect.anything(), title: "Notes" });
    expect(previewPdf.mock.calls.map(([{ pdf }]) => pdf.byteLength)).toEqual([4, 4]);

    await expect(printPdf("http://localhost/gone.pdf", "Gone")).rejects.toThrow("404");
    expect(previewPdf).toHaveBeenCalledTimes(2);
  });
});
