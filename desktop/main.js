const { app, BrowserWindow, ipcMain, screen, Tray, Menu, nativeImage, dialog } = require("electron");
const path = require("path");
const fs = require("fs");
const { spawn } = require("child_process");
const koffi = require("koffi");

const user32 = koffi.load("user32.dll");
const GetAsyncKeyState = user32.func("short __stdcall GetAsyncKeyState(int vKey)");

const ROOT = path.resolve(__dirname, "..");
const PYTHON = path.join(ROOT, ".venv", "Scripts", "python.exe");
const MODEL_ICON = path.join(ROOT, "src", "mnemos", "web", "assets", "live2d", "whale", "model", "icon.png");
const BACKEND_LOG = path.join(ROOT, "data", "electron-backend.log");

let mainWindow = null;
let tray = null;
let backend = null;
let quitting = false;
let clickMode = "auto";
let hitRegions = [];
let viewport = { width: 430, height: 680 };
let lastIgnoreMouse = null;
let mouseTimer = null;
let leftWasDown = false;
let dragActive = false;
let dragStartPoint = null;
let dragMoved = false;

const hasLock = app.requestSingleInstanceLock();
if (!hasLock) {
  app.quit();
} else {
  app.on("second-instance", () => showWindow());
}

function appendBackendLog(chunk) {
  try {
    fs.mkdirSync(path.dirname(BACKEND_LOG), { recursive: true });
    fs.appendFileSync(BACKEND_LOG, chunk, "utf8");
  } catch (_) {}
}

function startBackend() {
  return new Promise((resolve, reject) => {
    if (!fs.existsSync(PYTHON)) {
      reject(new Error(`Python environment not found: ${PYTHON}`));
      return;
    }

    backend = spawn(PYTHON, ["-m", "mnemos.server", "--no-browser"], {
      cwd: ROOT,
      windowsHide: true,
      env: {
        ...process.env,
        PYTHONUNBUFFERED: "1",
        MNEMOS_SELF_EXE: process.execPath,
      },
      stdio: ["ignore", "pipe", "pipe"],
    });

    let buffer = "";
    let settled = false;
    const timeout = setTimeout(() => {
      if (!settled) {
        settled = true;
        reject(new Error("Mnemos backend did not start within 25 seconds."));
      }
    }, 25000);

    const onOutput = (data) => {
      const text = data.toString();
      appendBackendLog(text);
      buffer += text;
      const match = buffer.match(/Mnemos server:\s*(http:\/\/[^\s]+)/);
      if (match && !settled) {
        settled = true;
        clearTimeout(timeout);
        resolve(match[1]);
      }
    };

    backend.stdout.on("data", onOutput);
    backend.stderr.on("data", (data) => appendBackendLog(data.toString()));
    backend.on("error", (error) => {
      if (!settled) {
        settled = true;
        clearTimeout(timeout);
        reject(error);
      }
    });
    backend.on("exit", (code) => {
      if (!quitting && mainWindow) {
        dialog.showErrorBox("Mnemos 后端已退出", `Python 后端退出码：${code}\n日志：${BACKEND_LOG}`);
        app.quit();
      }
    });
  });
}

function stopBackend() {
  if (!backend || backend.killed) return;
  const pid = backend.pid;
  backend = null;
  try {
    spawn("taskkill", ["/pid", String(pid), "/T", "/F"], {
      windowsHide: true,
      stdio: "ignore",
    });
  } catch (_) {}
}

function showWindow() {
  if (!mainWindow) return;
  mainWindow.show();
  mainWindow.setAlwaysOnTop(true, "floating");
  mainWindow.focus();
}

function toggleWindow() {
  if (!mainWindow) return;
  if (mainWindow.isVisible()) mainWindow.hide();
  else showWindow();
}

function openSettings() {
  showWindow();
  if (!mainWindow || mainWindow.isDestroyed()) return;
  mainWindow.webContents
    .executeJavaScript("window.MnemosUI?.openMemory?.()")
    .catch(() => {});
}

function togglePerception() {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  mainWindow.webContents
    .executeJavaScript("window.MnemosUI?.togglePerception?.()")
    .catch(() => {});
}

function toggleVoice() {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  mainWindow.webContents
    .executeJavaScript("window.MnemosUI?.toggleTts?.()")
    .catch(() => {});
}

function openApiKeySetting() {
  showWindow();
  if (!mainWindow || mainWindow.isDestroyed()) return;
  mainWindow.webContents
    .executeJavaScript(`window.MnemosUI?.openMemory?.().then(() => {
      const input = document.querySelector("#apiKeyInput");
      if (input) { input.focus(); input.select(); }
    })`)
    .catch(() => {});
}

function openNameSetting() {
  showWindow();
  if (!mainWindow || mainWindow.isDestroyed()) return;
  mainWindow.webContents
    .executeJavaScript(`window.MnemosUI?.openMemory?.().then(() => {
      const input = document.querySelector("#userNameSetting");
      if (input) { input.focus(); input.select(); }
    })`)
    .catch(() => {});
}

function createTray() {
  let image = nativeImage.createFromPath(MODEL_ICON);
  if (!image.isEmpty()) image = image.resize({ width: 32, height: 32 });
  tray = new Tray(image);
  tray.setToolTip("Mnemos 鲸鱼娘");
  tray.setContextMenu(
    Menu.buildFromTemplate([
      { label: "显示 / 隐藏", click: toggleWindow },
      { label: "设置与记忆", click: openSettings },
      { label: "配置 API Key", click: openApiKeySetting },
      { label: "修改称呼", click: openNameSetting },
      { label: "切换桌面感知", click: togglePerception },
      { label: "切换语音朗读", click: toggleVoice },
      { type: "separator" },
      {
        label: "退出 Mnemos",
        click: () => {
          quitting = true;
          app.quit();
        },
      },
    ])
  );
  tray.on("double-click", showWindow);
  tray.on("click", toggleWindow);
}

function isInsideHitRegion(x, y, dragOnly = false) {
  if (!mainWindow || hitRegions.length === 0) return false;
  const bounds = mainWindow.getBounds();
  const localX = (x - bounds.x) / (bounds.width / Math.max(1, viewport.width));
  const localY = (y - bounds.y) / (bounds.height / Math.max(1, viewport.height));
  return hitRegions.some(
    (region) =>
      (!dragOnly || region.drag) &&
      localX >= region.left &&
      localX <= region.right &&
      localY >= region.top &&
      localY <= region.bottom
  );
}

function updateClickThrough() {
  if (!mainWindow || !mainWindow.isVisible()) return;
  const point = screen.getCursorScreenPoint();
  const inside = isInsideHitRegion(point.x, point.y);
  const insideDrag = isInsideHitRegion(point.x, point.y, true);
  const leftDown = (GetAsyncKeyState(0x01) & 0x8000) !== 0;

  if (leftDown && !leftWasDown && insideDrag && clickMode !== "full") {
    dragActive = true;
    dragStartPoint = point;
    dragMoved = false;
    mainWindow.webContents.send("mnemos:drag", { type: "start" });
  }

  if (dragActive && leftDown && dragStartPoint) {
    const dx = point.x - dragStartPoint.x;
    const dy = point.y - dragStartPoint.y;
    if (Math.abs(dx) > 2 || Math.abs(dy) > 2) dragMoved = true;
    if (dragMoved) {
      mainWindow.webContents.send("mnemos:drag", { type: "move", dx, dy });
    }
  }

  if (dragActive && !leftDown) {
    mainWindow.webContents.send("mnemos:drag", { type: "end", moved: dragMoved });
    dragActive = false;
    dragStartPoint = null;
    dragMoved = false;
  }
  const ignore =
    dragActive || clickMode === "off"
      ? false
      : clickMode === "full"
        ? true
        : !inside;
  if (ignore !== lastIgnoreMouse) {
    mainWindow.setIgnoreMouseEvents(ignore, { forward: true });
    lastIgnoreMouse = ignore;
  }
  leftWasDown = leftDown;
}

function registerIpc() {
  ipcMain.handle("mnemos:set-hit-regions", (_event, regions, _dpr, width, height) => {
    hitRegions = Array.isArray(regions)
      ? regions.filter((region) => region && region.right > region.left && region.bottom > region.top)
      : [];
    viewport = {
      width: Math.max(1, Number(width) || 430),
      height: Math.max(1, Number(height) || 680),
    };
    updateClickThrough();
    return true;
  });

  ipcMain.handle("mnemos:set-widget-mode", (_event, enabled) => {
    clickMode = enabled ? "auto" : "off";
    updateClickThrough();
    return Boolean(enabled);
  });

  ipcMain.handle("mnemos:refresh-transparency", () => true);
}

async function createWindow(serverUrl) {
  const area = screen.getPrimaryDisplay().workArea;
  mainWindow = new BrowserWindow({
    x: area.x,
    y: area.y,
    width: area.width,
    height: area.height,
    frame: false,
    transparent: true,
    backgroundColor: "#00000000",
    hasShadow: false,
    resizable: false,
    movable: false,
    minimizable: false,
    maximizable: false,
    type: "toolbar",
    alwaysOnTop: true,
    skipTaskbar: true,
    show: false,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      backgroundThrottling: false,
      autoplayPolicy: "no-user-gesture-required",
    },
  });

  mainWindow.setAlwaysOnTop(true, "floating");
  mainWindow.setMenuBarVisibility(false);
  mainWindow.setIgnoreMouseEvents(true, { forward: true });
  lastIgnoreMouse = true;

  mainWindow.once("ready-to-show", () => {
    mainWindow.showInactive();
    mainWindow.setAlwaysOnTop(true, "floating");
  });

  mainWindow.on("close", (event) => {
    if (!quitting) {
      event.preventDefault();
      mainWindow.hide();
    }
  });

  await mainWindow.loadURL(`${serverUrl}?widget=1`);
  mouseTimer = setInterval(updateClickThrough, 16);
}

app.on("before-quit", () => {
  quitting = true;
  if (mouseTimer) clearInterval(mouseTimer);
  stopBackend();
});

app.on("window-all-closed", () => {
  // Keep the tray and backend alive until the user explicitly quits.
});

app.whenReady().then(async () => {
  registerIpc();
  createTray();
  try {
    const serverUrl = await startBackend();
    await createWindow(serverUrl);
  } catch (error) {
    appendBackendLog(`Electron startup failed: ${error.stack || error}\n`);
    dialog.showErrorBox("Mnemos 启动失败", String(error.message || error));
    quitting = true;
    app.quit();
  }
});
