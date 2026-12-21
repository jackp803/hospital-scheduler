import React, { useMemo, useState } from "react";
import { AlertTriangle, CheckCircle2, Lock, LockKeyholeOpen, RotateCcw, RotateCw, ShieldAlert } from "lucide-react";
import {
  SHIFT_LABEL,
  STATUS_LABEL,
  type CandidateSolution,
  type CellState,
  type ScheduleAssignment,
  type ScheduleRequest,
  type ShiftType,
  type StaffMember,
  type ValidationReport,
} from "../types";

const WEEKDAY_ZH = ["日", "一", "二", "三", "四", "五", "六"];

function getDateList(startStr: string, endStr: string): string[] {
  const out: string[] = [];
  const cur = new Date(`${startStr}T00:00:00`);
  const end = new Date(`${endStr}T00:00:00`);
  while (cur <= end) {
    const y = cur.getFullYear();
    const m = String(cur.getMonth() + 1).padStart(2, "0");
    const d = String(cur.getDate()).padStart(2, "0");
    out.push(`${y}-${m}-${d}`);
    cur.setDate(cur.getDate() + 1);
  }
  return out;
}

interface Props {
  request: ScheduleRequest;
  solution: CandidateSolution;
  validation: ValidationReport;
  canUndo: boolean;
  canRedo: boolean;
  onUndo: () => void;
  onRedo: () => void;
  onEditCell: (updated: ScheduleAssignment) => void;
  validating: boolean;
  preview?: {
    days: number;
    cutoff?: string | null;
    price: number;
    onUnlock: () => void;
    edited: boolean;
    busy: boolean;
  };
}

export const ScheduleGrid: React.FC<Props> = ({
  request,
  solution,
  validation,
  canUndo,
  canRedo,
  onUndo,
  onRedo,
  onEditCell,
  validating,
  preview,
}) => {
  const [editing, setEditing] = useState<{ staff: StaffMember; date: string; cell: ScheduleAssignment } | null>(null);

  const dates = useMemo(() => getDateList(request.period_start, request.period_end), [request.period_start, request.period_end]);
  const holidays = useMemo(() => new Set(request.rules.holidays), [request.rules.holidays]);
  const cutoff = preview?.cutoff ?? dates[(preview?.days ?? dates.length) - 1] ?? request.period_end;
  const firstLocked = dates.findIndex(day => day > cutoff);
  const metrics = solution.metrics;
  const maskedErrors = validation.violations.filter(v => v.severity === "ERROR" &&
    (v.code === "MISSING_CELL" || v.code === "UNKNOWN_CELL") && v.date && v.date > cutoff).length;

  const cellMap = useMemo(() => {
    const m = new Map<string, ScheduleAssignment>();
    for (const a of solution.assignments) {
      m.set(`${a.staff_id}__${a.date}`, a);
    }
    return m;
  }, [solution.assignments]);

  const orderedStaff = useMemo(() => {
    const presentIds = new Set(solution.assignments.map((a) => a.staff_id));
    return request.staff.filter((s) => s.active && presentIds.has(s.staff_id));
  }, [request.staff, solution.assignments]);

  const demandMap = useMemo(() => {
    const m = new Map<string, { min: number; max: number }>();
    for (const dm of request.demands) {
      m.set(`${dm.date}__${dm.shift}`, { min: dm.min_staff, max: dm.max_staff });
    }
    return m;
  }, [request.demands]);

  const openEditor = (staff: StaffMember, d: string) => {
    const existing = cellMap.get(`${staff.staff_id}__${d}`) ?? {
      staff_id: staff.staff_id,
      date: d,
      state: "OFF" as CellState,
      shift: null,
      is_leader: false,
      is_backup_leader: false,
      is_pending_coordination: false,
      locked: false,
    };
    setEditing({ staff, date: d, cell: { ...existing } });
  };

  const renderCell = (staff: StaffMember, d: string) => {
    if (preview && d > cutoff) return (
      <button className="cell-btn cell-locked" onClick={preview.onUnlock} disabled={preview.busy}
        aria-label={`${staff.name} ${d} 尚未解鎖，點擊解鎖整月班表`} title="解鎖後即可查看及微調">
        <Lock size={13} strokeWidth={1.7} />
      </button>
    );
    const a = cellMap.get(`${staff.staff_id}__${d}`);
    if (!a) return <span className="cell-btn cell-off">未知</span>;

    let cls = "cell-btn ";
    let text = "休";
    let sub = "";

    if (a.state === "WORK" && a.shift) {
      const shName = SHIFT_LABEL[a.shift];
      const isCross = a.shift !== staff.home_shift;
      text = isCross ? `支${shName}` : shName;
      if (a.is_leader) {
        cls += a.is_backup_leader ? "cell-backup" : "cell-leader";
        sub = a.is_backup_leader ? "補L" : "L";
      } else {
        cls += "cell-work";
      }
      if (isCross) cls += " cell-cross";
      if (a.is_pending_coordination) {
        cls += " cell-pending";
        sub = sub ? `${sub}·待` : "待協調";
      }
    } else {
      if (a.leave_lock_level === "MANDATORY") {
        cls += "cell-mandatory";
        text = "必休";
      } else if (a.leave_lock_level === "REQUESTED") {
        cls += "cell-requested";
        text = "畫假";
      } else {
        cls += "cell-off";
        text = "休";
      }
    }

    return (
      <button className={cls} onClick={() => openEditor(staff, d)} aria-label={`${staff.name} ${d} ${text} ${sub}${a.locked ? " 已鎖定" : ""}`} title={`${staff.name} · ${d}｜點擊手動微調或鎖定`}>
        <span>
          {text}
          {a.locked && <Lock size={9} style={{ marginLeft: 2, verticalAlign: "middle" }} />}
        </span>
        {sub && <span style={{ fontSize: 10, opacity: 0.9 }}>{sub}</span>}
      </button>
    );
  };

  const statusBadgeClass =
    validation.status === "ADOPTABLE"
      ? "badge-ok"
      : validation.status === "NEEDS_COORDINATION"
      ? "badge-warn"
      : "badge-err";

  return (
    <div className="schedule-results">
      <div className="card" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
          <strong>{solution.strategy_name}</strong>
          {preview ? <span className="badge badge-warn">免費預覽前 {preview.days} 天</span> :
            <span className={`badge ${statusBadgeClass}`}>{STATUS_LABEL[validation.status]}</span>}
          {validating && <span className="badge badge-blue">重新驗證中...</span>}
          <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
            {preview ? "可微調預覽日期，解鎖後會重新驗證整月班表。" :
              "點擊任一格子可手動改班、指定 Leader 或鎖定（修改後立即觸發獨立規則驗證）"}
          </span>
        </div>
        <div style={{ display: "flex", gap: 6 }}>
          <button className="btn btn-sm" disabled={!canUndo} onClick={onUndo}>
            <RotateCcw size={13} /> 復原
          </button>
          <button className="btn btn-sm" disabled={!canRedo} onClick={onRedo}>
            <RotateCw size={13} /> 重做
          </button>
        </div>
      </div>

      {/* Live Independent Validation Panel */}
      {preview ? (
        <div className="preview-ribbon grid-paywall">
          <div>
            <strong>{preview.edited ? "原始方案・整月驗證結果" : "整月排班已完成運算"}</strong>
            <div>{Math.max(0, validation.error_count - maskedErrors)} 違規・候補 Leader {metrics.backup_leader_count} 次・連五 {metrics.total_streak5_count} 段・假日差距 {metrics.holiday_off_spread} 天</div>
          </div>
          <button className="btn btn-caramel" onClick={preview.onUnlock} disabled={preview.busy}>
            <LockKeyholeOpen size={16} /> NT${preview.price} 掃碼立即解鎖{firstLocked < 0 ? " Excel 匯出" : `第 ${firstLocked + 1}～${dates.length} 天`}
          </button>
        </div>
      ) : validation.error_count > 0 ? (
        <div className="banner banner-err">
          <div style={{ fontWeight: 700, display: "flex", alignItems: "center", gap: 6, marginBottom: 4 }}>
            <ShieldAlert size={16} /> 獨立規則驗證未通過（{validation.error_count} 筆硬性違規，禁止確認為正式班表）
          </div>
          <ul style={{ margin: "4px 0 0 18px", padding: 0 }}>
            {validation.violations
              .filter((v) => v.severity === "ERROR")
              .slice(0, 10)
              .map((v, i) => (
                <li key={i}>{v.message}</li>
              ))}
          </ul>
        </div>
      ) : validation.status === "NEEDS_COORDINATION" ? (
        <div className="banner banner-warn">
          <div style={{ fontWeight: 700, display: "flex", alignItems: "center", gap: 6 }}>
            <AlertTriangle size={16} /> 條件式班表（尚有 {solution.coordination_items.length} 項待協調項目，請至「協調追蹤」確認同意後才可轉正）
          </div>
        </div>
      ) : validation.incomplete_checks.length > 0 ? (
        <div className="banner banner-warn">
          <div style={{ fontWeight: 700, display: "flex", alignItems: "center", gap: 6 }}>
            <AlertTriangle size={16} /> 規則無違規，但資料尚未完整驗證：{validation.incomplete_checks[0]}
          </div>
        </div>
      ) : (
        <div className="banner banner-ok">
          <div style={{ fontWeight: 700, display: "flex", alignItems: "center", gap: 6 }}>
            <CheckCircle2 size={16} /> 獨立規則驗證全面通過（人數、Leader、兩週休四天、最多連五、11 小時班間休息、經驗搭配與他班保護皆合規）
          </div>
        </div>
      )}

      {/* Legend */}
      <div className="schedule-legend">
        <span className="badge badge-ok">上班</span>
        <span className="badge badge-blue">正式組長 L</span>
        <span className="badge badge-purple">候補組長 補L</span>
        <span className="badge badge-err">必休／長假</span>
        <span className="badge badge-warn">一般畫假</span>
        <span className="badge cell-pending">待協調</span>
        <span className="badge badge-accent cell-cross">跨班支援</span>
      </div>

      {/* Horizontal Schedule Matrix */}
      <div className="schedule-scroll">
        <table className="schedule-table">
          <thead>
            <tr>
              <th className="sticky-col">人員 / 班別 / 資格</th>
              {dates.map((d) => {
                const dt = new Date(`${d}T00:00:00`);
                const wd = WEEKDAY_ZH[dt.getDay()];
                const isHol = holidays.has(d);
                return (
                  <th key={d} className={isHol ? "holiday-hdr" : ""}>
                    <div>{d.slice(5)}</div>
                    <div style={{ fontSize: 10, fontWeight: 500 }}>({wd})</div>
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {orderedStaff.map((s) => {
              return (
                <tr key={s.staff_id}>
                  <td className="sticky-col">
                    <div style={{ fontWeight: 700 }}>
                      {s.name} <span style={{ fontSize: 11, color: "var(--text-muted)" }}>({s.staff_id})</span>
                    </div>
                    <div className="staff-line">
                      <small>{SHIFT_LABEL[s.home_shift]}</small>
                      {s.formal_leader_shifts.length > 0 && <span className="badge badge-blue">正式L</span>}
                      {s.backup_leader_shifts.length > 0 && <span className="badge badge-purple">候補L</span>}
                      {s.can_mentor && <span className="badge badge-ok">帶教</span>}
                      {s.is_junior && <span className="badge badge-warn">新人</span>}
                    </div>
                  </td>
                  {dates.map((d) => (
                    <td key={d}>{renderCell(s, d)}</td>
                  ))}
                </tr>
              );
            })}

            {/* Daily Headcount Footer per Target Shift */}
            {request.target_shifts.map((sh) => (
              <tr key={`sum-${sh}`} className="daily-summary">
                <td className="sticky-col">
                  {SHIFT_LABEL[sh]}出勤人數
                  <div style={{ fontSize: 10, fontWeight: 500 }}>（已確認＋待協調）</div>
                </td>
                {dates.map((d) => {
                  if (preview && d > cutoff) return <td key={d} className="locked-total" aria-label="解鎖後顯示出勤人數"><Lock size={12} /></td>;
                  const working = orderedStaff
                    .map((s) => cellMap.get(`${s.staff_id}__${d}`))
                    .filter((a): a is ScheduleAssignment => Boolean(a && a.state === "WORK" && a.shift === sh));
                  const confirmed = working.filter((a) => !a.is_pending_coordination).length;
                  const pending = working.length - confirmed;
                  const dm = demandMap.get(`${d}__${sh}`);
                  const under = dm ? working.length < dm.min : false;
                  const over = dm ? working.length > dm.max : false;
                  return (
                    <td
                      key={d}
                      style={{
                        color: under || over ? "var(--err)" : pending > 0 ? "var(--warn)" : "var(--primary)",
                      }}
                    >
                      {pending > 0 ? `${confirmed}+${pending}` : confirmed}
                      {dm && (
                        <div style={{ fontSize: 10, fontWeight: 400, color: "var(--text-muted)" }}>
                          [{dm.min}-{dm.max}]
                        </div>
                      )}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* Quick Cell Edit Modal */}
      {editing && (
        <div className="modal-backdrop" onClick={() => setEditing(null)}>
          <div className="modal-box" role="dialog" aria-modal="true" aria-label="手動編輯班表" onClick={(e) => e.stopPropagation()}>
            <h3 style={{ marginTop: 0 }}>
              手動編輯：{editing.staff.name}（{editing.date}）
            </h3>
            <div className="form-field">
              <label>出勤狀態</label>
              <select
                value={editing.cell.state === "WORK" ? editing.cell.shift ?? editing.staff.home_shift : "OFF"}
                onChange={(e) => {
                  const v = e.target.value;
                  if (v === "OFF") {
                    setEditing({
                      ...editing,
                      cell: {
                        ...editing.cell,
                        state: "OFF",
                        shift: null,
                        is_leader: false,
                        is_backup_leader: false,
                        is_pending_coordination: false,
                      },
                    });
                  } else {
                    const sh = v as ShiftType;
                    setEditing({
                      ...editing,
                      cell: {
                        ...editing.cell,
                        state: "WORK",
                        shift: sh,
                        is_backup_leader:
                          editing.cell.is_leader &&
                          editing.staff.backup_leader_shifts.includes(sh) &&
                          !editing.staff.formal_leader_shifts.includes(sh),
                      },
                    });
                  }
                }}
              >
                <option value="OFF">休假 (OFF)</option>
                <option value="DAY">白班 (DAY)</option>
                <option value="EVENING">小夜班 (EVENING)</option>
                <option value="NIGHT">大夜班 (NIGHT)</option>
              </select>
            </div>

            {editing.cell.state === "WORK" && (
              <label style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 10, cursor: "pointer" }}>
                <input
                  type="checkbox"
                  checked={editing.cell.is_leader}
                  onChange={(e) => {
                    const checked = e.target.checked;
                    const sh = editing.cell.shift ?? editing.staff.home_shift;
                    setEditing({
                      ...editing,
                      cell: {
                        ...editing.cell,
                        is_leader: checked,
                        is_backup_leader:
                          checked &&
                          editing.staff.backup_leader_shifts.includes(sh) &&
                          !editing.staff.formal_leader_shifts.includes(sh),
                      },
                    });
                  }}
                />
                指定為當班 Leader
              </label>
            )}

            <label style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 14, cursor: "pointer" }}>
              <input
                type="checkbox"
                checked={editing.cell.locked}
                onChange={(e) =>
                  setEditing({ ...editing, cell: { ...editing.cell, locked: e.target.checked } })
                }
              />
              鎖定此格（下次重排時保留）
            </label>

            <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
              <button className="btn" onClick={() => setEditing(null)}>
                取消
              </button>
              <button
                className="btn btn-primary"
                onClick={() => {
                  onEditCell(editing.cell);
                  setEditing(null);
                }}
              >
                套用並立即重新驗證
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
