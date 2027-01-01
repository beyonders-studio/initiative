import { fireEvent, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithProviders } from "@/__tests__/helpers/render";
import { ActorKind, FileType, type FileVersionRead } from "@/api/generated/initiativeAPI.schemas";
import type { PlanPerson } from "@/components/imports/ImportPeopleStep";

// Avoid pulling in the real react-pdf (pdf.js worker) during tests.
vi.mock("react-pdf", () => ({
  Document: () => null,
  Page: () => null,
  pdfjs: { GlobalWorkerOptions: {}, version: "test" },
}));

// Fixed, predictable download URLs so we can assert which version is rendered.
vi.mock("@/lib/uploadUrl", () => ({
  resolveFileDownloadUrl: (id: number, _community: number, inline?: boolean) =>
    `/dl/${id}${inline ? "?inline=1" : ""}`,
  resolveFileVersionDownloadUrl: (id: number, vid: number, _community: number, inline?: boolean) =>
    `/dl/${id}/v/${vid}${inline ? "?inline=1" : ""}`,
}));

const putThumbnail = vi.fn();
const convertMutate = vi.fn();
const frame = new Blob(["frame"], { type: "image/webp" });

const frameSignals: AbortSignal[] = [];

vi.mock("@/lib/videoFrame", () => ({
  drawVideoFrame: (_url: string, signal: AbortSignal) => {
    frameSignals.push(signal);
    return Promise.resolve(frame);
  },
}));
let mockVersions: FileVersionRead[] = [];
let mockPeople: PlanPerson[] = [];

vi.mock("@/hooks/useFiles", () => ({
  useFileVersions: () => ({ data: mockVersions }),
  usePutVideoThumbnail: () => ({ mutate: putThumbnail }),
  useConvertFile: () => ({ mutate: convertMutate, isPending: false }),
  useFileConversion: () => ({ data: { people: mockPeople }, isFetching: false }),
  useUploadFileVersion: () => ({ mutateAsync: vi.fn() }),
  useFilePreview: () => ({
    data: { html: "<p>Hello</p>", subject: "Minutes", sender: "ana@example.com", attachments: [] },
    error: null,
  }),
}));

const printed = vi.hoisted(() => ({
  canPrint: vi.fn(() => true),
  canPrintPages: vi.fn(() => true),
  printElement: vi.fn(async () => {}),
  printMessage: vi.fn(async () => {}),
  printPdf: vi.fn(async () => {}),
  printPicture: vi.fn(async () => {}),
  printText: vi.fn(async () => {}),
}));
vi.mock("@/lib/printing", () => printed);
vi.mock("@/lib/mascotToast", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

// Import after mocks are registered.
import { toast } from "@/lib/mascotToast";

import { UploadedFileViewer } from "./UploadedFileViewer";

const buildVersion = (overrides: Partial<FileVersionRead>): FileVersionRead => ({
  id: 1,
  version_number: 1,
  file_content_type: "application/pdf",
  file_type: FileType.pdf,
  file_size: 100,
  original_filename: "doc.pdf",
  created_by: 1,
  created_by_kind: ActorKind.member,
  created_by_install: null,
  created_at: "2026-05-28T00:00:00Z",
  is_current: false,
  ...overrides,
});

const renderViewer = (props: Partial<Parameters<typeof UploadedFileViewer>[0]> = {}) =>
  renderWithProviders(
    <UploadedFileViewer
      fileId={5}
      communityId={7}
      initiativeId={3}
      fileUrl="/uploads/doc.pdf"
      contentType="application/pdf"
      originalFilename="doc.pdf"
      fileType={FileType.pdf}
      fileSize={100}
      {...props}
    />
  );

describe("UploadedFileViewer versions", () => {
  // Its version history uploads, deletes and puts back versions; the viewer
  // shows the one it is given.
  beforeEach(() => {
    mockVersions = [
      buildVersion({ id: 2, version_number: 2, is_current: true }),
      buildVersion({ id: 1, version_number: 1, is_current: false }),
    ];
  });

  it("shows the current version, with nothing to say about it", () => {
    renderViewer({ canEdit: true });
    expect(screen.queryByText(/viewing an older version/i)).not.toBeInTheDocument();
  });

  it("shows an older version it is given, says so, and downloads that one", async () => {
    const clicked: string[] = [];
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
      this: HTMLAnchorElement
    ) {
      clicked.push(this.getAttribute("href") ?? "");
    });
    renderViewer({ canEdit: true, versionId: 1 });

    expect(screen.getByText(/restore it from version history/i)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /download/i }));
    expect(clicked).toEqual(["/dl/5/v/1"]);
    click.mockRestore();
  });

  it("tells a reader only that the version is an older one", () => {
    renderViewer({ versionId: 1 });
    expect(screen.getByText("You're viewing an older version.")).toBeInTheDocument();
  });
});

describe("UploadedFileViewer media", () => {
  beforeEach(() => putThumbnail.mockClear());

  const playing = (
    contentType: string,
    name: string,
    props: Partial<Parameters<typeof UploadedFileViewer>[0]> = {}
  ) => {
    const fileType = contentType.startsWith("video/") ? FileType.mp4 : FileType.mp3;
    mockVersions = [
      buildVersion({
        id: 2,
        is_current: true,
        file_content_type: contentType,
        original_filename: name,
      }),
    ];
    return renderViewer({
      contentType,
      fileType,
      originalFilename: name,
      fileUrl: `/uploads/${name}`,
      ...props,
    });
  };

  it("plays a video in the browser's player", () => {
    const { container } = playing("video/mp4", "clip.mp4");
    const video = container.querySelector("video");
    expect(video).toHaveAttribute("src", "/dl/5/v/2?inline=1");
    expect(video).toHaveAttribute("controls");
  });

  it("plays a recording in the browser's player", () => {
    const { container } = playing("audio/mpeg", "take.mp3");
    expect(container.querySelector("audio")).toHaveAttribute("src", "/dl/5/v/2?inline=1");
    expect(screen.getByRole("heading", { name: "take.mp3" })).toBeInTheDocument();
  });

  it("gives a video without a thumbnail a frame of itself, for an editor", async () => {
    playing("video/mp4", "clip.mp4", { canEdit: true });

    await waitFor(() =>
      expect(putThumbnail).toHaveBeenCalledWith({ fileId: 5, versionId: 2, frame })
    );
  });

  it("stops drawing a frame when the viewer goes", () => {
    const { unmount } = playing("video/mp4", "clip.mp4", { canEdit: true });

    unmount();

    expect(frameSignals.at(-1)?.aborted).toBe(true);
  });

  it("names an older recording by its own name", async () => {
    mockVersions = [
      buildVersion({
        id: 2,
        version_number: 2,
        is_current: true,
        file_content_type: "audio/mpeg",
        original_filename: "take-2.mp3",
      }),
      buildVersion({ id: 1, file_content_type: "audio/mpeg", original_filename: "take-1.mp3" }),
    ];
    renderViewer({
      contentType: "audio/mpeg",
      fileType: FileType.mp3,
      originalFilename: "take-2.mp3",
      fileUrl: "/uploads/take-2.mp3",
      versionId: 1,
    });

    await waitFor(() =>
      expect(screen.getByRole("heading", { name: "take-1.mp3" })).toBeInTheDocument()
    );
  });

  it("leaves a video's thumbnail to an editor, and one it already has alone", async () => {
    playing("video/mp4", "clip.mp4", { canEdit: false });
    playing("video/mp4", "clip.mp4", {
      canEdit: true,
      thumbnailUrl: "/uploads/7/thumbnail-a.webp",
    });

    await new Promise((settle) => setTimeout(settle, 0));
    expect(putThumbnail).not.toHaveBeenCalled();
  });
});

describe("UploadedFileViewer cards", () => {
  it("offers a design file for download rather than drawing it as a picture", () => {
    mockVersions = [];
    const { container } = renderViewer({
      contentType: "image/vnd.adobe.photoshop",
      fileType: FileType.psd,
      originalFilename: "poster.psd",
      fileUrl: "/uploads/poster.psd",
    });

    expect(container.querySelector("img")).toBeNull();
    expect(screen.getByRole("heading", { name: "poster.psd" })).toBeInTheDocument();
    expect(screen.getByText("PSD")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /download/i }).length).toBeGreaterThan(0);
  });
});

describe("UploadedFileViewer convert to edit", () => {
  beforeEach(() => {
    mockVersions = [];
    mockPeople = [];
    convertMutate.mockReset();
  });

  const csv = {
    contentType: "text/csv",
    originalFilename: "budget.csv",
    fileType: FileType.csv,
    convertsTo: FileType.sheet,
  };

  it("converts a spreadsheet once the editor says so, after saying what comes over", async () => {
    renderViewer({ ...csv, canEdit: true });

    await userEvent.click(screen.getByRole("button", { name: "Edit" }));
    expect(await screen.findByText(/its rows and columns as one sheet/i)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Convert" }));

    expect(convertMutate).toHaveBeenCalledWith({ fileId: 5, people: {} });
    expect(screen.queryByText("Who wrote its comments?")).not.toBeInTheDocument();
  });

  it("asks who a document's comments are by, afresh each time, and sends who was suggested", async () => {
    mockPeople = [
      { handle: "Ann", comment_count: 2, suggested_user_id: 9 },
      { handle: "Bo", comment_count: 1, suggested_user_id: null },
    ];
    renderViewer({
      contentType: "application/octet-stream",
      originalFilename: "minutes.docx",
      fileType: FileType.docx,
      convertsTo: FileType.lexical,
      canEdit: true,
    });

    await userEvent.click(screen.getByRole("button", { name: "Edit" }));
    expect(await screen.findByText("Who wrote its comments?")).toBeInTheDocument();
    expect(screen.getByText("Bo")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("combobox", { name: "Who Ann is here" }));
    await userEvent.click(await screen.findByRole("option", { name: "Clear" }));
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await userEvent.click(screen.getByRole("button", { name: "Edit" }));
    await userEvent.click(screen.getByRole("button", { name: "Convert" }));

    expect(convertMutate).toHaveBeenCalledWith({ fileId: 5, people: { Ann: 9 } });
  });

  it("offers nothing to somebody who can only read the file", () => {
    renderViewer({ ...csv, canEdit: false });

    expect(screen.queryByRole("button", { name: "Edit" })).not.toBeInTheDocument();
  });
});

describe("UploadedFileViewer emails", () => {
  it("shows an email in a frame that may do nothing", () => {
    mockVersions = [
      buildVersion({
        id: 4,
        original_filename: "hello.eml",
        file_type: FileType.eml,
        is_current: true,
      }),
    ];
    renderViewer({ fileType: FileType.eml, originalFilename: "hello.eml" });
    expect(screen.getByRole("heading", { name: "Minutes" })).toBeInTheDocument();
    const frame = screen.getByTitle("hello.eml");
    expect(frame).toHaveAttribute("sandbox", "");
    expect(frame).toHaveAttribute("srcdoc", "<p>Hello</p>");
  });
});

describe("UploadedFileViewer print", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    printed.canPrint.mockReturnValue(true);
    printed.canPrintPages.mockReturnValue(true);
  });

  const showing = (fileType: FileType, contentType: string, name: string) => {
    mockVersions = [
      buildVersion({
        id: 2,
        is_current: true,
        file_type: fileType,
        file_content_type: contentType,
        original_filename: name,
      }),
    ];
    return renderViewer({ fileType, contentType, originalFilename: name });
  };
  const print = () => userEvent.click(screen.getByRole("button", { name: "Print" }));

  it("prints the version of a PDF it shows", async () => {
    mockVersions = [
      buildVersion({ id: 2, version_number: 2, is_current: true }),
      buildVersion({ id: 1, version_number: 1, original_filename: "old.pdf" }),
    ];
    renderViewer({ versionId: 1 });
    await print();
    expect(printed.printPdf).toHaveBeenCalledWith("/dl/5/v/1?inline=1", "old.pdf");
  });

  it("prints on Ctrl+P, and leaves the shortcut alone where it prints nothing", () => {
    const { unmount } = showing(FileType.pdf, "application/pdf", "old.pdf");
    // False once the page has taken the key from the browser.
    expect(fireEvent.keyDown(window, { key: "p", ctrlKey: true })).toBe(false);
    expect(printed.printPdf).toHaveBeenCalledTimes(1);
    unmount();

    showing(FileType.zip, "application/zip", "all.zip");
    expect(fireEvent.keyDown(window, { key: "p", ctrlKey: true })).toBe(true);
    expect(printed.printPdf).toHaveBeenCalledTimes(1);
  });

  it("prints a picture", async () => {
    showing(FileType.png, "image/png", "map.png");
    await print();
    expect(printed.printPicture).toHaveBeenCalledWith("/dl/5/v/2?inline=1", "map.png");
  });

  it("prints an email with who sent it", async () => {
    showing(FileType.eml, "message/rfc822", "minutes.eml");
    await print();
    expect(printed.printMessage).toHaveBeenCalledWith("<p>Hello</p>", "minutes.eml", {
      subject: "Minutes",
      facts: [["From", "ana@example.com"]],
    });
  });

  it("holds a web page to what its frame may load", async () => {
    const fetched = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(new Response("<img src='https://example.com/a.png'>"));
    showing(FileType.html, "text/html", "page.html");
    await print();
    await waitFor(() => expect(printed.printMessage).toHaveBeenCalled());
    const [html] = printed.printMessage.mock.calls[0] as unknown as [string];
    expect(html).toMatch(/^<!doctype html><meta http-equiv="Content-Security-Policy"/);
    expect(html).toContain("default-src 'none'");
    fetched.mockRestore();
  });

  it("says so when a file can't be read, and prints nothing", async () => {
    const logged = vi.spyOn(console, "error").mockImplementation(() => {});
    const fetched = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(new Response("no", { status: 404 }));
    showing(FileType.txt, "text/plain", "notes.txt");
    await print();
    await waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1));
    expect(printed.printText).not.toHaveBeenCalled();
    fetched.mockRestore();
    logged.mockRestore();
  });

  it("offers Print for a Markdown version only once that version is read", async () => {
    mockVersions = [2, 1].map((id) =>
      buildVersion({
        id,
        version_number: id,
        is_current: id === 2,
        file_type: FileType.md,
        file_content_type: "text/markdown",
        original_filename: "notes.md",
      })
    );
    const answers: Record<string, (response: Response) => void> = {};
    const fetched = vi.spyOn(globalThis, "fetch").mockImplementation(
      (url) =>
        new Promise((resolve) => {
          answers[String(url)] = resolve;
        })
    );
    const viewer = (versionId: number) => (
      <UploadedFileViewer
        fileId={5}
        communityId={7}
        initiativeId={3}
        fileUrl="/uploads/notes.md"
        contentType="text/markdown"
        originalFilename="notes.md"
        fileType={FileType.md}
        versionId={versionId}
      />
    );
    const button = () => screen.queryByRole("button", { name: "Print" });

    const { rerender } = renderWithProviders(viewer(2));
    expect(button()).not.toBeInTheDocument();
    rerender(viewer(1));
    // The version left behind answers last, and isn't taken for this one.
    answers["/dl/5/v/1?inline=1"](new Response("older words"));
    expect(await screen.findByText("older words")).toBeInTheDocument();
    answers["/dl/5/v/2?inline=1"](new Response("newer words"));
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(screen.getByText("older words")).toBeInTheDocument();
    expect(button()).toBeInTheDocument();

    // Going back shows nothing of the older one while it is read, nor an error's
    // body once that fails.
    rerender(viewer(2));
    expect(screen.queryByText("older words")).not.toBeInTheDocument();
    expect(button()).not.toBeInTheDocument();
    answers["/dl/5/v/2?inline=1"](new Response("not found", { status: 404 }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong");
    expect(screen.queryByText("not found")).not.toBeInTheDocument();
    expect(button()).not.toBeInTheDocument();
    fetched.mockRestore();
  });

  it("offers nothing for a file the page can't draw, or where nothing prints", () => {
    const { unmount } = showing(FileType.zip, "application/zip", "all.zip");
    expect(screen.queryByRole("button", { name: "Print" })).not.toBeInTheDocument();
    unmount();
    printed.canPrint.mockReturnValue(false);
    showing(FileType.pdf, "application/pdf", "doc.pdf");
    expect(screen.queryByRole("button", { name: "Print" })).not.toBeInTheDocument();
  });

  it.each([
    [FileType.pdf, "application/pdf", "doc.pdf", 1],
    [FileType.png, "image/png", "map.png", 1],
    [FileType.txt, "text/plain", "notes.txt", 0],
  ])("offers it in the phone apps for a PDF or a picture alone: %s", (type, mime, name, count) => {
    printed.canPrintPages.mockReturnValue(false);
    showing(type, mime, name);
    expect(screen.queryAllByRole("button", { name: "Print" })).toHaveLength(count);
  });
});
