import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  $createNodeSelection,
  $createParagraphNode,
  $createTextNode,
  $getRoot,
  $isElementNode,
  $setSelection,
  configExtension,
  createEditor,
  defineExtension,
  type LexicalEditor,
  type SerializedEditorState,
} from "lexical";
import { HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { buildShareStanding } from "@/__tests__/factories";
import { communityHttp } from "@/__tests__/helpers/communityHttp";
import { server } from "@/__tests__/helpers/msw-server";
import { renderPage } from "@/__tests__/helpers/render";
import { Editor } from "@/ui/editor/editor";
import { ImagesExtension } from "@/ui/editor/extensions/images-extension";
import { $isImageNode, ImageNode } from "@/ui/editor/nodes/image-node";
import { NO_EDITS } from "@/ui/photo-editor";

const captionText = (text: string) => ({
  root: {
    type: "root",
    version: 1,
    direction: null,
    format: "",
    indent: 0,
    children: [
      {
        type: "paragraph",
        version: 1,
        direction: null,
        format: "",
        indent: 0,
        children: [
          { type: "text", version: 1, detail: 0, format: 0, mode: "normal", style: "", text },
        ],
      },
    ],
  },
});

const imageWithCaption = (text: string) => ({
  root: {
    type: "root",
    version: 1,
    direction: null,
    format: "",
    indent: 0,
    children: [
      {
        type: "paragraph",
        version: 1,
        direction: null,
        format: "",
        indent: 0,
        children: [
          {
            type: "image",
            version: 1,
            src: "/uploads/picture.png",
            altText: "a picture",
            width: 0,
            height: 0,
            maxWidth: 500,
            showCaption: true,
            caption: { editorState: captionText(text) },
          },
        ],
      },
    ],
  },
});

/** A paragraph per picture, named and sourced by `names`, in that order. */
const pictures = (...names: string[]) => ({
  root: {
    type: "root",
    version: 1,
    direction: null,
    format: "",
    indent: 0,
    children: names.map((name) => ({
      type: "paragraph",
      version: 1,
      direction: null,
      format: "",
      indent: 0,
      children: [
        {
          type: "image",
          version: 1,
          src: `/uploads/${name}.png`,
          altText: name,
          width: 0,
          height: 0,
          maxWidth: 500,
          showCaption: false,
          caption: { editorState: captionText("") },
        },
      ],
    })),
  },
});

type Editable = HTMLElement & { __lexicalEditor: LexicalEditor };

/** The first paragraph's picture in `state`, as it was saved. */
const imageIn = (state: SerializedEditorState | undefined) => {
  const paragraph = state?.root.children[0] as { children: Record<string, unknown>[] } | undefined;
  return paragraph?.children[0] ?? {};
};

const editorsIn = async (container: HTMLElement) =>
  waitFor(() => {
    const document = container.querySelector<Editable>('[data-lexical-editor="true"]');
    const caption = container.querySelector<Editable>(".ImageNode__contentEditable");
    expect(document).not.toBeNull();
    expect(caption).not.toBeNull();
    return { document: document as Editable, caption: caption as Editable };
  });

const captionOf = (state: SerializedEditorState | undefined): string => {
  const paragraph = state?.root.children[0] as { children: { caption?: unknown }[] } | undefined;
  return JSON.stringify(paragraph?.children[0]?.caption ?? null);
};

describe("a picture's format", () => {
  it("is written back as it was read, with its alt text and its file", () => {
    const formatted = pictures("picture");
    const picture = formatted.root.children[0].children[0];
    Object.assign(picture, {
      altText: "A red barn",
      fileId: 7,
      $: {
        outline: "#ff0000",
        dash: "dot",
        fillOpacity: 0.5,
        rotation: 90,
        flipHorizontal: true,
        shadow: true,
        wrap: { mode: "right" },
      },
    });
    const editor = createEditor({ nodes: [ImageNode] });
    editor.setEditorState(editor.parseEditorState(JSON.stringify(formatted)));

    const saved = editor.getEditorState().toJSON().root.children[0] as unknown as {
      children: object[];
    };
    expect(saved.children[0]).toEqual(picture);
  });
});

describe("an image caption", () => {
  beforeEach(() => {
    // The image component waits for its picture to load, which a test page's
    // never does.
    vi.stubGlobal(
      "Image",
      class {
        onload: (() => void) | null = null;
        set src(_value: string) {
          queueMicrotask(() => this.onload?.());
        }
      }
    );
  });

  it("is saved with the document when it is edited", async () => {
    const saved: SerializedEditorState[] = [];
    const { container } = renderPage(() => (
      <Editor
        editorSerializedState={imageWithCaption("Before") as unknown as SerializedEditorState}
        onSerializedChange={(state) => saved.push(state)}
      />
    ));

    const { caption } = await editorsIn(container);
    caption.__lexicalEditor.update(() => {
      $getRoot()
        .clear()
        .append($createParagraphNode().append($createTextNode("After")));
    });

    await waitFor(() => expect(captionOf(saved.at(-1))).toContain("After"));
  });

  it("is written only while editing, as a shape's words are", async () => {
    // A suggestion carries the document's own words, not a caption's.
    const user = userEvent.setup();
    const state = imageWithCaption("Before");
    state.root.children[0].children.push({
      type: "shape",
      version: 1,
      shape: "rect",
      width: 96,
      height: 96,
      fill: "red",
      textBody: { editorState: captionText("In a shape") },
    } as unknown as (typeof state.root.children)[0]["children"][0]);
    const { container } = renderPage(() => (
      <Editor
        editorSerializedState={state as unknown as SerializedEditorState}
        suggestions={{ by: 1, canSuggest: true, mode: "suggesting", onModeChange: vi.fn() }}
      />
    ));
    const { document, caption } = await editorsIn(container);
    const words = () => container.querySelector('[aria-label="Shape text"]');

    await waitFor(() => {
      expect(caption).toHaveAttribute("contenteditable", "false");
      expect(words()).toHaveAttribute("contenteditable", "false");
    });
    expect(document).toHaveAttribute("contenteditable", "true");

    await user.click(screen.getByRole("button", { name: "Mode: Suggesting" }));
    await user.click(await screen.findByRole("menuitemradio", { name: /^Editing/ }));

    await waitFor(() => {
      expect(caption).toHaveAttribute("contenteditable", "true");
      expect(words()).toHaveAttribute("contenteditable", "true");
    });
  });

  it("shows a caption written elsewhere, as collaboration delivers it", async () => {
    const { container } = renderPage(() => (
      <Editor
        editorSerializedState={imageWithCaption("Before") as unknown as SerializedEditorState}
      />
    ));
    const { document, caption } = await editorsIn(container);

    // What a collaborator's edit does here: the image node's caption changes.
    document.__lexicalEditor.update(() => {
      const paragraph = $getRoot().getFirstChildOrThrow();
      const image = $isElementNode(paragraph) ? paragraph.getFirstChild() : null;
      if ($isImageNode(image)) {
        image.setCaptionState(JSON.stringify(captionText("From elsewhere")));
      }
    });

    await waitFor(() => expect(caption).toHaveTextContent("From elsewhere"));
  });

  it("is no error when it was never written, on a page being read", async () => {
    // How an image is saved before anybody captions it: a root with nothing in
    // it, which Lexical refuses as an editor state.
    const state = imageWithCaption("unused");
    const image = (state.root.children[0] as { children: Record<string, unknown>[] }).children[0];
    image.showCaption = false;
    image.caption = {
      editorState: {
        root: { type: "root", format: "", indent: 0, version: 1, children: [], direction: null },
      },
    };
    const { container } = renderPage(() => (
      <Editor
        readOnly
        showToolbar={false}
        editorSerializedState={state as unknown as SerializedEditorState}
      />
    ));

    await waitFor(() => expect(container.querySelector('img[alt="a picture"]')).not.toBeNull());
    expect(container).not.toHaveTextContent("An error was thrown");
  });
});

describe("an image", () => {
  beforeEach(() => {
    vi.stubGlobal(
      "Image",
      class {
        onload: (() => void) | null = null;
        set src(_value: string) {
          queueMicrotask(() => this.onload?.());
        }
      }
    );
  });

  it("from a file the reader knows is there and cannot open offers to ask for it", async () => {
    vi.stubGlobal(
      "Image",
      class {
        onerror: (() => void) | null = null;
        set src(_value: string) {
          queueMicrotask(() => this.onerror?.());
        }
      }
    );
    server.use(
      communityHttp.get("/share-requests/standing", ({ request }) =>
        new URL(request.url).searchParams.get("entity_id") === "5"
          ? HttpResponse.json(buildShareStanding({ resource_id: 5 }))
          : HttpResponse.json({ code: "SHARE_REQUEST_NOT_FOUND" }, { status: 404 })
      )
    );
    const state = pictures("known", "unknown", "pasted");
    Object.assign(state.root.children[0].children[0], { fileId: 5 });
    Object.assign(state.root.children[1].children[0], { fileId: 6 });
    renderPage(() => (
      <Editor
        readOnly
        showToolbar={false}
        editorSerializedState={state as unknown as SerializedEditorState}
      />
    ));

    for (const name of ["known", "unknown", "pasted"]) {
      fireEvent.error(await screen.findByAltText(name));
    }

    expect(await screen.findByText("You can't see this")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Request access" })).toHaveLength(1);
    // A file the reader may not know of, and a picture from no file, are
    // only gone.
    expect(screen.getAllByAltText("Broken")).toHaveLength(2);
  });

  it("opens full size from a page being read", async () => {
    renderPage(() => (
      <Editor
        readOnly
        showToolbar={false}
        editorSerializedState={imageWithCaption("x") as unknown as SerializedEditorState}
      />
    ));

    fireEvent.click(await screen.findByRole("button", { name: /a picture/ }));

    const dialog = await screen.findByRole("dialog");
    expect(dialog.querySelector('img[src="/uploads/picture.png"]')).not.toBeNull();
  });

  it("opens full size from a double click while the page is written", async () => {
    const { container } = renderPage(() => (
      <Editor
        showToolbar={false}
        editorSerializedState={imageWithCaption("x") as unknown as SerializedEditorState}
      />
    ));

    // A click selects it to resize, so it is no button of its own.
    const picture = await waitFor(() => {
      const image = container.querySelector<HTMLImageElement>('img[alt="a picture"]');
      expect(image).not.toBeNull();
      return image as HTMLImageElement;
    });
    expect(screen.queryByRole("button", { name: /a picture/ })).toBeNull();

    fireEvent.doubleClick(picture);

    const dialog = await screen.findByRole("dialog");
    expect(dialog.querySelector('img[src="/uploads/picture.png"]')).not.toBeNull();
  });

  it("offers full size once it is selected while the page is written", async () => {
    // Uncaptioned: a caption takes the focus as it mounts, which takes the
    // selection back from a picture selected before it has.
    const { container } = renderPage(() => (
      <Editor
        showToolbar={false}
        editorSerializedState={pictures("picture") as unknown as SerializedEditorState}
      />
    ));
    const document = await waitFor(() => {
      const editable = container.querySelector<Editable>('[data-lexical-editor="true"]');
      expect(container.querySelector('img[alt="picture"]')).not.toBeNull();
      return editable as Editable;
    });

    document.__lexicalEditor.update(() => {
      const paragraph = $getRoot().getFirstChildOrThrow();
      const image = $isElementNode(paragraph) ? paragraph.getFirstChild() : null;
      const selection = $createNodeSelection();
      if (image) selection.add(image.getKey());
      $setSelection(selection);
    });

    fireEvent.click(await screen.findByRole("button", { name: /picture/ }));

    const dialog = await screen.findByRole("dialog");
    expect(dialog.querySelector('img[src="/uploads/picture.png"]')).not.toBeNull();
  });

  it("is edited without Turn or Flip, which it does on the page", async () => {
    // The picture's bytes never arrive, which leaves the editor's settings.
    vi.stubGlobal("fetch", () => new Promise(() => {}));
    const { container } = renderPage(() => (
      <Editor
        showToolbar={false}
        editorSerializedState={pictures("picture") as unknown as SerializedEditorState}
        extension={defineExtension({
          name: "@test/upload",
          dependencies: [configExtension(ImagesExtension, { useUpload: () => vi.fn() })],
        })}
      />
    ));
    const document = await waitFor(() => {
      expect(container.querySelector('img[alt="picture"]')).not.toBeNull();
      return container.querySelector<Editable>('[data-lexical-editor="true"]') as Editable;
    });
    document.__lexicalEditor.update(() => {
      const selection = $createNodeSelection();
      selection.add($getRoot().getFirstDescendant()?.getKey() ?? "");
      $setSelection(selection);
    });

    fireEvent.click(await screen.findByRole("button", { name: "Edit picture" }));

    expect(await screen.findByText("Straighten")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Turn|Flip/ })).toBeNull();
  });

  it("is saved with the picture it was edited from, until that is let go", async () => {
    const saved: SerializedEditorState[] = [];
    const turned = { ...NO_EDITS, turns: 1 };
    const { container } = renderPage(() => (
      <Editor
        showToolbar={false}
        editorSerializedState={pictures("picture") as unknown as SerializedEditorState}
        onSerializedChange={(state) => saved.push(state)}
      />
    ));
    const document = await waitFor(() => {
      expect(container.querySelector('img[alt="picture"]')).not.toBeNull();
      return container.querySelector<Editable>('[data-lexical-editor="true"]') as Editable;
    });
    const edit = (src: string, original: string) =>
      document.__lexicalEditor.update(() => {
        const paragraph = $getRoot().getFirstChildOrThrow();
        const image = $isElementNode(paragraph) ? paragraph.getFirstChild() : null;
        if ($isImageNode(image)) image.setPicture(src, original, turned);
      });
    const savedImage = () => imageIn(saved.at(-1));

    edit("/uploads/edited.png", "/uploads/picture.png");
    await waitFor(() => expect(savedImage().src).toBe("/uploads/edited.png"));
    expect(savedImage()).toMatchObject({ original: "/uploads/picture.png", edits: turned });

    edit("/uploads/kept-alone.png", "");
    await waitFor(() => expect(savedImage().src).toBe("/uploads/kept-alone.png"));
    expect(savedImage()).not.toHaveProperty("original");
    expect(savedImage()).not.toHaveProperty("edits");
  });

  it("keeps its proportions until it is unlocked, then is sized a side at a time", async () => {
    const user = userEvent.setup();
    const saved: SerializedEditorState[] = [];
    const state = pictures("picture");
    Object.assign(state.root.children[0].children[0], { width: 200, height: 100 });
    const { container } = renderPage(() => (
      <Editor
        showToolbar={false}
        editorSerializedState={state as unknown as SerializedEditorState}
        onSerializedChange={(next) => saved.push(next)}
      />
    ));
    const picture = await waitFor(() => {
      const image = container.querySelector<HTMLImageElement>('img[alt="picture"]');
      expect(image).not.toBeNull();
      return image as HTMLImageElement;
    });
    // Cropped 4:1 since it was sized 2:1.
    Object.defineProperties(picture, {
      naturalWidth: { value: 400 },
      naturalHeight: { value: 100 },
    });
    const document = container.querySelector<Editable>('[data-lexical-editor="true"]') as Editable;
    document.__lexicalEditor.update(() => {
      const selection = $createNodeSelection();
      selection.add($getRoot().getFirstDescendant()?.getKey() ?? "");
      $setSelection(selection);
    });
    const savedImage = () => imageIn(saved.at(-1));

    await user.click(await screen.findByRole("button", { name: "Format" }));
    const lock = await screen.findByRole("button", { name: "Lock aspect ratio" });
    expect(lock).toHaveAttribute("aria-pressed", "true");
    expect(picture.style.height).toBe("auto");
    // Unlocked, it keeps the size it shows; then its width changes alone.
    await user.click(lock);
    await waitFor(() => expect(lock).toHaveAttribute("aria-pressed", "false"));
    const width = screen.getByRole("spinbutton", { name: "Width" });
    await user.clear(width);
    await user.type(width, "300{Enter}");

    await waitFor(() =>
      expect(savedImage()).toMatchObject({ width: 300, height: 50, $: { lockAspect: false } })
    );
    expect(picture.style.height).toBe("50px");
  });

  it("keeps its width through an edit that changes its proportions, its height theirs", async () => {
    // A 4:1 crop of a square picture, stretched to 200 by 40; the photo
    // editor reads the square one's bytes.
    vi.stubGlobal(
      "Image",
      class {
        onload: (() => void) | null = null;
        naturalWidth = 100;
        naturalHeight = 100;
        set src(_value: string) {
          queueMicrotask(() => this.onload?.());
        }
        decode = () => Promise.resolve();
      }
    );
    vi.stubGlobal("fetch", async () => new Response(new Blob(["png"], { type: "image/png" })));
    const user = userEvent.setup();
    const saved: SerializedEditorState[] = [];
    const state = pictures("picture");
    Object.assign(state.root.children[0].children[0], {
      src: "/uploads/cropped.png",
      original: "/uploads/picture.png",
      edits: { ...NO_EDITS, crop: { x: 0, y: 0, w: 1, h: 0.25 } },
      width: 200,
      height: 40,
      $: { lockAspect: false },
    });
    const { container } = renderPage(() => (
      <Editor
        showToolbar={false}
        editorSerializedState={state as unknown as SerializedEditorState}
        onSerializedChange={(next) => saved.push(next)}
        extension={defineExtension({
          name: "@test/upload",
          dependencies: [configExtension(ImagesExtension, { useUpload: () => vi.fn() })],
        })}
      />
    ));
    const document = await waitFor(() => {
      expect(container.querySelector('img[alt="picture"]')).not.toBeNull();
      return container.querySelector<Editable>('[data-lexical-editor="true"]') as Editable;
    });
    document.__lexicalEditor.update(() => {
      const selection = $createNodeSelection();
      selection.add($getRoot().getFirstDescendant()?.getKey() ?? "");
      $setSelection(selection);
    });

    // Back to the whole square picture.
    await user.click(await screen.findByRole("button", { name: "Edit picture" }));
    await user.click(await screen.findByRole("button", { name: "Reset" }));
    const save = screen.getByRole("button", { name: "Save" });
    await waitFor(() => expect(save).toBeEnabled());
    await user.click(save);

    await waitFor(() =>
      expect(imageIn(saved.at(-1))).toMatchObject({
        src: "/uploads/picture.png",
        width: 200,
        height: 200,
      })
    );
  });

  it("pages through the document's pictures in the order they are read", async () => {
    const { container } = renderPage(() => (
      <Editor
        readOnly
        showToolbar={false}
        editorSerializedState={
          pictures("first", "second", "third") as unknown as SerializedEditorState
        }
      />
    ));
    const shown = () => within(screen.getByRole("dialog")).getByRole("img").getAttribute("alt");

    fireEvent.click(await screen.findByRole("button", { name: /second/ }));
    await screen.findByRole("dialog");
    expect(shown()).toBe("second");

    fireEvent.keyDown(window, { key: "ArrowRight" });
    await waitFor(() => expect(shown()).toBe("third"));
    fireEvent.keyDown(window, { key: "ArrowLeft" });
    fireEvent.keyDown(window, { key: "ArrowLeft" });
    await waitFor(() => expect(shown()).toBe("first"));

    // A picture taken out of the document is taken out of the pages too.
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    const document = container.querySelector<Editable>('[data-lexical-editor="true"]') as Editable;
    document.__lexicalEditor.update(() => {
      $getRoot().getChildAtIndex(1)?.remove();
    });
    await waitFor(() => expect(screen.queryByRole("button", { name: /second/ })).toBeNull());

    fireEvent.click(screen.getByRole("button", { name: /third/ }));
    await screen.findByRole("dialog");
    expect(shown()).toBe("third");
    fireEvent.keyDown(window, { key: "ArrowLeft" });
    await waitFor(() => expect(shown()).toBe("first"));
  });
});
