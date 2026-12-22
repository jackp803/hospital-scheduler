import { app, BrowserWindow, dialog, ipcMain } from "electron";
import { ChildProcess, spawn } from "child_process";
import fs from "fs";
import http from "http";
import net from "net";
import path from "path";

let mainWindow: BrowserWindow | null = null;
let sidecarProc: ChildProcess | null = null;
let apiBaseUrl = "http://127.0.0.1:18421";

function findFreePort(preferred: number): Promise<number> {
  return new Promise((resolve) => {
    const server = net.createServer();
    server.unref();
    server.on("error", () => {
      const fallback = net.createServer();
      fallback.unref();
      fallback.listen(0, "127.0.0.1", () => {
        const addr = fallback.address();
        const port = typeof addr === "object" && addr ? addr.port : preferred + 1;
        fallback.close(() => resolve(port));
      });
    });
    server.listen(preferred, "127.0.0.1", () => {
      server.close(() => resolve(preferred));
    });
  });
}

function waitForHealth(url: string, timeoutMs = 25000): Promise<void> {
  const start = Date.now();
  return new Promise((resolve, reject) => {
    const check = () => {
      const req = http.get(`${url}/api/health`, (res) => {
        res.resume();
        if (res.statusCode === 200) {
          resolve();
        } else if (Date.now() - start > timeoutMs) {
          reject(new Error(`Engine health check failed with status ${res.statusCode}`));
        } else {
          setTimeout(check, 250);
        }
      });
      req.on("error", () => {
        if (Date.now() - start > timeoutMs) {
          reject(new Error("Timed out waiting for local scheduling engine to start"));
        } else {
          setTimeout(check, 250);
        }
      });
    };
    check();
  });
}

async function startSidecar(): Promise<void> {
  if (process.env.SCHEDULER_EXTERNAL_API_URL) {
    apiBaseUrl = process.env.SCHEDULER_EXTERNAL_API_URL;
    return;
  }

  const port = await findFreePort(18421);
  apiBaseUrl = `http://127.0.0.1:${port}`;
  // Electron derives userData from the product name. Keep installed projects accessible after the rename.
  const dbPath = path.join(app.getPath("userData"), "scheduler.db");
  const legacyDb = path.join(app.getPath("appData"), "醫院三班排班系統", "scheduler.db");
  const database = app.isPackaged && !fs.existsSync(dbPath) && fs.existsSync(legacyDb) ? legacyDb : dbPath;

  let cmd: string;
  let args: string[];
  let cwd: string | undefined;

  if (app.isPackaged) {
    const binName = process.platform === "win32" ? "scheduler-engine.exe" : "scheduler-engine";
    const binDir = path.join(process.resourcesPath, "engine-bin");
    cmd = path.join(binDir, binName);
    args = ["--host", "127.0.0.1", "--port", String(port), "--db", database];
    cwd = binDir;
  } else {
    const repoRoot = path.resolve(__dirname, "..", "..");
    const engineDir = path.join(repoRoot, "engine");
    const venvPy =
      process.platform === "win32"
        ? path.join(engineDir, ".venv", "Scripts", "python.exe")
        : path.join(engineDir, ".venv", "bin", "python");
    cmd = fs.existsSync(venvPy) ? venvPy : process.platform === "win32" ? "python" : "python3";
    args = ["-m", "scheduler_engine.sidecar_main", "--host", "127.0.0.1", "--port", String(port), "--db", database];
    cwd = engineDir;
  }

  sidecarProc = spawn(cmd, args, {
    cwd,
    stdio: ["ignore", "pipe", "pipe"],
    windowsHide: true,
  });

  sidecarProc.stdout?.on("data", (d) => console.log(`[engine] ${d.toString().trim()}`));
  sidecarProc.stderr?.on("data", (d) => console.error(`[engine:err] ${d.toString().trim()}`));
  sidecarProc.on("exit", (code) => {
    console.log(`[engine] exited with code ${code}`);
    sidecarProc = null;
  });

  await waitForHealth(apiBaseUrl);
}

function stopSidecar(): void {
  if (sidecarProc && !sidecarProc.killed) {
    try {
      sidecarProc.kill();
    } catch {
      // ignore
    }
    sidecarProc = null;
  }
}

async function createWindow(): Promise<void> {
  mainWindow = new BrowserWindow({
    width: 1400,
    height: 900,
    minWidth: 1120,
    minHeight: 720,
    title: "排班軟體",
    backgroundColor: "#F5EFE8",
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  const devUrl = process.env.VITE_DEV_SERVER_URL;
  if (devUrl) {
    await mainWindow.loadURL(devUrl);
  } else {
    await mainWindow.loadFile(path.join(__dirname, "..", "dist", "index.html"));
  }

  mainWindow.on("closed", () => {
    mainWindow = null;
  });
}

ipcMain.handle("get-api-base-url", () => apiBaseUrl);

ipcMain.handle(
  "save-binary-file",
  async (_event, { defaultName, base64Data }: { defaultName: string; base64Data: string }) => {
    const res = await dialog.showSaveDialog({
      title: "匯出班表 Excel 檔案",
      defaultPath: defaultName,
      filters: [{ name: "Excel 活頁簿", extensions: ["xlsx"] }],
    });
    if (res.canceled || !res.filePath) {
      return { saved: false };
    }
    fs.writeFileSync(res.filePath, Buffer.from(base64Data, "base64"));
    return { saved: true, filePath: res.filePath };
  }
);

app.whenReady().then(async () => {
  try {
    await startSidecar();
    await createWindow();
  } catch (err) {
    dialog.showErrorBox(
      "排班引擎啟動失敗",
      `無法啟動本機排班計算引擎：\n${err instanceof Error ? err.message : String(err)}`
    );
    app.quit();
  }
});

app.on("before-quit", () => {
  stopSidecar();
});

app.on("window-all-closed", () => {
  stopSidecar();
  if (process.platform !== "darwin") {
    app.quit();
  }
});

app.on("activate", () => {
  if (BrowserWindow.getAllWindows().length === 0) {
    void createWindow();
  }
});
