import { contextBridge, ipcRenderer } from "electron";

contextBridge.exposeInMainWorld("desktopApi", {
  getApiBaseUrl: (): Promise<string> => ipcRenderer.invoke("get-api-base-url"),
  saveBinaryFile: (defaultName: string, base64Data: string): Promise<{ saved: boolean; filePath?: string }> =>
    ipcRenderer.invoke("save-binary-file", { defaultName, base64Data }),
  platform: process.platform,
});
