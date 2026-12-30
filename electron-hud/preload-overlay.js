const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("exileOverlay", {
  setClickThrough: (ignore) => ipcRenderer.send("overlay:set-clickthrough", Boolean(ignore)),
  switchToClassic: () => ipcRenderer.send("overlay:mode", "classic"),
  openTrade: (game) => ipcRenderer.send("hud:open-trade", game || "poe1"),
  launchPoB: () => ipcRenderer.send("hud:launch-pob"),
  triggerPriceCheck: () => ipcRenderer.send("overlay:pricecheck"),
  onToggleEditMode: (cb) => ipcRenderer.on("overlay:toggle-edit-mode", () => cb()),
});
