const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("hudChrome", {
  switchTab: (tab) => ipcRenderer.send("hud:switch-tab", tab),
  reload: () => ipcRenderer.send("hud:reload"),
  goBack: () => ipcRenderer.send("hud:back"),
  openTrade: (game) => ipcRenderer.send("hud:open-trade", game),
  toggleModular: () => ipcRenderer.send("overlay:mode", "modular"),
  popChat: () => ipcRenderer.send("hud:pop-chat"),
  launchPoB: () => ipcRenderer.send("hud:launch-pob"),
  togglePin: () => ipcRenderer.send("hud:toggle-pin"),
  toggleCollapse: () => ipcRenderer.send("hud:toggle-collapse"),
  hide: () => ipcRenderer.send("hud:hide"),
  quit: () => ipcRenderer.send("hud:quit"),
  onState: (cb) => ipcRenderer.on("hud:state", (_ev, data) => cb(data)),
});
