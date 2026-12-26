"use strict";
// Loaded in <head>, before the page is drawn: the chosen theme never flashes the other one first.
// The page uses it through window.panelTheme (src/lib/theme.ts).
(() => {
  const KEY = "theme", system = matchMedia("(prefers-color-scheme: dark)"), listeners = new Set();
  let unsaved = null;   // private mode: the choice lives for this visit only
  const read = () => {
    try { const t = localStorage.getItem(KEY); return t === "light" || t === "dark" ? t : unsaved ?? "auto"; } catch { return unsaved ?? "auto"; }
  };
  const apply = () => {
    const t = read();
    document.documentElement.classList.toggle("dark", t === "dark" || (t === "auto" && system.matches));
    for (const f of listeners) f();
  };
  window.panelTheme = {
    get: read,
    set(t) {
      unsaved = null;
      try { if (t === "auto") localStorage.removeItem(KEY); else localStorage.setItem(KEY, t); } catch { unsaved = t; }
      apply();
    },
    subscribe(f) { listeners.add(f); return () => listeners.delete(f); },
  };
  apply();
  system.addEventListener("change", apply);
  window.addEventListener("storage", apply);   // the other open tabs follow
})();
