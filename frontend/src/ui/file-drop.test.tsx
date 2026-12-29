/**
 * The one place a file dropped from the desktop is taken.
 *
 * A drop skips the file picker, and with it the picker's `accept` filter, so
 * what is worth asserting is that the check the picker would have made is
 * still made — and that a drag which began on the page is not mistaken for
 * files arriving.
 */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { setHost } from "@/ui/host";

import { FileDropArea } from "./file-drop";

const toastError = vi.fn();

const pdf = () => new File(["%PDF"], "brief.pdf", { type: "application/pdf" });
const binary = () => new File(["MZ"], "setup.exe", { type: "application/octet-stream" });

const drag = (files: File[]) => ({ dataTransfer: { types: ["Files"], files } });

/** A folder as a browser hands it to a drop: its entries a batch at a time. */
const folderEntry = (name: string, batches: FileSystemEntry[][]) =>
  ({
    name,
    isFile: false,
    isDirectory: true,
    createReader: () => {
      const left = [...batches];
      return {
        readEntries: (take: (batch: FileSystemEntry[]) => void) => take(left.shift() ?? []),
      };
    },
  }) as unknown as FileSystemEntry;

const fileEntry = (file: File) =>
  ({
    name: file.name,
    isFile: true,
    isDirectory: false,
    file: (take: (file: File) => void) => take(file),
  }) as unknown as FileSystemEntry;

const mount = () => {
  const onFile = vi.fn();
  render(<FileDropArea accept=".pdf,.png" onFile={onFile} prompt="Drop a file here, or" />);
  const area = screen.getByText("Drop a file here, or").parentElement as HTMLElement;
  return { onFile, area };
};

beforeEach(() => {
  setHost({ toast: { success: vi.fn(), error: toastError } });
  toastError.mockReset();
});

describe("FileDropArea", () => {
  it("takes a file dropped on it", () => {
    const { onFile, area } = mount();

    fireEvent.dragEnter(area, drag([]));
    expect(screen.getByText("Drop it here")).toBeInTheDocument();
    fireEvent.drop(area, drag([pdf()]));

    expect(onFile).toHaveBeenCalledWith(expect.objectContaining({ name: "brief.pdf" }));
    expect(screen.getByText("Drop a file here, or")).toBeInTheDocument();
  });

  it("knows an extension with two dots", () => {
    const onFile = vi.fn();
    render(<FileDropArea accept=".tar.gz,.tgz" onFile={onFile} prompt="Drop a bundle here" />);
    const area = screen.getByText("Drop a bundle here").parentElement as HTMLElement;

    fireEvent.drop(area, drag([new File(["x"], "registry.tar.gz")]));

    expect(onFile).toHaveBeenCalledWith(expect.objectContaining({ name: "registry.tar.gz" }));
  });

  it("knows a file by its type as the picker does", () => {
    const onFile = vi.fn();
    render(
      <FileDropArea accept=".tar,application/gzip" onFile={onFile} prompt="Drop a bundle here" />
    );
    const area = screen.getByText("Drop a bundle here").parentElement as HTMLElement;

    fireEvent.drop(area, drag([new File(["x"], "registry.gz", { type: "application/gzip" })]));

    expect(onFile).toHaveBeenCalledWith(expect.objectContaining({ name: "registry.gz" }));
  });

  it("says so when nothing dropped is a kind it takes", () => {
    const { onFile, area } = mount();

    fireEvent.drop(area, drag([binary()]));

    expect(onFile).not.toHaveBeenCalled();
    expect(toastError).toHaveBeenCalledWith("That kind of file can't be uploaded here.");
  });

  it("ignores a drag that started on the page", () => {
    const { onFile, area } = mount();

    fireEvent.dragStart(area);
    fireEvent.dragEnter(area, drag([]));
    expect(screen.queryByText("Drop it here")).not.toBeInTheDocument();
    fireEvent.drop(area, drag([pdf()]));

    expect(onFile).not.toHaveBeenCalled();
  });

  it("takes a dropped folder as the files in it, each with the folders it was in", async () => {
    const onFiles = vi.fn();
    render(<FileDropArea onFile={vi.fn()} onFiles={onFiles} prompt="Drop files here" />);
    const area = screen.getByText("Drop files here").parentElement as HTMLElement;
    const photo = new File(["a"], "beach.jpg");
    const later = new File(["b"], "dinner.jpg");
    const loose = pdf();
    const trip = folderEntry("Trip", [
      [
        fileEntry(photo),
        folderEntry("Day 1", [[fileEntry(later), fileEntry(new File([""], ".DS_Store"))]]),
      ],
      [fileEntry(new File([""], "Thumbs.db"))],
    ]);

    fireEvent.drop(area, {
      dataTransfer: {
        types: ["Files"],
        files: [loose],
        items: [trip, fileEntry(loose)].map((entry) => ({
          kind: "file",
          webkitGetAsEntry: () => entry,
        })),
      },
    });

    await waitFor(() => expect(onFiles).toHaveBeenCalled());
    expect(onFiles.mock.calls[0][0]).toEqual([
      { file: photo, folders: ["Trip"] },
      { file: later, folders: ["Trip", "Day 1"] },
      { file: loose, folders: [] },
    ]);
  });
});
