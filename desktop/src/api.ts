/// <reference types="vite/client" />
import type {
  AppConfig,
  CreateOrderResponse,
  OrderStatus,
  PaymentOrderRecord,
  PaymentSettings,
  WebhookTestResult,
  CandidateSolution,
  CoordinationFeedback,
  CoordinationItem,
  ImportPreviewResult,
  LaborSystem,
  ShiftType,
  ProjectListItem,
  ProjectRecord,
  ScheduleAssignment,
  ScheduleRequest,
  SolveResponse,
  ValidationReport,
} from "./types";

let cachedBaseUrl: string | null = null;
let webMode = !window.desktopApi;
const tokenKey = "hospital_scheduler_tokens_v1";
const transientTokens = new Map<string, string>();

function readTokens(): Map<string, string> {
  try {
    const saved = JSON.parse(localStorage.getItem(tokenKey) ?? "{}");
    const tokens = new Map<string, string>();
    for (const [id, value] of Object.entries(saved)) {
      if (typeof value === "string" && value) tokens.set(id, value);
    }
    return new Map([...tokens, ...transientTokens]);
  } catch {
    return new Map(transientTokens);
  }
}

function saveToken(id: string, token?: string) {
  if (!webMode) return;
  const tokens = readTokens();
  if (token) tokens.set(id, token);
  else tokens.delete(id);
  try {
    localStorage.setItem(tokenKey, JSON.stringify(Object.fromEntries(tokens)));
    transientTokens.clear();
  } catch {
    // Private browsing may disable persistence. Keep the current session usable.
    if (token) transientTokens.set(id, token);
    else transientTokens.delete(id);
  }
}

function rememberProject(record: ProjectRecord) {
  if (record.access_token) saveToken(record.project_id, record.access_token);
  return record;
}

function requestHeaders(path: string, init?: RequestInit, orderProjectId?: string) {
  const headers = new Headers(init?.headers);
  headers.set("Content-Type", "application/json");
  if (!webMode) return headers;
  if (path === "/api/projects" && (!init?.method || init.method === "GET")) {
    headers.set("X-Project-Tokens", [...readTokens().values()].join(","));
  } else {
    const id = orderProjectId ?? path.match(/^\/api\/projects\/([^/?]+)/)?.[1];
    const token = id && readTokens().get(id);
    if (token) headers.set("X-Access-Token", token);
  }
  return headers;
}

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

export interface CreateMonthlyProjectPayload {
  name?: string;
  description?: string;
  year_month: string;
  target_shifts: ShiftType[];
  staff_names: string[];
  min_staff: number;
  max_staff: number;
  ideal_staff?: number | null;
  labor_system?: LaborSystem;
  cycle_anchor_date?: string | null;
  min_off_days_per_14d?: number;
  max_consecutive_work_days?: number;
  min_rest_hours_between_shifts?: number;
  auto_assume_prior_rest?: boolean;
  preset_mode?: "nursing" | "general";
  require_leader?: boolean | null;
  avoid_long_streaks?: boolean;
  fair_holidays?: boolean;
  enable_mentoring?: boolean | null;
  enforce_statutory_leave_types?: boolean;
  enable_coordination_search?: boolean;
}

export async function getApiBaseUrl(): Promise<string> {
  if (cachedBaseUrl !== null) return cachedBaseUrl;
  if (window.desktopApi) {
    cachedBaseUrl = await window.desktopApi.getApiBaseUrl();
  } else {
    const configured: string | undefined = import.meta.env.VITE_API_BASE_URL;
    cachedBaseUrl = configured?.trim().replace(/\/+$/, "") ||
      (window.location.port === "5173" ? "http://127.0.0.1:18421" : "");
  }
  return cachedBaseUrl;
}

async function req<T>(path: string, init?: RequestInit, orderProjectId?: string): Promise<T> {
  const base = await getApiBaseUrl();
  const res = await fetch(`${base}${path}`, {
    ...init,
    headers: requestHeaders(path, init, orderProjectId),
    cache: "no-store",
    referrerPolicy: "no-referrer",
  });
  if (!res.ok) {
    let msg = `請求失敗 (HTTP ${res.status})`;
    try {
      const err = await res.json();
      if (typeof err?.detail === "string") msg = err.detail;
      else if (Array.isArray(err?.detail)) msg = err.detail.map((item: { msg: string }) => item.msg).join("、");
    } catch {
      // ignore
    }
    throw new ApiError(res.status, msg);
  }
  return res.json() as Promise<T>;
}

function projectReq(path: string, init?: RequestInit) {
  return req<ProjectRecord>(path, init).then(rememberProject);
}

export function adminApi(secret: string) {
  const send = <T>(path: string, method = "GET", body?: unknown) =>
    req<T>(`/api/admin/${path}`, {
      method, headers: { "X-Admin-Secret": secret }, body: JSON.stringify(body),
    });
  return {
    listOrders: (status?: PaymentOrderRecord["status"]) =>
      send<PaymentOrderRecord[]>(status ? `orders?status=${status}` : "orders"),
    approveOrder: (id: string, note?: string) =>
      send<OrderStatus>(`orders/${encodeURIComponent(id)}/approve`, "POST", { note }),
    rejectOrder: (id: string, note?: string) =>
      send<{ order: PaymentOrderRecord }>(`orders/${encodeURIComponent(id)}/reject`, "POST", { note }),
    getPaymentSettings: () => send<PaymentSettings>("payment-settings"),
    updatePaymentSettings: (settings: PaymentSettings) => send<PaymentSettings>("payment-settings", "PUT", settings),
    previewTwqr: (params?: {
      bank_code?: string;
      bank_account?: string;
      amount_twd?: number;
      memo_code?: string;
      include_amount?: boolean;
    }) => {
      const query = new URLSearchParams();
      for (const [name, value] of Object.entries(params ?? {})) {
        if (value !== undefined) query.set(name, String(value));
      }
      return send<{ twqr_uri: string; twqr_qr_data_url: string }>(
        query.size ? `twqr-preview?${query}` : "twqr-preview",
      );
    },
    testWebhook: (rawText: string, allowAmountOnlyFallback = false) =>
      send<WebhookTestResult>("test-webhook", "POST", { raw_text: rawText, allow_amount_only_fallback: allowAmountOnlyFallback }),
  };
}

export const api = {
  getConfig: async () => {
    const config = await req<AppConfig>("/api/config");
    webMode = config.web_mode;
    return config;
  },
  getProjectByToken: (token: string) => projectReq(`/api/projects/by-token/${encodeURIComponent(token)}`),
  createOrder: (projectId: string) => req<CreateOrderResponse>(`/api/projects/${projectId}/orders`, { method: "POST" }),
  getOrder: (orderId: string, projectId: string) =>
    req<OrderStatus>(`/api/orders/${encodeURIComponent(orderId)}`, undefined, projectId),
  submitOrderProof: (orderId: string, projectId: string, payerHint: string) =>
    req<OrderStatus>(`/api/orders/${encodeURIComponent(orderId)}/submit-proof`, {
      method: "POST", body: JSON.stringify({ payer_hint: payerHint }),
    }, projectId),
  createMonthlyProject: (body: CreateMonthlyProjectPayload): Promise<ProjectRecord> =>
    projectReq("/api/projects/create-monthly", { method: "POST", body: JSON.stringify(body) }),
  health: () => req<{ status: string; version: string }>("/api/health"),
  listProjects: () => req<ProjectListItem[]>("/api/projects"),
  getProject: (id: string) => projectReq(`/api/projects/${id}`),
  updateProject: (id: string, request: ScheduleRequest, auditDetail?: string) =>
    projectReq(`/api/projects/${id}`, {
      method: "PUT",
      body: JSON.stringify({ request, audit_detail: auditDetail ?? "更新專案設定" }),
    }),
  deleteProject: async (id: string) => {
    const result = await req<{ deleted: boolean }>(`/api/projects/${id}`, { method: "DELETE" });
    if (result.deleted) saveToken(id);
    return result;
  },
  solve: (id: string) => req<SolveResponse>(`/api/projects/${id}/solve`, { method: "POST" }),
  validate: (id: string, assignments: ScheduleAssignment[], coordinationItems: CoordinationItem[]) =>
    req<ValidationReport>(`/api/projects/${id}/validate`, {
      method: "POST",
      body: JSON.stringify({ assignments, coordination_items: coordinationItems }),
    }),
  submitFeedback: (id: string, feedback: CoordinationFeedback, autoReSolve = true) =>
    req<{ project: ProjectRecord; solve: SolveResponse | null }>(`/api/projects/${id}/coordination/feedback`, {
      method: "POST",
      body: JSON.stringify({ feedback, auto_re_solve: autoReSolve }),
    }).then(result => { rememberProject(result.project); return result; }),
  confirmOfficial: (id: string, solution: CandidateSolution) =>
    projectReq(`/api/projects/${id}/confirm`, {
      method: "POST",
      body: JSON.stringify({ solution }),
    }),
  importPreview: (id: string, payload: Record<string, unknown>) =>
    req<ImportPreviewResult>(`/api/projects/${id}/import/preview`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  importCommit: (id: string, payload: Record<string, unknown>) =>
    projectReq(`/api/projects/${id}/import/commit`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  exportExcel: async (id: string, projectName: string, solution: CandidateSolution): Promise<string> => {
    const base = await getApiBaseUrl();
    const path = `/api/projects/${id}/export/excel`;
    const res = await fetch(`${base}${path}`, {
      method: "POST",
      headers: requestHeaders(path),
      referrerPolicy: "no-referrer",
      body: JSON.stringify({ solution }),
    });
    if (!res.ok) throw new ApiError(res.status, `匯出失敗 (HTTP ${res.status})`);
    const arrayBuf = await res.arrayBuffer();
    const defaultName = `${projectName}_${solution.solution_id}.xlsx`.replace(/[\\/:*?"<>|]/g, "_");

    if (window.desktopApi) {
      const bytes = new Uint8Array(arrayBuf);
      let bin = "";
      for (let i = 0; i < bytes.byteLength; i++) bin += String.fromCharCode(bytes[i]);
      const base64 = btoa(bin);
      const saved = await window.desktopApi.saveBinaryFile(defaultName, base64);
      return saved.saved ? `已匯出至 ${saved.filePath}` : "已取消匯出";
    } else {
      const blob = new Blob([arrayBuf], {
        type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
      });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = defaultName;
      a.click();
      URL.revokeObjectURL(url);
      return `已下載 ${defaultName}`;
    }
  },
};
