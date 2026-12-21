import React, { useState } from "react";
import { FileUp, Plus, Trash2, UserCheck } from "lucide-react";
import {
  SHIFT_LABEL,
  type ImportPreviewResult,
  type LeaveCategory,
  type LeaveLockLevel,
  type ScheduleRequest,
  type ShiftType,
  type StaffMember,
} from "../types";

interface Props {
  request: ScheduleRequest;
  onUpdateRequest: (next: ScheduleRequest, detail: string) => void;
  onImportPreview: (payload: Record<string, unknown>) => Promise<ImportPreviewResult>;
  onImportCommit: (payload: Record<string, unknown>) => Promise<void>;
  busy: boolean;
}

export const DataAndImportTab: React.FC<Props> = ({
  request,
  onUpdateRequest,
  onImportPreview,
  onImportCommit,
  busy,
}) => {
  const [newStaff, setNewStaff] = useState({
    staff_id: "",
    name: "",
    home_shift: "EVENING" as ShiftType,
    seniority_years: 2,
    is_formal: false,
    is_backup: false,
    can_mentor: false,
    is_junior: false,
  });

  const [newLeave, setNewLeave] = useState({
    staff_id: request.staff[0]?.staff_id ?? "",
    date: request.period_start,
    lock_level: "REQUESTED" as LeaveLockLevel,
    category: "REST_DAY" as LeaveCategory,
    note: "",
  });

  const [importJson, setImportJson] = useState("");
  const [markExternal, setMarkExternal] = useState(false);
  const [preview, setPreview] = useState<ImportPreviewResult | null>(null);
  const [importErr, setImportErr] = useState<string | null>(null);

  const handleAddStaff = () => {
    if (!newStaff.staff_id.trim() || !newStaff.name.trim()) return;
    const item: StaffMember = {
      staff_id: newStaff.staff_id.trim(),
      name: newStaff.name.trim(),
      home_shift: newStaff.home_shift,
      support_shifts: [],
      formal_leader_shifts: newStaff.is_formal ? [newStaff.home_shift] : [],
      backup_leader_shifts: newStaff.is_backup ? [newStaff.home_shift] : [],
      seniority_years: Number(newStaff.seniority_years) || 0,
      can_work_independently: !newStaff.is_junior,
      can_mentor: newStaff.can_mentor,
      is_junior: newStaff.is_junior,
      prior_holiday_off_count: 0,
      active: true,
    };
    onUpdateRequest(
      { ...request, staff: [...request.staff, item] },
      `新增人員 ${item.name} (${item.staff_id})`
    );
    setNewStaff({
      staff_id: "",
      name: "",
      home_shift: request.target_shifts[0] ?? "EVENING",
      seniority_years: 2,
      is_formal: false,
      is_backup: false,
      can_mentor: false,
      is_junior: false,
    });
  };

  const handleToggleLeader = (s: StaffMember, kind: "formal" | "backup") => {
    const sh = s.home_shift;
    const updated = request.staff.map((st) => {
      if (st.staff_id !== s.staff_id) return st;
      if (kind === "formal") {
        const has = st.formal_leader_shifts.includes(sh);
        return {
          ...st,
          formal_leader_shifts: has ? st.formal_leader_shifts.filter((x) => x !== sh) : [...st.formal_leader_shifts, sh],
        };
      } else {
        const has = st.backup_leader_shifts.includes(sh);
        return {
          ...st,
          backup_leader_shifts: has ? st.backup_leader_shifts.filter((x) => x !== sh) : [...st.backup_leader_shifts, sh],
        };
      }
    });
    onUpdateRequest({ ...request, staff: updated }, `更新 ${s.name} Leader 資格`);
  };

  const handleAddLeave = () => {
    if (!newLeave.staff_id || !newLeave.date) return;
    onUpdateRequest(
      { ...request, leaves: [...request.leaves, { ...newLeave, source: "手動登錄" }] },
      `新增休假：${newLeave.staff_id} ${newLeave.date} (${newLeave.lock_level})`
    );
  };

  const handleRunPreview = async () => {
    setImportErr(null);
    setPreview(null);
    try {
      const parsed = JSON.parse(importJson);
      const res = await onImportPreview({ ...parsed, mark_as_external_baseline: markExternal });
      setPreview(res);
    } catch (err) {
      setImportErr(err instanceof Error ? err.message : "JSON 格式解析失敗");
    }
  };

  const handleCommitImport = async () => {
    setImportErr(null);
    try {
      const parsed = JSON.parse(importJson);
      await onImportCommit({ ...parsed, mark_as_external_baseline: markExternal });
      setImportJson("");
      setPreview(null);
    } catch (err) {
      setImportErr(err instanceof Error ? err.message : "匯入寫入失敗");
    }
  };

  const externalCount = request.existing_assignments.filter((e) => e.is_external_shift_baseline).length;

  return (
    <div>
      {/* Staff Roster */}
      <div className="card">
        <h3>
          <UserCheck size={17} color="var(--primary)" /> 人員主檔與資格管理（共 {request.staff.length} 人）
        </h3>
        <div className="table-scroll roster-table">
          <table className="data-table">
            <thead>
              <tr>
                <th>編號</th>
                <th>姓名</th>
                <th>固定班別</th>
                <th>可支援班</th>
                <th>年資</th>
                <th>正式 Leader</th>
                <th>候補 Leader</th>
                <th>可帶教</th>
                <th>新人</th>
                <th>前幾期假日休</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {request.staff.map((s) => (
                <tr key={s.staff_id}>
                  <td>{s.staff_id}</td>
                  <td style={{ fontWeight: 700 }}>{s.name}</td>
                  <td>{SHIFT_LABEL[s.home_shift]}</td>
                  <td>{s.support_shifts.map((x) => SHIFT_LABEL[x]).join("、") || "-"}</td>
                  <td>{s.seniority_years} 年</td>
                  <td>
                    <input
                      type="checkbox"
                      aria-label={`${s.name} 正式 Leader`} checked={s.formal_leader_shifts.includes(s.home_shift)}
                      onChange={() => handleToggleLeader(s, "formal")}
                    />
                  </td>
                  <td>
                    <input
                      type="checkbox"
                      aria-label={`${s.name} 候補 Leader`} checked={s.backup_leader_shifts.includes(s.home_shift)}
                      onChange={() => handleToggleLeader(s, "backup")}
                    />
                  </td>
                  <td>{s.can_mentor ? "是" : "-"}</td>
                  <td>{s.is_junior ? <span className="badge badge-warn">新人</span> : "-"}</td>
                  <td>{s.prior_holiday_off_count}</td>
                  <td>
                    <button
                      className="btn btn-sm btn-ghost remove-item" aria-label={`移除人員 ${s.name}`}
                      onClick={() =>
                        onUpdateRequest(
                          { ...request, staff: request.staff.filter((x) => x.staff_id !== s.staff_id) },
                          `移除人員 ${s.name}`
                        )
                      }
                    >
                      <Trash2 size={12} />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        {/* Add staff quick row */}
        <div className="data-controls">
          <div className="form-field" style={{ margin: 0, width: 95 }}>
            <label>編號</label>
            <input value={newStaff.staff_id} placeholder="E10" onChange={(e) => setNewStaff({ ...newStaff, staff_id: e.target.value })} />
          </div>
          <div className="form-field" style={{ margin: 0, width: 110 }}>
            <label>姓名</label>
            <input value={newStaff.name} placeholder="王小明" onChange={(e) => setNewStaff({ ...newStaff, name: e.target.value })} />
          </div>
          <div className="form-field" style={{ margin: 0, width: 95 }}>
            <label>固定班別</label>
            <select value={newStaff.home_shift} onChange={(e) => setNewStaff({ ...newStaff, home_shift: e.target.value as ShiftType })}>
              <option value="DAY">白班</option>
              <option value="EVENING">小夜</option>
              <option value="NIGHT">大夜</option>
            </select>
          </div>
          <div className="form-field" style={{ margin: 0, width: 70 }}>
            <label>年資</label>
            <input type="number" step="0.5" value={newStaff.seniority_years} onChange={(e) => setNewStaff({ ...newStaff, seniority_years: Number(e.target.value) })} />
          </div>
          <label style={{ fontSize: 12 }}><input type="checkbox" checked={newStaff.is_formal} onChange={(e) => setNewStaff({ ...newStaff, is_formal: e.target.checked })} /> 正式L</label>
          <label style={{ fontSize: 12 }}><input type="checkbox" checked={newStaff.is_backup} onChange={(e) => setNewStaff({ ...newStaff, is_backup: e.target.checked })} /> 候補L</label>
          <label style={{ fontSize: 12 }}><input type="checkbox" checked={newStaff.can_mentor} onChange={(e) => setNewStaff({ ...newStaff, can_mentor: e.target.checked })} /> 帶教</label>
          <label style={{ fontSize: 12 }}><input type="checkbox" checked={newStaff.is_junior} onChange={(e) => setNewStaff({ ...newStaff, is_junior: e.target.checked })} /> 新人</label>
          <button className="btn btn-primary btn-sm" onClick={handleAddStaff}>
            <Plus size={13} /> 新增人員
          </button>
        </div>
      </div>

      {/* Leaves Section */}
      <div className="card">
        <h3>必休（長假）與一般畫假管理（共 {request.leaves.length} 筆）</h3>
        <div className="data-controls leave-controls">
          <div className="form-field" style={{ margin: 0, width: 150 }}>
            <label>人員</label>
            <select value={newLeave.staff_id} onChange={(e) => setNewLeave({ ...newLeave, staff_id: e.target.value })}>
              {request.staff.map((s) => (
                <option key={s.staff_id} value={s.staff_id}>
                  {s.name} ({s.staff_id})
                </option>
              ))}
            </select>
          </div>
          <div className="form-field" style={{ margin: 0 }}>
            <label>日期</label>
            <input type="date" value={newLeave.date} onChange={(e) => setNewLeave({ ...newLeave, date: e.target.value })} />
          </div>
          <div className="form-field" style={{ margin: 0 }}>
            <label>鎖定等級</label>
            <select value={newLeave.lock_level} onChange={(e) => setNewLeave({ ...newLeave, lock_level: e.target.value as LeaveLockLevel })}>
              <option value="MANDATORY">必休（絕不可協調）</option>
              <option value="REQUESTED">一般畫假（無解時可建議協調）</option>
            </select>
          </div>
          <div className="form-field" style={{ margin: 0 }}>
            <label>假別</label>
            <select value={newLeave.category} onChange={(e) => setNewLeave({ ...newLeave, category: e.target.value as LeaveCategory })}>
              <option value="REST_DAY">休息日</option>
              <option value="REGULAR_OFF">例假</option>
              <option value="LONG_LEAVE">長假必休</option>
              <option value="ANNUAL">特休</option>
              <option value="NATIONAL_HOLIDAY">國定假日</option>
            </select>
          </div>
          <button className="btn btn-primary btn-sm" onClick={handleAddLeave}>
            <Plus size={13} /> 新增休假
          </button>
        </div>

        <div className="table-scroll leave-table">
          <table className="data-table">
            <thead>
              <tr>
                <th>人員</th>
                <th>日期</th>
                <th>鎖定等級</th>
                <th>假別</th>
                <th>來源／備註</th>
                <th>刪除</th>
              </tr>
            </thead>
            <tbody>
              {request.leaves.map((lv, idx) => (
                <tr key={`${lv.staff_id}-${lv.date}-${idx}`}>
                  <td>{lv.staff_id}</td>
                  <td>{lv.date}</td>
                  <td>
                    <span className={`badge ${lv.lock_level === "MANDATORY" ? "badge-err" : "badge-warn"}`}>
                      {lv.lock_level === "MANDATORY" ? "必休" : "一般畫假"}
                    </span>
                  </td>
                  <td>{lv.category}</td>
                  <td>{[lv.source, lv.note].filter(Boolean).join(" / ") || "-"}</td>
                  <td>
                    <button
                      className="btn btn-sm btn-ghost remove-item" aria-label={`移除休假 ${lv.staff_id} ${lv.date}`}
                      onClick={() =>
                        onUpdateRequest(
                          { ...request, leaves: request.leaves.filter((_, i) => i !== idx) },
                          `移除休假 ${lv.staff_id} ${lv.date}`
                        )
                      }
                    >
                      <Trash2 size={12} />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {/* AI-converted JSON Import & External Shift On-Demand Import Center */}
      <div className="card">
        <h3>
          <FileUp size={17} color="var(--primary)" /> AI 轉換文件匯入前檢核中心（含他班班表按需匯入）
        </h3>
        <p style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 0 }}>
          目前專案已匯入 <strong>{externalCount}</strong> 筆他班基準班表紀錄。
          可將 AI 轉換好的標準 JSON（包含 <code>staff</code>、<code>leaves</code>、<code>prior_history</code> 或 <code>existing_assignments</code>）貼入下方，先執行「匯入前檢核」確認無衝突後再寫入。
        </p>

        <div className="form-field">
          <textarea
            className="import-json" aria-label="匯入 JSON" rows={6}
            value={importJson}
            onChange={(e) => setImportJson(e.target.value)}
            placeholder='{"leaves": [{"staff_id": "E01", "date": "2026-06-15", "lock_level": "MANDATORY", "category": "LONG_LEAVE", "source": "長假清冊"}]}'
          />
        </div>

        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: 10 }}>
          <label style={{ fontSize: 12, display: "flex", alignItems: "center", gap: 6, cursor: "pointer" }}>
            <input type="checkbox" checked={markExternal} onChange={(e) => setMarkExternal(e.target.checked)} />
            將匯入的 <code>existing_assignments</code> 標記為「他班已排基準班表」（跨班協調時自動保護原班原則）
          </label>
          <div style={{ display: "flex", gap: 8 }}>
            <button className="btn" disabled={busy || !importJson.trim()} onClick={handleRunPreview}>
              1. 執行匯入前檢核
            </button>
            <button
              className="btn btn-primary"
              disabled={busy || !preview || !preview.can_commit}
              onClick={handleCommitImport}
            >
              2. 確認寫入專案
            </button>
          </div>
        </div>

        {importErr && <div className="banner banner-err" style={{ marginTop: 10 }}>{importErr}</div>}

        {preview && (
          <div className={`banner ${preview.can_commit ? "banner-ok" : "banner-err"}`} style={{ marginTop: 10 }}>
            <strong>
              檢核結果：{preview.can_commit ? "通過（可寫入）" : "發現嚴重錯誤（禁止寫入）"} ｜ 錯誤 {preview.error_count} 筆、提醒 {preview.warning_count} 筆
            </strong>
            {preview.messages.length > 0 && (
              <ul style={{ margin: "6px 0 0 18px", padding: 0 }}>
                {preview.messages.map((m, i) => (
                  <li key={i}>
                    [{m.severity}] {m.message}
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </div>
    </div>
  );
};
