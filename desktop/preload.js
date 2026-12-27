const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("MNEMOS_ELECTRON", true);
contextBridge.exposeInMainWorld("pywebview", {
  api: {
    set_hit_regions: (regions, dpr, width, height) =>
      ipcRenderer.invoke("mnemos:set-hit-regions", regions, dpr, width, height),
    set_widget_mode: (enabled) =>
      ipcRenderer.invoke("mnemos:set-widget-mode", Boolean(enabled)),
    refresh_transparency: () => ipcRenderer.invoke("mnemos:refresh-transparency"),
    on_drag: (callback) => {
      const listener = (_event, payload) => callback(payload);
      ipcRenderer.on("mnemos:drag", listener);
      return () => ipcRenderer.removeListener("mnemos:drag", listener);
    },
  },
});

window.addEventListener("DOMContentLoaded", () => {
  setTimeout(() => window.dispatchEvent(new Event("pywebviewready")), 0);
});