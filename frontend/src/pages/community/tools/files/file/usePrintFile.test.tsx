import { fireEvent, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ownerCan } from "@/__tests__/factories";
import { communityHttp } from "@/__tests__/helpers/communityHttp";
import { server } from "@/__tests__/helpers/msw-server";
import { renderWithProviders } from "@/__tests__/helpers/render";
import { FileType, type ToolCan } from "@/api/generated/initiativeAPI.schemas";

const printed = vi.hoisted(() => ({
  canPrint: vi.fn(() => true),
  printPdf: vi.fn(async (_pdf: Blob, _title: string) => {}),
  printPicture: vi.fn(async (_picture: Blob, _title: string) => {}),
}));
vi.mock("@/lib/printing", () => printed);
vi.mock("@/lib/csv", () => ({ downloadBlob: vi.fn() }));
vi.mock("@/lib/mascotToast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock("@excalidraw/excalidraw", () => ({
  exportToSvg: vi.fn(async () => document.createElementNS("http://www.w3.org/2000/svg", "svg")),
}));

import { downloadBlob } from "@/lib/csv";
import { toast } from "@/lib/mascotToast";

import { usePrintFile } from "./usePrintFile";

const save = vi.fn(async () => {});

const Page = ({
  type,
  can = ownerCan(),
  covered,
}: {
  type: FileType;
  can?: ToolCan;
  covered?: boolean;
}) =>
  usePrintFile({ id: 5, name: "Notes", can, file_type: type, content: {} }, save, covered).button;

describe("printing a file the editor keeps", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    printed.canPrint.mockReturnValue(true);
  });

  it("prints a document's PDF, and downloads nothing", async () => {
    let format: string | null = null;
    server.use(
      communityHttp.get("/exports/file", ({ request }) => {
        format = new URL(request.url).searchParams.get("format");
        return new HttpResponse("%PDF", { headers: { "Content-Type": "application/pdf" } });
      })
    );
    renderWithProviders(<Page type={FileType.lexical} />);
    await userEvent.click(screen.getByRole("button", { name: "Print" }));

    await waitFor(() => expect(printed.printPdf).toHaveBeenCalledTimes(1));
    expect(format).toBe("pdf");
    expect(printed.printPdf.mock.calls[0][1]).toBe("Notes");
    expect(downloadBlob).not.toHaveBeenCalled();
    expect(toast.success).not.toHaveBeenCalled();
  });

  it("prints a long document once its job is done", async () => {
    server.use(
      communityHttp.get("/exports/file", () => HttpResponse.json({ id: 9 }, { status: 202 })),
      communityHttp.get("/data-jobs/9", () =>
        HttpResponse.json({ id: 9, direction: "export", status: "done", source: "file" })
      ),
      communityHttp.get("/exports/jobs/9/download", () => new HttpResponse("%PDF"))
    );
    renderWithProviders(<Page type={FileType.lexical} />);
    await userEvent.click(screen.getByRole("button", { name: "Print" }));

    await waitFor(() => expect(printed.printPdf).toHaveBeenCalledTimes(1));
    expect(toast.success).toHaveBeenCalledWith(expect.stringMatching(/print window opens/));
    expect(downloadBlob).not.toHaveBeenCalled();
  });

  it("asks for the PDF only once the latest edits are stored", async () => {
    let stored = () => {};
    save.mockImplementationOnce(
      () =>
        new Promise<void>((resolve) => {
          stored = resolve;
        })
    );
    const asked = vi.fn();
    server.use(
      communityHttp.get("/exports/file", () => {
        asked();
        return new HttpResponse("%PDF");
      })
    );
    renderWithProviders(<Page type={FileType.lexical} />);
    await userEvent.click(screen.getByRole("button", { name: "Print" }));
    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
    expect(asked).not.toHaveBeenCalled();

    stored();
    await waitFor(() => expect(printed.printPdf).toHaveBeenCalledTimes(1));
    expect(asked).toHaveBeenCalledTimes(1);
  });

  it("prints no older copy when the edits can't be stored", async () => {
    const logged = vi.spyOn(console, "error").mockImplementation(() => {});
    save.mockRejectedValueOnce(new Error("offline"));
    const asked = vi.fn();
    server.use(
      communityHttp.get("/exports/file", () => {
        asked();
        return new HttpResponse("%PDF");
      })
    );
    renderWithProviders(<Page type={FileType.lexical} />);
    await userEvent.click(screen.getByRole("button", { name: "Print" }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1));
    expect(asked).not.toHaveBeenCalled();
    logged.mockRestore();
  });

  it("prints a whiteboard as its picture", async () => {
    renderWithProviders(<Page type={FileType.excalidraw} />);
    await userEvent.click(screen.getByRole("button", { name: "Print" }));
    await waitFor(() => expect(printed.printPicture).toHaveBeenCalledTimes(1));
    expect(printed.printPicture.mock.calls[0][0].type).toBe("image/svg+xml");
  });

  it("prints on Ctrl+P, but not while an older version is drawn in its place", async () => {
    const older = renderWithProviders(<Page type={FileType.excalidraw} covered />);
    expect(fireEvent.keyDown(window, { key: "p", ctrlKey: true })).toBe(true);
    older.unmount();

    renderWithProviders(<Page type={FileType.excalidraw} />);
    expect(fireEvent.keyDown(window, { key: "p", ctrlKey: true })).toBe(false);
    await waitFor(() => expect(printed.printPicture).toHaveBeenCalledTimes(1));
  });

  it("is only for whoever may export the file, where printing works", () => {
    const { unmount } = renderWithProviders(
      <Page type={FileType.lexical} can={{ ...ownerCan(), export: false }} />
    );
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    unmount();
    const sheet = renderWithProviders(<Page type={FileType.sheet} />);
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    sheet.unmount();
    printed.canPrint.mockReturnValue(false);
    renderWithProviders(<Page type={FileType.lexical} />);
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });
});
