/**
 * Printing a file on its own, without the app around it. Each printer builds
 * the pages in a hidden frame and opens the browser's print window on it.
 *
 * A PDF is drawn page by page as pictures, on paper its own size: the app's
 * content policy lets no frame show a `blob:` file, and a stored one is served
 * in a sandbox the browser's own PDF viewer won't open in. The desktop app
 * shows it in a window that can, and prints from there.
 *
 * The phone apps' web views have no print window: a PDF or a picture goes to
 * the phone's own.
 */

import { Capacitor } from "@capacitor/core";
import { Printer } from "@capgo/capacitor-printer";

import Desktop from "@/plugins/desktop";

const onPhone = () => ["android", "ios"].includes(Capacitor.getPlatform());

/** Whether a PDF or a picture prints here: not in a phone app from before the plug-in. */
export const canPrint = () => !onPhone() || Capacitor.isPluginAvailable("Printer");

/** Whether anything but a PDF or a picture prints here. */
export const canPrintPages = () => !onPhone();

/** Dots per inch a PDF's pages are drawn at, and the most pixels one holds:
 *  iOS draws nothing on a bigger canvas. */
const PDF_DPI = 200;
const CANVAS_AREA = 4096 * 4096;

/** Clears the last print away. The next print does it too, as not every
 *  browser says when its print window closes. */
let clearLast: (() => void) | null = null;

/** An empty page to print, in a hidden frame. `html` is a page that is not
 *  ours: it runs no scripts, and the frame is only as open as printing needs. */
const openFrame = async (title: string, html?: string) => {
  clearLast?.();
  const frame = document.createElement("iframe");
  frame.setAttribute("aria-hidden", "true");
  frame.tabIndex = -1;
  frame.style.cssText = "position:fixed;right:0;bottom:0;width:0;height:0;border:0";
  if (html !== undefined) frame.setAttribute("sandbox", "allow-same-origin allow-modals");
  frame.srcdoc = html ?? "<!doctype html><html><head></head><body></body></html>";
  const urls: string[] = [];
  const clear = () => {
    frame.remove();
    for (const url of urls) URL.revokeObjectURL(url);
    if (clearLast === clear) clearLast = null;
  };
  clearLast = clear;

  const loaded = new Promise((resolve) => {
    frame.addEventListener("load", resolve, { once: true });
  });
  document.body.append(frame);
  await loaded;
  const view = frame.contentWindow;
  const page = frame.contentDocument;
  if (!view || !page) {
    clear();
    throw new Error("The print frame did not open");
  }
  page.title = title;

  return {
    page,
    addStyle: (css: string) => {
      const style = page.createElement("style");
      style.textContent = css;
      page.head.append(style);
    },
    /** Lets the frame draw a file held in memory. */
    urlFor: (blob: Blob) => {
      const url = URL.createObjectURL(blob);
      urls.push(url);
      return url;
    },
    print: () => {
      view.addEventListener("afterprint", clear, { once: true });
      view.focus();
      view.print();
    },
    clear,
  };
};

type PrintFrame = Awaited<ReturnType<typeof openFrame>>;

/** Fills a frame and prints it, leaving nothing behind if that fails. */
const printFrame = async (
  title: string,
  fill: (frame: PrintFrame) => Promise<void> | void,
  html?: string
) => {
  const frame = await openFrame(title, html);
  try {
    await fill(frame);
    frame.print();
  } catch (error) {
    frame.clear();
    throw error;
  }
};

const readFile = async (source: string | Blob) => {
  if (typeof source !== "string") return source;
  const response = await fetch(source, { credentials: "include" });
  if (!response.ok) throw new Error(`Reading the file answered ${response.status}`);
  return response.blob();
};

/** Opens the phone's own print window on a file. */
const printOnPhone = async (file: Blob, mimeType: string, name: string) => {
  const url = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result as string);
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
  await Printer.printBase64({ data: url.slice(url.indexOf(",") + 1), mimeType, name });
};

/** A picture as a PNG: phones print fewer kinds than they show. */
const drawPng = async (picture: Blob) => {
  const url = URL.createObjectURL(picture);
  try {
    const img = new Image();
    img.src = url;
    await img.decode();
    // A drawing has no pixels of its own, so it is drawn as large as fits.
    const fits = Math.sqrt(CANVAS_AREA / (img.naturalWidth * img.naturalHeight));
    const scale = picture.type.startsWith("image/svg") ? fits : Math.min(1, fits);
    const canvas = document.createElement("canvas");
    canvas.width = Math.floor(img.naturalWidth * scale);
    canvas.height = Math.floor(img.naturalHeight * scale);
    canvas.getContext("2d")?.drawImage(img, 0, 0, canvas.width, canvas.height);
    const png = await new Promise<Blob | null>((resolve) => {
      canvas.toBlob(resolve);
    });
    if (!png) throw new Error("The picture did not draw");
    return png;
  } finally {
    URL.revokeObjectURL(url);
  }
};

/** A picture, whole on one page. */
export const printPicture = async (source: string | Blob, title: string) => {
  if (onPhone()) {
    await printOnPhone(await drawPng(await readFile(source)), "image/png", title);
    return;
  }
  await printFrame(title, async ({ page, addStyle, urlFor }) => {
    addStyle(
      "@page{margin:1cm}html,body{margin:0;height:100%}" +
        "img{display:block;margin:auto;max-width:100%;max-height:100%;object-fit:contain}"
    );
    const img = page.createElement("img");
    img.src = typeof source === "string" ? source : urlFor(source);
    page.body.append(img);
    await img.decode();
  });
};

/** Plain text, its lines kept and the long ones wrapped. */
export const printText = (text: string, title: string) =>
  printFrame(title, ({ page, addStyle }) => {
    addStyle(
      "@page{margin:1.5cm}body{margin:0}" +
        "pre{margin:0;font:10pt/1.4 monospace;white-space:pre-wrap;overflow-wrap:anywhere}"
    );
    const pre = page.createElement("pre");
    pre.textContent = text;
    page.body.append(pre);
  });

/** Part of the app's own page, as light mode draws it. */
export const printElement = (element: HTMLElement, title: string) =>
  printFrame(title, async ({ page, addStyle }) => {
    const sheets = [...document.querySelectorAll('link[rel="stylesheet"], style')].map((sheet) => {
      const copy = page.importNode(sheet, true);
      const ready =
        sheet instanceof HTMLLinkElement
          ? new Promise((resolve) => {
              copy.addEventListener("load", resolve, { once: true });
              copy.addEventListener("error", resolve, { once: true });
            })
          : null;
      page.head.append(copy);
      return ready;
    });
    // The app's page is as tall as the window and scrolls inside it.
    addStyle(
      "@page{margin:1.5cm}html,body{height:auto!important;min-height:0!important;" +
        "overflow:visible!important;background:none!important}"
    );
    const copy = page.importNode(element, true);
    const pictures = [...copy.querySelectorAll("img")];
    for (const img of pictures) img.loading = "eager";
    page.body.append(copy);
    // One that doesn't load prints as the page shows it: without it.
    await Promise.all([...sheets, ...pictures.map((img) => img.decode().catch(() => {}))]);
    await page.fonts?.ready;
  });

/** A page that is not ours, and what the app shows above it: an email's
 *  subject and who it is from. */
export const printMessage = (
  html: string,
  title: string,
  heading: { subject?: string | null; facts: [string, string][] } = { facts: [] }
) =>
  printFrame(
    title,
    async ({ page }) => {
      const pictures = [...page.images];
      if (heading.subject || heading.facts.length > 0) {
        // Out of reach of the page's own styles, which could otherwise hide or
        // redraw who it is from: a shadow root, in a box only we can style.
        const block = page.createElement("div");
        block.style.cssText =
          "all:initial!important;display:block!important;margin:0 0 12pt!important";
        const lines = page.createElement("div");
        lines.style.cssText =
          "font:10pt/1.5 sans-serif;color:#000;padding:0 0 8pt;" +
          "border-bottom:1px solid #999;overflow-wrap:anywhere";
        block.attachShadow({ mode: "open" }).append(lines);
        const addLine = (text: string, css = "") => {
          const line = page.createElement("div");
          line.style.cssText = css;
          line.textContent = text;
          lines.append(line);
        };
        if (heading.subject) addLine(heading.subject, "font-size:14pt;font-weight:bold");
        for (const [label, value] of heading.facts) addLine(`${label}: ${value}`);
        page.body.prepend(block);
      }
      await Promise.all(pictures.map((img) => img.decode().catch(() => {})));
    },
    html
  );

/** A PDF, from its address or held in memory. */
export const printPdf = async (source: string | Blob, title: string) => {
  if (Capacitor.getPlatform() === "electron") {
    await Desktop.previewPdf({ pdf: await (await readFile(source)).arrayBuffer(), title });
    return;
  }
  if (onPhone()) {
    await printOnPhone(await readFile(source), "application/pdf", title);
    return;
  }
  // pdf.js is heavy, and only a PDF needs it.
  const { pdfjs, PDF_OPTIONS } = await import("@/lib/pdfjs");
  const task = pdfjs.getDocument({
    ...PDF_OPTIONS,
    ...(typeof source === "string" ? { url: source } : { data: await source.arrayBuffer() }),
  });
  try {
    const pdf = await task.promise;
    await printFrame(title, async ({ page, addStyle, urlFor }) => {
      addStyle(
        "html,body{margin:0}div{overflow:hidden;break-inside:avoid}" +
          "div+div{break-before:page}img{display:block;width:100%;height:100%}"
      );
      // One kind of paper for each size of page in the file.
      const papers = new Map<string, string>();
      for (let number = 1; number <= pdf.numPages; number++) {
        const pdfPage = await pdf.getPage(number);
        const { width, height } = pdfPage.getViewport({ scale: 1 });
        const size = `${width.toFixed(2)}pt ${height.toFixed(2)}pt`;
        let paper = papers.get(size);
        if (!paper) {
          paper = `paper${papers.size + 1}`;
          papers.set(size, paper);
          addStyle(`@page ${paper}{size:${size};margin:0}.${paper}{page:${paper}}`);
        }

        const scale = Math.min(PDF_DPI / 72, Math.sqrt(CANVAS_AREA / (width * height)));
        const viewport = pdfPage.getViewport({ scale });
        const canvas = document.createElement("canvas");
        canvas.width = Math.floor(viewport.width);
        canvas.height = Math.floor(viewport.height);
        await pdfPage.render({ canvas, viewport, intent: "print" }).promise;
        const drawn = await new Promise<Blob | null>((resolve) => {
          canvas.toBlob(resolve);
        });
        // Gives the memory back now: a long file draws hundreds of these.
        canvas.width = 0;
        canvas.height = 0;
        pdfPage.cleanup();
        if (!drawn) throw new Error(`Page ${number} did not draw`);

        const sheet = page.createElement("div");
        sheet.className = paper;
        // A hair short of the paper, so rounding never spills onto another.
        sheet.style.width = `${width.toFixed(2)}pt`;
        sheet.style.height = `${(height - 0.5).toFixed(2)}pt`;
        const img = page.createElement("img");
        img.src = urlFor(drawn);
        sheet.append(img);
        page.body.append(sheet);
        await img.decode();
      }
    });
  } finally {
    void task.destroy();
  }
};
