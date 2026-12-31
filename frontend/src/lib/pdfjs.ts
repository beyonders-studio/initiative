import { pdfjs } from "react-pdf";

// Self-host the PDF.js worker as a same-origin app asset rather than loading it
// from a CDN. A cross-origin worker URL forces pdf.js to import() it from inside a
// blob worker, which the app's `script-src 'self'` CSP (pentest MED-001) blocks;
// bundling it keeps the worker same-origin (no CSP relaxation), guarantees the
// version matches pdfjs-dist, and works offline in the native app. Both URLs are
// built by the pdfjs plugin in vite.config.ts.
pdfjs.GlobalWorkerOptions.workerSrc = __PDFJS_WORKER_URL__;

// pdf.js decodes JBIG2, CCITT fax and JPEG 2000 images in WebAssembly, and only
// looks for those modules if it is told where they live. Scanned and faxed PDFs
// are where they turn up. Defined once at module scope: react-pdf reloads the
// file whenever this object's identity changes.
export const PDF_OPTIONS = { wasmUrl: __PDFJS_WASM_URL__ };

export { pdfjs };
