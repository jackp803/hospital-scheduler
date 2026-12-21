import React, { useEffect, useState } from "react";
import {
  AlertTriangle,
  Award,
  BarChart3,
  CalendarRange,
  CalendarPlus,
  CalendarDays,
  Plus,
  CheckCircle2,
  Database,
  Download,
  GitCompare,
  KeyRound,
  Link2,
  LockKeyholeOpen,
  Menu,
  X,
  Play,
  Settings,
  ShieldCheck,
  Sparkles,
  Trash2,
} from "lucide-react";
import { api, ApiError } from "./api";
import { PaymentModal } from "./components/PaymentModal";
import { AdminPanelModal } from "./components/AdminPanelModal";
import { CoordinationPanel } from "./components/CoordinationPanel";
import { DataAndImportTab } from "./components/DataAndImportTab";
import { RulesTab } from "./components/RulesTab";
import { ScheduleGrid } from "./components/ScheduleGrid";
import { MonthlySetupModal } from "./components/MonthlySetupModal";
import { MonthlyInputGrid } from "./components/MonthlyInputGrid";
import {
  SHIFT_LABEL,
  STATUS_LABEL,
  type AppConfig,
  type CandidateSolution,
  type CoordinationFeedback,
  type ProjectListItem,
  type ProjectRecord,
  type ScenarioMeta,
  type ScheduleAssignment,
  type ScheduleRequest,
  type ValidationReport,
} from "./types";

type TabId = "input" | "compare" | "grid" | "coordination" | "data" | "rules";

export default function App() {
  const [config, setConfig] = useState<AppConfig>();
  const [paymentOpen, setPaymentOpen] = useState(false);
  const [adminOpen, setAdminOpen] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [engineReady, setEngineReady] = useState(false);
  const [scenarios, setScenarios] = useState<ScenarioMeta[]>([]);
  const [projects, setProjects] = useState<ProjectListItem[]>([]);
  const [project, setProject] = useState<ProjectRecord | null>(null);
  const [activeTab, setActiveTab] = useState<TabId>("compare");
  const [monthlySetup, setMonthlySetup] = useState(false);
  const [draft, setDraft] = useState<ScheduleRequest | null>(null);
  const web = Boolean(config?.web_mode);
  const locked = Boolean(web && project && !project.is_unlocked);
  const previewDays = project?.preview_days ?? config?.preview_days ?? 7;
  const price = config?.unlock_price_twd ?? 29;
  const openPayment = () => setPaymentOpen(true);

  // Active working candidate & Undo/Redo history
  const [selectedSolIdx, setSelectedSolIdx] = useState(0);
  const [workingSol, setWorkingSol] = useState<CandidateSolution | null>(null);
  const [workingValidation, setWorkingValidation] = useState<ValidationReport | null>(null);
  const [undoStack, setUndoStack] = useState<CandidateSolution[]>([]);
  const [redoStack, setRedoStack] = useState<CandidateSolution[]>([]);

  const [busy, setBusy] = useState(false);
  const [validating, setValidating] = useState(false);
  const [toast, setToast] = useState<{ kind: "ok" | "err" | "info"; text: string } | null>(null);

  const showToast = (kind: "ok" | "err" | "info", text: string) => {
    setToast({ kind, text });
    setTimeout(() => setToast((cur) => (cur?.text === text ? null : cur)), 5000);
  };

  const selectProject = (rec: ProjectRecord) => {
    setSidebarOpen(false);
    setDraft(null);
    setProject(rec);
    const sols = rec.latest_solve?.solutions ?? [];
    if (rec.official_schedule) {
      setWorkingSol(rec.official_schedule);
      setWorkingValidation(rec.official_schedule.validation);
      setSelectedSolIdx(-1);
    } else if (sols.length > 0) {
      setWorkingSol(sols[0]);
      setWorkingValidation(sols[0].validation);
      setSelectedSolIdx(0);
    } else {
      setWorkingSol(null);
      setWorkingValidation(null);
      setSelectedSolIdx(0);
    }
    setUndoStack([]);
    setRedoStack([]);
  };

  const loadProject = async (pid: string) => selectProject(await api.getProject(pid));

  const persistInput = async (request: ScheduleRequest) => {
    if (!project) throw new Error("請先選擇專案。");
    const updated = await api.updateProject(project.project_id, request, "儲存月度排班輸入");
    setProject(updated);
    setDraft(null);
    setProjects(list => list.map(p => p.project_id === updated.project_id ?
      { ...p, staff_count: updated.request.staff.length, updated_at: updated.updated_at } : p));
  };

  const navigate = async (action: () => void | Promise<void>) => {
    if (busy) return;
    setBusy(true);
    try {
      if (draft) await persistInput(draft);
      await action();
    } catch (err) {
      showToast("err", err instanceof Error ? err.message : "無法切換專案或頁面");
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    if (!draft) return;
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [Boolean(draft)]);

  const refreshAll = async (selectId?: string) => {
    const [sc, list] = await Promise.all([api.listScenarios(), api.listProjects()]);
    setScenarios(sc);
    setProjects(list);
    if (selectId) {
      await loadProject(selectId);
    } else if (list.length > 0 && !project) {
      await loadProject(list[0].project_id);
    }
  };

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const settings = await api.getConfig();
        if (cancelled) return;
        setConfig(settings);
        await api.health();
        const token = settings.web_mode && new URLSearchParams(location.search).get("token");
        let pickup: ProjectRecord | undefined;
        if (token) {
          try {
            pickup = await api.getProjectByToken(token);
          } catch {
            if (!cancelled) showToast("err", "無法開啟專屬連結，請確認網址完整或稍後再試。");
          }
        }
        const [sc, list] = await Promise.all([api.listScenarios(), api.listProjects()]);
        const initial = pickup ?? (!token && list.length ? await api.getProject(list[0].project_id) : null);
        if (cancelled) return;
        setScenarios(sc);
        setProjects(list);
        if (initial) selectProject(initial);
        setEngineReady(true);
      } catch (err) {
        if (!cancelled) showToast("err", `無法連線至排班引擎：${err instanceof Error ? err.message : String(err)}`);
      }
    })();
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    if (!web) return;
    const syncAdmin = () => setAdminOpen(location.hash === "#admin");
    syncAdmin();
    window.addEventListener("hashchange", syncAdmin);
    return () => window.removeEventListener("hashchange", syncAdmin);
  }, [web]);

  useEffect(() => {
    if (!web || !engineReady) return;
    const url = new URL(location.href);
    if (url.searchParams.has("token") && url.searchParams.get("token") !== project?.access_token) {
      url.searchParams.delete("token");
      history.replaceState(history.state, "", url);
    }
  }, [web, engineReady, project?.access_token]);

  const copyLink = async () => {
    if (!project?.access_token) return;
    const link = `${location.origin}/?token=${encodeURIComponent(project.access_token)}`;
    try {
      await navigator.clipboard.writeText(link);
      showToast("ok", "已複製專屬連結。持有連結即可查看及修改專案，請妥善保存。");
    } catch {
      window.prompt("請複製並妥善保管專屬連結，持有者可查看及修改專案。", link);
    }
  };

  const reloadUnlocked = async () => {
    if (!project) return;
    setBusy(true);
    try {
      const updated = await api.getProject(project.project_id);
      if (!updated.is_unlocked) throw new Error("尚未取得解鎖資料。");
      const candidates = updated.latest_solve?.solutions ?? [];
      const index = candidates.findIndex(sol => sol.solution_id === workingSol?.solution_id);
      let next = index >= 0 ? candidates[index] : updated.official_schedule ?? candidates[0] ?? null;
      // Preserve edits made in the visible days only. Never merge masked cells into the full solution.
      if (next && workingSol && undoStack.length && next.solution_id === workingSol.solution_id) {
        const original = selectedSolIdx === -1 ? project.official_schedule : project.latest_solve?.solutions[selectedSolIdx];
        const key = (cell: ScheduleAssignment) => `${cell.staff_id}/${cell.date}`;
        const originals = new Map(original?.assignments.map(cell => [key(cell), cell]));
        const edits = new Map<string, ScheduleAssignment>();
        for (const cell of workingSol.assignments) {
          if (cell.state === "UNKNOWN" || (project.preview_cutoff_date && cell.date > project.preview_cutoff_date)) continue;
          const before = originals.get(key(cell));
          if (before && (cell.state !== before.state || cell.shift !== before.shift ||
            cell.locked !== before.locked || cell.is_leader !== before.is_leader)) edits.set(key(cell), cell);
        }
        const assignments = next.assignments.map(cell => edits.get(key(cell)) ?? cell);
        const validation = await api.validate(updated.project_id, assignments, next.coordination_items);
        next = { ...next, assignments, validation, status: validation.status };
      }
      setProject(updated);
      setProjects(items => items.map(item => item.project_id === updated.project_id ? { ...item, is_unlocked: true } : item));
      setSelectedSolIdx(index >= 0 ? index : updated.official_schedule ? -1 : 0);
      setWorkingSol(next);
      setWorkingValidation(next?.validation ?? null);
      setUndoStack([]);
      setRedoStack([]);
    } finally { setBusy(false); }
  };

  const handleCreateScenario = async (key: string) => {
    setBusy(true);
    try {
      const created = await api.createFromScenario(key);
      await refreshAll(created.project_id);
      setActiveTab("compare");
      showToast("ok", `已載入範例專案「${created.name}」，可點擊右上角「自動排班」立即計算！`);
    } catch (err) {
      showToast("err", err instanceof Error ? err.message : "建立範例專案失敗");
    } finally {
      setBusy(false);
    }
  };

  const handleSolve = async (input?: ScheduleRequest | null) => {
    if (!project) return;
    setBusy(true);
    try {
      if (input) await persistInput(input);
      const res = await api.solve(project.project_id);
      const updated = await api.getProject(project.project_id);
      setProject(updated);
      setProjects(await api.listProjects());
      if (res.solutions.length > 0) {
        setSelectedSolIdx(0);
        setWorkingSol(res.solutions[0]);
        setWorkingValidation(res.solutions[0].validation);
        setUndoStack([]);
        setRedoStack([]);
      } else {
        setWorkingSol(null);
        setWorkingValidation(null);
      }
      setActiveTab("compare");
      showToast(
        res.solutions.length > 0 ? "ok" : "info",
        `排班完成（耗時 ${res.solve_time_ms} ms），產出 ${res.solutions.length} 套候選方案。`
      );
    } catch (err) {
      showToast("err", err instanceof Error ? err.message : "排班失敗");
    } finally {
      setBusy(false);
    }
  };

  const handleSelectCandidate = (idx: number) => {
    const sols = project?.latest_solve?.solutions ?? [];
    if (!sols[idx]) return;
    setSelectedSolIdx(idx);
    setWorkingSol(sols[idx]);
    setWorkingValidation(sols[idx].validation);
    setUndoStack([]);
    setRedoStack([]);
  };

  const handleEditCell = async (updatedCell: ScheduleAssignment) => {
    if (!project || !workingSol) return;
    setUndoStack((prev) => [...prev.slice(-29), workingSol]);
    setRedoStack([]);

    const nextAssignments = workingSol.assignments.map((a) =>
      a.staff_id === updatedCell.staff_id && a.date === updatedCell.date ? updatedCell : a
    );
    const nextSol: CandidateSolution = { ...workingSol, assignments: nextAssignments };
    setWorkingSol(nextSol);

    // A partial month cannot be independently validated. Revalidate edits on unlock.
    if (locked) return;

    setValidating(true);
    try {
      const report = await api.validate(project.project_id, nextAssignments, nextSol.coordination_items);
      setWorkingValidation(report);
      setWorkingSol({ ...nextSol, validation: report, status: report.status });
    } catch (err) {
      showToast("err", err instanceof Error ? err.message : "即時驗證失敗");
    } finally {
      setValidating(false);
    }
  };

  const handleUndo = () => {
    if (!workingSol || undoStack.length === 0) return;
    const prev = undoStack[undoStack.length - 1];
    setUndoStack((s) => s.slice(0, -1));
    setRedoStack((s) => [...s, workingSol]);
    setWorkingSol(prev);
    setWorkingValidation(prev.validation);
  };

  const handleRedo = () => {
    if (!workingSol || redoStack.length === 0) return;
    const next = redoStack[redoStack.length - 1];
    setRedoStack((s) => s.slice(0, -1));
    setUndoStack((s) => [...s, workingSol]);
    setWorkingSol(next);
    setWorkingValidation(next.validation);
  };

  const handleUpdateRequest = async (nextReq: ScheduleRequest, detail: string) => {
    if (!project) return;
    setBusy(true);
    try {
      const updated = await api.updateProject(project.project_id, nextReq, detail);
      setProject(updated);
      setProjects(await api.listProjects());
      showToast("ok", `已儲存：${detail}`);
    } catch (err) {
      showToast("err", err instanceof Error ? err.message : "儲存失敗");
    } finally {
      setBusy(false);
    }
  };

  const handleCoordinationFeedback = async (feedback: CoordinationFeedback) => {
    if (!project) return;
    setBusy(true);
    try {
      const res = await api.submitFeedback(project.project_id, feedback, true);
      setProject(res.project);
      setProjects(await api.listProjects());
      const sols = res.solve?.solutions ?? [];
      if (sols.length > 0) {
        setSelectedSolIdx(0);
        setWorkingSol(sols[0]);
        setWorkingValidation(sols[0].validation);
        setUndoStack([]);
        setRedoStack([]);
      }
      showToast(
        "ok",
        feedback.decision === "APPROVED"
          ? "已記錄同意並重新計算驗證！"
          : "已排除該建議並重新尋找替代方案！"
      );
    } catch (err) {
      showToast("err", err instanceof Error ? err.message : "回饋寫入失敗");
    } finally {
      setBusy(false);
    }
  };

  const handleConfirmOfficial = async () => {
    if (locked) return openPayment();
    if (!project || !workingSol) return;
    setBusy(true);
    try {
      const confirmed = await api.confirmOfficial(project.project_id, workingSol);
      setProject(confirmed);
      setProjects(await api.listProjects());
      if (confirmed.official_schedule) {
        setWorkingSol(confirmed.official_schedule);
        setWorkingValidation(confirmed.official_schedule.validation);
      }
      showToast("ok", "已通過獨立驗證並正式確認為本月正式班表！");
    } catch (err) {
      if (web && err instanceof ApiError && err.status === 402) openPayment();
      else showToast("err", err instanceof Error ? err.message : "正式確認失敗");
    } finally {
      setBusy(false);
    }
  };

  const handleExportExcel = async () => {
    if (locked) return openPayment();
    if (!project || !workingSol) return;
    setBusy(true);
    try {
      const msg = await api.exportExcel(project.project_id, project.name, workingSol);
      showToast("ok", msg);
    } catch (err) {
      if (web && err instanceof ApiError && err.status === 402) openPayment();
      else showToast("err", err instanceof Error ? err.message : "Excel 匯出失敗");
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteProject = async (pid: string, e: React.MouseEvent) => {
    e.stopPropagation();
    await api.deleteProject(pid);
    const list = await api.listProjects();
    setProjects(list);
    if (project?.project_id === pid) {
      if (list.length > 0) await loadProject(list[0].project_id);
      else {
        setProject(null);
        setWorkingSol(null);
        setWorkingValidation(null);
      }
    }
  };

  const solveRes = project?.latest_solve ?? null;
  const solutions = solveRes?.solutions ?? [];
  const newMonthlyButton = <button className="btn btn-primary monthly-create" disabled={busy || !engineReady}
    onClick={() => navigate(() => { setSidebarOpen(false); setMonthlySetup(true); })}><CalendarPlus size={17} /> 新增月度排班</button>;

  const toastMessage = toast && (
    <div role="status" className={`toast banner ${toast.kind === "ok" ? "banner-ok" : toast.kind === "err" ? "banner-err" : "banner-info"}`}>
      {toast.text}
    </div>
  );

  return (
    <div className={`app-shell${web ? " web-mode" : ""}${sidebarOpen ? " nav-open" : ""}`}>
      {web && sidebarOpen && <button className="web-nav-shade" aria-label="收合專案選單" onClick={() => setSidebarOpen(false)} />}
      {/* Left Sidebar */}
      <aside className="sidebar">
        <div className="sidebar-scroll">
          <div className="brand">
            <div className="brand-badge"><CalendarDays size={23} /></div>
            <div>
              <h1>醫院三班排班系統</h1>
              <p className={engineReady ? "ready" : ""}>{engineReady ? web ? "線上排班引擎就緒" : "本機離線引擎就緒" : "引擎連線中…"}</p>
            </div>
            {web && <button className="web-nav-toggle" aria-label="關閉專案選單" onClick={() => setSidebarOpen(false)}><X size={18} /></button>}
          </div>

          {newMonthlyButton}
          <div className="sidebar-section-title">排班專案 ({projects.length})</div>
          {projects.length === 0 ? (
            <div className="sidebar-empty">
              尚無專案，請從下方載入醫院範例情境開始體驗。
            </div>
          ) : (
            projects.map((p) => (
              <div key={p.project_id} className={`project-item ${project?.project_id === p.project_id ? "active" : ""}`}>
                <button className="project-open" disabled={busy} aria-current={project?.project_id === p.project_id}
                  onClick={() => navigate(() => loadProject(p.project_id))}>
                  <span className="project-item-title">{p.name}</span>
                  <span className="project-item-meta">
                    <span>{p.period_start} ～ {p.period_end}</span>
                    <span>{p.has_official ? "✓ 正式" : `${p.staff_count} 人`}</span>
                  </span>
                </button>
                <button className="project-delete" aria-label={`刪除專案 ${p.name}`} title="刪除專案" disabled={busy}
                  onClick={e => void navigate(() => handleDeleteProject(p.project_id, e))}>
                  <Trash2 size={14} />
                </button>
              </div>
            ))
          )}

          <div className="sidebar-section-title" style={{ marginTop: 18 }}>
            <Sparkles size={11} style={{ verticalAlign: "middle", marginRight: 4 }} />
            快速建立醫院模擬情境
          </div>
          {scenarios.map((sc) => (
            <button
              key={sc.key}
              className="scenario-btn"
              disabled={busy || !engineReady}
              onClick={() => navigate(() => handleCreateScenario(sc.key))}
              title={sc.description}
            >
              <Plus size={13} /> {sc.title}
            </button>
          ))}
        </div>
        {web ? <footer className="web-footer">
          <div><ShieldCheck size={14} /> 可使用代號排班・專屬連結僅您持有</div>
          <button onClick={() => { setSidebarOpen(false); location.hash = "admin"; }}><KeyRound size={13} /> 管理後台</button>
        </footer> : toastMessage}
      </aside>

      {/* Main Content */}
      <div className="main-area">
        <header className="topbar">
          <div className="topbar-title">
            <h2>{web && <button className="web-nav-toggle" aria-label="專案選單" aria-expanded={sidebarOpen} onClick={() => setSidebarOpen(true)}><Menu size={20} /></button>}
              {project ? project.name : "歡迎使用醫院三班共用排班系統"}</h2>
            {project && (
              <div className="topbar-sub">
                <span>
                  區間：{project.request.period_start} ～ {project.request.period_end}
                </span>
                <span>
                  目標班：{project.request.target_shifts.map((s) => SHIFT_LABEL[s]).join("、")}
                </span>
                <span>兩週至少休 {project.request.rules.min_off_days_per_14d} 天 · 最多連上 {project.request.rules.max_consecutive_work_days} 天</span>
                {project.official_schedule && (
                  <span className="badge badge-ok">
                    <Award size={11} /> 已確認正式班表
                  </span>
                )}
              </div>
            )}
          </div>

          {web && project && <div className="web-access">
            {locked && <span className="badge badge-warn">免費預覽前 {previewDays} 天</span>}
            <button className="btn btn-ghost" disabled={!project.access_token} onClick={copyLink}
              title="持有連結即可查看及修改此專案，請妥善保管"><Link2 size={15} /> 複製專屬連結</button>
            {locked && <button className="btn btn-caramel" disabled={busy} onClick={openPayment}>
              <LockKeyholeOpen size={15} /> NT${price} 解鎖整月
            </button>}
          </div>}
          {project && (
            <div className="topbar-actions">
              <button className="btn btn-primary" disabled={busy} onClick={() => handleSolve(draft)}>
                <Play size={14} /> {busy ? "排班運算中..." : "一鍵自動排班"}
              </button>
              <button
                className="btn"
                disabled={busy || (!locked && !workingSol)}
                onClick={handleExportExcel}
              >
                <Download size={14} /> 匯出 Excel
              </button>
              <button
                className="btn btn-ok"
                disabled={
                  busy || (!locked && (Boolean(draft) ||
                  !workingSol ||
                  !workingValidation ||
                  workingValidation.status !== "ADOPTABLE"))
                }
                onClick={handleConfirmOfficial}
                title={locked ? "解鎖後可確認通過驗證的班表" : "僅當獨立規則驗證 0 錯誤且無待協調事項時開放"}
              >
                <CheckCircle2 size={14} /> 確認為正式班表
              </button>
            </div>
          )}
        </header>

        {project && (
          <nav className="tabs-bar" aria-label="排班工作區">
            <button className={`tab-btn ${activeTab === "input" ? "active" : ""}`} disabled={busy} onClick={() => navigate(() => setActiveTab("input"))}>
              <CalendarRange size={14} /> 排班輸入格子
            </button>
            <button className={`tab-btn ${activeTab === "compare" ? "active" : ""}`} disabled={busy} onClick={() => navigate(() => setActiveTab("compare"))}>
              <GitCompare size={14} /> 多方案比較 ({solutions.length})
            </button>
            <button className={`tab-btn ${activeTab === "grid" ? "active" : ""}`} disabled={busy} onClick={() => navigate(() => setActiveTab("grid"))}>
              <CalendarRange size={14} /> 排班結果與微調
            </button>
            <button className={`tab-btn ${activeTab === "coordination" ? "active" : ""}`} disabled={busy} onClick={() => navigate(() => setActiveTab("coordination"))}>
              <ShieldCheck size={14} /> 協調追蹤與統計
              {workingSol && workingSol.coordination_items.length > 0 && (
                <span className="badge badge-warn">{workingSol.coordination_items.length}</span>
              )}
            </button>
            <button className={`tab-btn ${activeTab === "data" ? "active" : ""}`} disabled={busy} onClick={() => navigate(() => setActiveTab("data"))}>
              <Database size={14} /> 人員與匯入中心
            </button>
            <button className={`tab-btn ${activeTab === "rules" ? "active" : ""}`} disabled={busy} onClick={() => navigate(() => setActiveTab("rules"))}>
              <Settings size={14} /> 排班規則與假日
            </button>
          </nav>
        )}

        <main className="content">
          {!project ? (
            <div className="card welcome">
              <BarChart3 size={42} color="var(--primary)" style={{ marginBottom: 12 }} />
              <h2 style={{ margin: "0 0 8px" }}>醫院三班共用排班系統{!web && "（Mac & Windows 離線桌面版）"}</h2>
              <p style={{ color: "var(--text-muted)", marginBottom: 18 }}>
                內建 OR-Tools CP-SAT 限制規劃引擎與獨立規則驗證器。支援兩週至少休四天、最多連五、減少連四/連五、假日休假平均、候補 Leader 最小化，以及跨班協調時的原班規則自動保護。
              </p>
              {newMonthlyButton}
            </div>
          ) : (
            <>
              {activeTab === "input" && <MonthlyInputGrid key={project.project_id}
                request={draft ?? project.request} initiallyEditing={!project.latest_solve}
                busy={busy || monthlySetup} dirty={Boolean(draft)} onChange={setDraft}
                onSave={() => navigate(() => showToast("ok", "已儲存月度排班輸入"))}
                onSaveAndSolve={handleSolve} />}
              {/* Tab 1: Multi-Solution Comparison */}
              {activeTab === "compare" && (
                <div>
                  {solveRes?.diagnosis && (
                    <div className="banner banner-warn">
                      <div style={{ fontWeight: 700, display: "flex", alignItems: "center", gap: 6, marginBottom: 4 }}>
                        <AlertTriangle size={16} /> 缺口與不可行診斷（{solveRes.outcome}）
                      </div>
                      <div>{solveRes.diagnosis.summary}</div>
                      {solveRes.diagnosis.reasons.length > 0 && (
                        <ul style={{ margin: "6px 0 0 18px", padding: 0 }}>
                          {solveRes.diagnosis.reasons.map((r, i) => (
                            <li key={i}>{r}</li>
                          ))}
                        </ul>
                      )}
                    </div>
                  )}

                  {solveRes && solveRes.preflight.issues.length > 0 && (
                    <div className="card">
                      <h3>Stage 0 預檢提醒（{solveRes.preflight.issues.length} 項）</h3>
                      <ul style={{ margin: 0, paddingLeft: 18, fontSize: 13 }}>
                        {solveRes.preflight.issues.slice(0, 8).map((iss, idx) => (
                          <li key={idx} style={{ color: iss.severity === "ERROR" ? "var(--err)" : "var(--warn)" }}>
                            {iss.message}
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}

                  {solutions.length === 0 ? (
                    <div className="card" style={{ textAlign: "center", padding: 36 }}>
                      <p style={{ color: "var(--text-muted)" }}>
                        尚未產生候選班表。請點擊右上角「一鍵自動排班」開始計算！
                      </p>
                    </div>
                  ) : (
                    <>
                      {locked && <div className="preview-ribbon">
                        <CalendarDays size={19} />
                        <span>已完整運算整月，免費預覽前 {previewDays} 天；NT${price} 一次解鎖整月明細與 Excel</span>
                        <button className="btn btn-sm" onClick={openPayment} disabled={busy}>解鎖整月</button>
                      </div>}
                      <div style={{ marginBottom: 10, fontSize: 13, color: "var(--text-muted)" }}>
                        共產出 <strong>{solutions.length}</strong> 套具代表性差異的候選班表（耗時 {solveRes?.solve_time_ms} ms）。選取方案後，按「開啟班表微調」檢視每日安排。
                      </div>
                      <div className="grid-2 candidates">
                        {solutions.map((sol, idx) => {
                          const m = sol.metrics;
                          const isSelected = selectedSolIdx === idx;
                          const badgeCls =
                            sol.status === "ADOPTABLE"
                              ? "badge-ok"
                              : sol.status === "NEEDS_COORDINATION"
                              ? "badge-warn"
                              : "badge-err";
                          return (
                            <div
                              key={sol.solution_id}
                              className={`cand-card ${isSelected ? "selected" : ""}`}
                              onClick={() => handleSelectCandidate(idx)}
                            >
                              <div className="candidate-heading">
                                <button className="candidate-select" aria-pressed={isSelected}
                                  onClick={e => { e.stopPropagation(); handleSelectCandidate(idx); }}>
                                  {sol.strategy_name}
                                </button>
                                {isSelected && <span className="selected-label"><CheckCircle2 size={13} /> 已選取</span>}
                                <span className={`badge ${badgeCls}`}>{STATUS_LABEL[sol.status]}</span>
                              </div>
                              <div style={{ fontSize: 12, color: "var(--text-muted)", marginBottom: 10 }}>
                                {sol.strategy_description}
                              </div>
                              <div className="metric-row">
                                <span>待協調項目（畫假／跨班）</span>
                                <strong>
                                  {m.pending_coordination_count} 項（調假 {m.leave_adjustment_count} / 跨班 {m.cross_shift_support_count}）
                                </strong>
                              </div>
                              <div className="metric-row">
                                <span>候補 Leader 帶班次數</span>
                                <strong style={{ color: m.backup_leader_count > 0 ? "var(--purple)" : "var(--ok)" }}>
                                  {m.backup_leader_count} 次
                                </strong>
                              </div>
                              <div className="metric-row">
                                <span>高壓連班（連五 ／ 連四）</span>
                                <strong>
                                  連五 {m.total_streak5_count} 段（單人上限 {m.max_streak5_per_staff}）／ 連四 {m.total_streak4_count} 段
                                </strong>
                              </div>
                              <div className="metric-row">
                                <span>累計假日休假差距</span>
                                <strong>
                                  差距 {m.holiday_off_spread} 天（{m.holiday_off_min}～{m.holiday_off_max} 天）
                                </strong>
                              </div>
                              <div className="metric-row" style={{ borderBottom: "none" }}>
                                <span>每人排班天數分布</span>
                                <strong>
                                  {m.work_days_min} ～ {m.work_days_max} 班
                                </strong>
                              </div>
                              <div className="candidate-actions">
                                <button
                                  className="btn btn-sm btn-primary"
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    handleSelectCandidate(idx);
                                    setActiveTab("grid");
                                  }}
                                >
                                  開啟班表微調
                                </button>
                                {sol.coordination_items.length > 0 && (
                                  <button
                                    className="btn btn-sm"
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      handleSelectCandidate(idx);
                                      setActiveTab("coordination");
                                    }}
                                  >
                                    處理 {sol.coordination_items.length} 項協調
                                  </button>
                                )}
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    </>
                  )}
                </div>
              )}

              {/* Tab 2: Interactive Grid & Real-time Validation */}
              {activeTab === "grid" && (
                workingSol && workingValidation ? (
                  <ScheduleGrid
                    key={project.project_id}
                    preview={locked ? {
                      days: previewDays, cutoff: project.preview_cutoff_date ?? solveRes?.preview_cutoff_date,
                      price, onUnlock: openPayment, edited: undoStack.length > 0, busy,
                    } : undefined}
                    request={project.request}
                    solution={workingSol}
                    validation={workingValidation}
                    canUndo={undoStack.length > 0}
                    canRedo={redoStack.length > 0}
                    onUndo={handleUndo}
                    onRedo={handleRedo}
                    onEditCell={handleEditCell}
                    validating={validating}
                  />
                ) : (
                  <div className="card" style={{ textAlign: "center", padding: 36 }}>
                    請先執行「一鍵自動排班」產生候選班表。
                  </div>
                )
              )}

              {/* Tab 3: Coordination & Statistics */}
              {activeTab === "coordination" && (
                <CoordinationPanel
                  request={project.request}
                  solution={workingSol}
                  busy={busy}
                  onDecide={handleCoordinationFeedback}
                />
              )}

              {/* Tab 4: Staff, Leaves & AI Import Center */}
              {activeTab === "data" && (
                <DataAndImportTab
                  request={project.request}
                  onUpdateRequest={handleUpdateRequest}
                  onImportPreview={(payload) => api.importPreview(project.project_id, payload)}
                  onImportCommit={async (payload) => {
                    const updated = await api.importCommit(project.project_id, payload);
                    setProject(updated);
                    setProjects(await api.listProjects());
                    showToast("ok", "匯入檢核通過並已寫入專案！");
                  }}
                  busy={busy}
                />
              )}

              {/* Tab 5: Rules & Holiday Calendar */}
              {activeTab === "rules" && (
                <RulesTab
                  key={project.project_id + project.version_num}
                  request={project.request}
                  onSave={handleUpdateRequest}
                  busy={busy}
                />
              )}
            </>
          )}
        </main>
        {monthlySetup && <MonthlySetupModal onClose={() => setMonthlySetup(false)} onCreated={created => {
          selectProject(created);
          setActiveTab("input");
          setMonthlySetup(false);
          setProjects(list => [{
            access_token: created.access_token, is_unlocked: created.is_unlocked,
            project_id: created.project_id, name: created.name, description: created.description,
            updated_at: created.updated_at, period_start: created.request.period_start,
            period_end: created.request.period_end, target_shifts: created.request.target_shifts,
            staff_count: created.request.staff.length, has_official: Boolean(created.official_schedule),
          }, ...list]);
          showToast("ok", "已建立月度排班，可直接輸入角色與班休。");
        }} />}
      </div>
      {web && toastMessage}
      {web && project && paymentOpen && <PaymentModal key={project.project_id} projectId={project.project_id}
        onClose={() => setPaymentOpen(false)} onUnlocked={reloadUnlocked} />}
      {web && adminOpen && <AdminPanelModal
        onClose={() => {
          setAdminOpen(false);
          if (location.hash === "#admin") history.replaceState(null, "", location.pathname + location.search);
        }}
        onApproved={id => {
          if (id === project?.project_id && locked) void reloadUnlocked().catch(() => showToast("err", "已解鎖，請重新開啟專案。"));
        }}
        onSettingsSaved={settings => {
          setConfig(current => current && { ...current, ...settings });
          if (project && locked && settings.preview_days !== previewDays) {
            setBusy(true);
            void api.getProject(project.project_id).then(updated => {
              setProject(updated);
              const next = updated.latest_solve?.solutions[selectedSolIdx] ?? updated.official_schedule ?? null;
              setWorkingSol(next);
              setWorkingValidation(next?.validation ?? null);
              setUndoStack([]);
              setRedoStack([]);
            }).catch(() => showToast("err", "預覽設定已更新，請重新開啟專案。"))
              .finally(() => setBusy(false));
          }
        }} />}
    </div>
  );
}
