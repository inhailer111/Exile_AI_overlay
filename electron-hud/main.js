"use strict";

const {
  app,
  BrowserWindow,
  WebContentsView,
  ipcMain,
  globalShortcut,
  screen,
  shell,
} = require("electron");
const fs = require("fs");
const http = require("http");
const path = require("path");
const { spawn } = require("child_process");

const ROOT_DIR = path.resolve(__dirname, "..");
const DATA_DIR = path.join(ROOT_DIR, "data");
const PID_FILE = path.join(DATA_DIR, "overlay.pid");
const PROFILE_DIR = path.join(DATA_DIR, "electron-profile");
const BASE_URL = (process.env.EXILE_AI_URL || "http://127.0.0.1:8765").replace(/\/+$/, "");

const CHROME_HEIGHT = 64;
const COLLAPSED_HEIGHT = 34;

fs.mkdirSync(PROFILE_DIR, { recursive: true });
app.setPath("userData", PROFILE_DIR);

// Tuned for low-power Intel iGPU (HD 5500) + 2-core CPU alongside GeForce Now video decode:
// avoid heavy GPU rasterization flags and cap background renderer work.
app.commandLine.appendSwitch("disable-renderer-backgrounding", "false");
app.commandLine.appendSwitch("js-flags", "--max-old-space-size=512");

// Ensure single instance: launching again simply reveals the existing HUD
const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
  process.exit(0);
}

let mainWin = null;
let overlayWin = null;
let overlayMode = "modular"; // "modular" (WoW-style click-through HUD) | "classic"
let views = {};
let activeTab = "exile";
let tradeLoaded = false;
let pinned = true;
let collapsed = false;
let expandedBounds = { width: 580, height: 800 };
let lastToggleMs = 0;

function writePid() {
  try {
    fs.mkdirSync(DATA_DIR, { recursive: true });
    fs.writeFileSync(PID_FILE, String(process.pid), "utf8");
  } catch (_) {}
}

function removePid() {
  try {
    if (fs.existsSync(PID_FILE) && fs.readFileSync(PID_FILE, "utf8").trim() === String(process.pid)) {
      fs.unlinkSync(PID_FILE);
    }
  } catch (_) {}
}

function sendChromeState() {
  if (!mainWin || mainWin.isDestroyed()) return;
  mainWin.webContents.send("hud:state", { activeTab, pinned, collapsed });
}

function layoutViews() {
  if (!mainWin || mainWin.isDestroyed()) return;
  const [w, h] = mainWin.getContentSize();
  const topOffset = collapsed ? h : CHROME_HEIGHT;
  const viewH = Math.max(0, h - topOffset);

  for (const [key, view] of Object.entries(views)) {
    const visible = !collapsed && key === activeTab;
    view.setVisible(visible);
    if (visible) {
      view.setBounds({ x: 1, y: topOffset, width: Math.max(100, w - 2), height: viewH });
    }
  }
}

function attachCrashRecovery(view, tabName, fallbackUrl) {
  view.webContents.on("render-process-gone", (_ev, details) => {
    console.error(`[ExileHUD] ${tabName} renderer crashed (${details.reason}); auto-reloading...`);
    setTimeout(() => {
      if (view && !view.webContents.isDestroyed()) {
        const cur = view.webContents.getURL() || fallbackUrl;
        view.webContents.loadURL(cur).catch(() => {});
      }
    }, 600);
  });
}

function routeExternalUrl(url) {
  if (!url) return;
  if (url.includes("pathofexile.com/trade")) {
    openTradeUrl(url);
  } else if (url.startsWith("http://") || url.startsWith("https://")) {
    shell.openExternal(url).catch(() => {});
  }
}

function switchTab(tab) {
  if (!views[tab]) return;
  activeTab = tab;
  if (tab === "trade" && !tradeLoaded) {
    tradeLoaded = true;
    views.trade.webContents.loadURL("https://www.pathofexile.com/trade").catch(() => {});
  }
  if (collapsed) {
    toggleCollapse();
  }
  layoutViews();
  sendChromeState();
}

function openTradeUrl(url) {
  tradeLoaded = true;
  views.trade.webContents.loadURL(url).catch(() => {});
  switchTab("trade");
}

function popAntigravityChat() {
  const script = path.join(ROOT_DIR, "scripts", "toggle-antigravity-popup.sh");
  if (fs.existsSync(script)) {
    const child = spawn("bash", [script], { detached: true, stdio: "ignore" });
    child.unref();
  }
}

function launchLocalPoB() {
  const script = path.join(ROOT_DIR, "scripts", "toggle-pob-redux.sh");
  if (fs.existsSync(script)) {
    const child = spawn("bash", [script], { detached: true, stdio: "ignore" });
    child.unref();
  }
}

function triggerTooltipCapture() {
  const script = path.join(ROOT_DIR, "scripts", "capture-tooltip.sh");
  if (fs.existsSync(script)) {
    const child = spawn("bash", [script], { detached: true, stdio: "ignore" });
    child.unref();
  }
}

function togglePin() {
  if (!mainWin || mainWin.isDestroyed()) return;
  pinned = !pinned;
  mainWin.setAlwaysOnTop(pinned, "floating");
  sendChromeState();
}

function toggleCollapse() {
  if (!mainWin || mainWin.isDestroyed()) return;
  const b = mainWin.getBounds();
  if (!collapsed) {
    expandedBounds = { width: b.width, height: b.height };
    collapsed = true;
    mainWin.setMinimumSize(280, COLLAPSED_HEIGHT);
    mainWin.setBounds({ x: b.x, y: b.y, width: Math.min(b.width, 320), height: COLLAPSED_HEIGHT });
  } else {
    collapsed = false;
    mainWin.setMinimumSize(360, 420);
    mainWin.setBounds({ x: b.x, y: b.y, width: expandedBounds.width, height: expandedBounds.height });
  }
  layoutViews();
  sendChromeState();
}

function forceShow() {
  if (overlayMode === "modular") {
    const ov = createOverlayWindow();
    if (ov && !ov.isDestroyed()) {
      ov.showInactive();
      ov.setAlwaysOnTop(true, "screen-saver");
    }
    return;
  }
  if (!mainWin || mainWin.isDestroyed()) return;
  if (mainWin.isMinimized()) mainWin.restore();
  mainWin.show();
  mainWin.setAlwaysOnTop(pinned, "floating");
  mainWin.focus();
  layoutViews();
}

function toggleVisibility() {
  const now = Date.now();
  if (now - lastToggleMs < 220) return;
  lastToggleMs = now;
  if (overlayMode === "modular") {
    const ov = createOverlayWindow();
    if (!ov || ov.isDestroyed()) return;
    if (ov.isVisible()) {
      ov.hide();
    } else {
      ov.showInactive();
      ov.setAlwaysOnTop(true, "screen-saver");
    }
    return;
  }
  if (!mainWin || mainWin.isDestroyed()) return;
  if (mainWin.isVisible() && mainWin.isFocused()) {
    mainWin.hide();
  } else {
    forceShow();
  }
}

function postHudResult(reqId, payload) {
  const body = JSON.stringify({ req_id: reqId, ...payload });
  const parsed = new URL(`${BASE_URL}/api/hud-result`);
  const req = http.request(
    {
      hostname: parsed.hostname,
      port: parsed.port || 80,
      path: parsed.pathname,
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "Content-Length": Buffer.byteLength(body),
      },
      timeout: 5000,
    },
    (res) => res.resume()
  );
  req.on("error", () => {});
  req.write(body);
  req.end();
}

async function handleHudCommand(cmd) {
  const reqId = cmd.req_id || "";
  const action = cmd.action || "";
  const params = cmd.params || {};

  try {
    if (action === "switch_hud_tab") {
      const tab = String(params.tab || "exile").toLowerCase();
      switchTab(tab);
      postHudResult(reqId, { ok: true, tab });
      return;
    }

    if (action === "open_trade_url") {
      const url = String(params.url || "https://www.pathofexile.com/trade");
      openTradeUrl(url);
      postHudResult(reqId, { ok: true, url });
      return;
    }

    if (action === "update_hotkeys") {
      const res = registerHotkeys(params);
      postHudResult(reqId, res);
      return;
    }

    postHudResult(reqId, { ok: false, error: `Unknown HUD action: ${action}` });
  } catch (err) {
    postHudResult(reqId, { ok: false, error: String(err) });
  }
}

function connectHudBridge() {
  const url = `${BASE_URL}/api/hud-commands`;
  const req = http.get(url, (res) => {
    res.setEncoding("utf8");
    let buf = "";
    res.on("data", (chunk) => {
      buf += chunk;
      let idx;
      while ((idx = buf.indexOf("\n")) !== -1) {
        const line = buf.slice(0, idx).trim();
        buf = buf.slice(idx + 1);
        if (line.startsWith("data:")) {
          try {
            const cmd = JSON.parse(line.slice(5).trim());
            if (cmd && cmd.req_id) {
              handleHudCommand(cmd);
            }
          } catch (_) {}
        }
      }
    });
    res.on("end", () => setTimeout(connectHudBridge, 1500));
    res.on("error", () => setTimeout(connectHudBridge, 1500));
  });
  req.on("error", () => setTimeout(connectHudBridge, 1500));
}

function createWindow() {
  const display = screen.getPrimaryDisplay();
  const { width: sw, height: sh, x: sx, y: sy } = display.workArea;
  const winW = Math.min(580, Math.max(420, Math.round(sw * 0.34)));
  const winH = Math.min(820, Math.max(580, Math.round(sh * 0.84)));
  expandedBounds = { width: winW, height: winH };

  mainWin = new BrowserWindow({
    title: "Exile AI Overlay",
    width: winW,
    height: winH,
    x: sx + sw - winW - 20,
    y: sy + Math.round((sh - winH) / 2),
    minWidth: 360,
    minHeight: 420,
    frame: false,
    show: false,
    alwaysOnTop: true,
    backgroundColor: "#0b0d12",
    skipTaskbar: false,
    webPreferences: {
      preload: path.join(__dirname, "preload-chrome.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });

  mainWin.setOpacity(0.95);
  mainWin.setAlwaysOnTop(true, "floating");
  mainWin.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true });
  mainWin.loadFile(path.join(__dirname, "chrome.html"));

  // Tab 1: Exile AI local companion
  const exileView = new WebContentsView({
    webPreferences: {
      preload: path.join(__dirname, "preload-exile.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      backgroundThrottling: true,
    },
  });
  exileView.setBackgroundColor("#0b0d12");
  exileView.webContents.setWindowOpenHandler(({ url }) => {
    routeExternalUrl(url);
    return { action: "deny" };
  });
  exileView.webContents.on("will-navigate", (ev, url) => {
    if (!url.startsWith("http://127.0.0.1") && !url.startsWith("http://localhost")) {
      ev.preventDefault();
      routeExternalUrl(url);
    }
  });
  attachCrashRecovery(exileView, "Exile AI", BASE_URL);
  exileView.webContents.session.clearCache().finally(() => {
    exileView.webContents.loadURL(BASE_URL).catch(() => {});
  });

  // Tab 2: Live PoE Trade (lazy-loaded & throttled in background)
  const tradeView = new WebContentsView({
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      backgroundThrottling: true,
    },
  });
  tradeView.setBackgroundColor("#0b0d12");
  tradeView.webContents.setWindowOpenHandler(({ url }) => {
    if (url.includes("pathofexile.com")) {
      tradeView.webContents.loadURL(url).catch(() => {});
    } else {
      shell.openExternal(url).catch(() => {});
    }
    return { action: "deny" };
  });
  attachCrashRecovery(tradeView, "PoE Trade", "https://www.pathofexile.com/trade");

  views = { exile: exileView, trade: tradeView };
  for (const v of Object.values(views)) {
    mainWin.contentView.addChildView(v);
  }

  mainWin.on("resize", layoutViews);
  mainWin.webContents.once("did-finish-load", () => {
    layoutViews();
    sendChromeState();
  });
  mainWin.on("closed", () => {
    mainWin = null;
  });
}

function createOverlayWindow() {
  if (overlayWin && !overlayWin.isDestroyed()) {
    return overlayWin;
  }
  const display = screen.getPrimaryDisplay();
  const { x, y, width, height } = display.bounds;

  overlayWin = new BrowserWindow({
    title: "Exile AI Modular Overlay",
    x,
    y,
    width,
    height,
    transparent: true,
    frame: false,
    hasShadow: false,
    resizable: false,
    movable: false,
    alwaysOnTop: true,
    skipTaskbar: true,
    backgroundColor: "#00000000",
    webPreferences: {
      preload: path.join(__dirname, "preload-overlay.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });

  overlayWin.setAlwaysOnTop(true, "screen-saver");
  overlayWin.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true });
  overlayWin.setIgnoreMouseEvents(true, { forward: true });
  overlayWin.webContents.setWindowOpenHandler(({ url }) => {
    routeExternalUrl(url);
    return { action: "deny" };
  });
  overlayWin.webContents.session.clearCache().finally(() => {
    overlayWin.loadURL(`${BASE_URL}/overlay.html`).catch(() => {});
  });
  overlayWin.on("closed", () => {
    overlayWin = null;
  });
  return overlayWin;
}

function setOverlayMode(mode) {
  const next = mode === "modular" ? "modular" : "classic";
  overlayMode = next;
  if (next === "modular") {
    const ov = createOverlayWindow();
    ov.showInactive();
    if (mainWin && !mainWin.isDestroyed()) mainWin.hide();
  } else {
    if (overlayWin && !overlayWin.isDestroyed()) overlayWin.hide();
    if (mainWin && !mainWin.isDestroyed()) {
      mainWin.show();
      mainWin.focus();
    }
  }
}

function toggleEditMode() {
  if (overlayMode !== "modular") {
    setOverlayMode("modular");
  }
  if (overlayWin && !overlayWin.isDestroyed()) {
    overlayWin.setIgnoreMouseEvents(false);
    overlayWin.show();
    overlayWin.focus();
    overlayWin.webContents.send("overlay:toggle-edit-mode");
  }
}

// IPC handlers
ipcMain.on("hud:switch-tab", (_ev, tab) => switchTab(tab));
ipcMain.on("hud:reload", () => {
  const v = views[activeTab];
  if (v && !v.webContents.isDestroyed()) v.webContents.reloadIgnoringCache();
});
ipcMain.on("hud:back", () => {
  const v = views[activeTab];
  if (v && v.webContents.canGoBack()) v.webContents.goBack();
});
ipcMain.on("hud:open-trade", (_ev, game) => {
  if (overlayMode === "modular") {
    setOverlayMode("classic");
  }
  openTradeUrl(game === "poe2" ? "https://www.pathofexile.com/trade2" : "https://www.pathofexile.com/trade");
});
ipcMain.on("overlay:mode", (_ev, mode) => setOverlayMode(mode));
ipcMain.on("overlay:set-clickthrough", (_ev, ignore) => {
  if (!overlayWin || overlayWin.isDestroyed()) return;
  if (ignore) {
    overlayWin.setIgnoreMouseEvents(true, { forward: true });
  } else {
    overlayWin.setIgnoreMouseEvents(false);
  }
});
ipcMain.on("overlay:pricecheck", () => triggerTooltipCapture());
ipcMain.on("hud:pop-chat", () => popAntigravityChat());
ipcMain.on("hud:launch-pob", () => launchLocalPoB());
ipcMain.on("hud:toggle-pin", () => togglePin());
ipcMain.on("hud:toggle-collapse", () => toggleCollapse());
ipcMain.on("hud:hide", () => mainWin && mainWin.hide());
ipcMain.on("hud:quit", () => {
  removePid();
  app.quit();
});
ipcMain.on("hud:set-opacity", (_ev, val) => {
  if (!mainWin || mainWin.isDestroyed()) return;
  const clamped = Math.max(0.45, Math.min(1.0, Number(val) || 0.95));
  mainWin.setOpacity(clamped);
});

function normalizeAccelerator(raw) {
  const s = String(raw || "").trim();
  if (!s) return "";
  return s
    .replace(/\bCtrl\b/gi, "CommandOrControl")
    .replace(/\bWin\b/gi, "Super")
    .replace(/\bMeta\b/gi, "Super");
}

function registerHotkeys(cfg = {}) {
  const pcKey = normalizeAccelerator(cfg.hotkey_pricecheck || "F8");
  const hudKey = normalizeAccelerator(cfg.hotkey_hud || "F9");
  const chatKey = normalizeAccelerator(cfg.hotkey_chat || "F10");

  globalShortcut.unregisterAll();
  const registered = {};
  const failed = {};

  const tryBind = (label, accel, fn) => {
    if (!accel) return;
    try {
      const ok = globalShortcut.register(accel, fn);
      if (ok) registered[label] = accel;
      else failed[label] = `${accel} (in use by another app or OS)`;
    } catch (err) {
      failed[label] = `${accel} (${err.message || "invalid key"})`;
    }
  };

  tryBind("pricecheck", pcKey, triggerTooltipCapture);
  tryBind("hud", hudKey, toggleVisibility);
  tryBind("chat", chatKey, popAntigravityChat);
  tryBind("edit_mode", "F11", toggleEditMode);

  // Keep Super+X as an extra HUD toggle fallback if not already used
  if (![pcKey, hudKey, chatKey].map((k) => k.toLowerCase()).includes("super+x")) {
    try { globalShortcut.register("Super+X", toggleVisibility); } catch (_) {}
  }

  return {
    ok: Object.keys(failed).length === 0,
    registered,
    failed,
  };
}

function loadAndRegisterSavedHotkeys() {
  const req = http.get(`${BASE_URL}/api/config`, (res) => {
    let raw = "";
    res.setEncoding("utf8");
    res.on("data", (chunk) => { raw += chunk; });
    res.on("end", () => {
      try {
        const parsed = JSON.parse(raw);
        registerHotkeys(parsed.config || {});
      } catch (_) {
        registerHotkeys({});
      }
    });
  });
  req.on("error", () => registerHotkeys({}));
  req.setTimeout(3000, () => {
    req.destroy();
    registerHotkeys({});
  });
}

function applyStartupOverlayMode() {
  const req = http.get(`${BASE_URL}/api/layouts`, (res) => {
    let raw = "";
    res.setEncoding("utf8");
    res.on("data", (chunk) => { raw += chunk; });
    res.on("end", () => {
      try {
        const parsed = JSON.parse(raw);
        const layouts = parsed.layouts || {};
        const ap = layouts.active_preset || "mapping";
        const mode = layouts.presets?.[ap]?.mode === "classic" ? "classic" : "modular";
        setOverlayMode(mode);
      } catch (_) {
        setOverlayMode("modular");
      }
    });
  });
  req.on("error", () => setOverlayMode("modular"));
  req.setTimeout(2500, () => {
    req.destroy();
    setOverlayMode("modular");
  });
}

app.on("second-instance", () => forceShow());

app.whenReady().then(() => {
  writePid();
  createWindow();
  connectHudBridge();
  loadAndRegisterSavedHotkeys();
  applyStartupOverlayMode();
});

process.on("SIGUSR1", toggleVisibility);
process.on("SIGUSR2", forceShow);
process.on("SIGTERM", () => { removePid(); app.quit(); });
process.on("SIGINT", () => { removePid(); app.quit(); });

app.on("will-quit", () => {
  globalShortcut.unregisterAll();
  removePid();
});
