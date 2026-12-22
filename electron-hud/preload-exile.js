const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("exileHUD", {
  setOpacity: (val) => ipcRenderer.send("hud:set-opacity", val),
});
