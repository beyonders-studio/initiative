/** Fetch the formula engine while the page is idle, so the browser holds it
 *  before a spreadsheet opens. The phone and desktop apps carry it, and a
 *  browser set to save data waits for a spreadsheet. */
export const preloadFormulaEngine = (): void => {
  const { connection } = navigator as Navigator & { connection?: { saveData?: boolean } };
  if (__IS_CAPACITOR__ || import.meta.env.DEV || connection?.saveData) return;
  const load = () => {
    // Read to its end, or the browser keeps nothing.
    fetch(__FORMULA_ENGINE_URL__, { priority: "low" })
      .then((response) => response.blob())
      .catch(() => undefined);
  };
  // Safari has no idle callback.
  if ("requestIdleCallback" in window) window.requestIdleCallback(load);
  else setTimeout(load, 5_000);
};
