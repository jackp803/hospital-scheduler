import React from "react";
import { Check, ShieldCheck, X } from "lucide-react";
import {
  COORD_TYPE_LABEL,
  SHIFT_LABEL,
  type CandidateSolution,
  type CoordinationDecision,
  type CoordinationFeedback,
  type CoordinationItem,
  type ScheduleRequest,
  type ShiftType,
} from "../types";

interface Props {
  request: ScheduleRequest;
  solution: CandidateSolution | null;
  busy: boolean;
  onDecide: (feedback: CoordinationFeedback) => void;
}

export const CoordinationPanel: React.FC<Props> = ({ request, solution, busy, onDecide }) => {
  const items = solution?.coordination_items ?? [];
  const summaries = solution?.validation.staff_summaries ?? [];

  const handleAction = (item: CoordinationItem, decision: CoordinationDecision) => {
    const inferredShift: ShiftType | null = item.proposed_arrangement.includes("EVENING")
      ? "EVENING"
      : item.proposed_arrangement.includes("DAY")
      ? "DAY"
      : item.proposed_arrangement.includes("NIGHT")
      ? "NIGHT"
      : request.target_shifts[0] ?? null;

    onDecide({
      coordination_id: item.coordination_id,
      type: item.type,
      staff_id: item.staff_id,
      date: item.date,
      to_shift: inferredShift,
      decision,
      note: decision === "APPROVED" ? "排班者已確認溝通同意" : "排班者標記拒絕，排除此建議",
    });
  };

  return (
    <div>
      {/* Pending Coordination Cards */}
      <div className="card">
        <h3>
          <ShieldCheck size={17} color="var(--primary)" /> 待確認協調清單（含跨班原班合規保護）
        </h3>
        <div className="banner banner-info" style={{ marginBottom: 12 }}>
          <strong>跨班協調保護原則：</strong>系統在提出任何跨班支援建議時，皆已同步驗證來源班別的
          <strong>人數下限、當班 Leader、經驗配置</strong>，以及當事人的<strong>兩週休四天、最多連五、11 小時班間休息</strong>，
          確保協助缺口班的同時，絕不讓原班違反排班原則。
        </div>

        {items.length === 0 ? (
          <div style={{ color: "var(--text-muted)", fontSize: 13 }}>
            目前選中的方案沒有待協調事項。若本班人力不足，可先於「人員與資料匯入」按需匯入其他班班表後重新排班。
          </div>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            {items.map((ci) => (
              <div
                key={ci.coordination_id}
                className="coordination-item"
              >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                  <div className="coordination-heading">
                    <span className={`badge ${ci.type === "LEAVE_ADJUSTMENT" ? "badge-warn" : "badge-accent"}`}>
                      {COORD_TYPE_LABEL[ci.type]}
                    </span>
                    <strong>
                      {ci.date} · {ci.staff_name} ({ci.staff_id})
                    </strong>
                    <span style={{ fontSize: 12, color: "var(--text-muted)" }}>單號：{ci.coordination_id}</span>
                  </div>
                  <div style={{ display: "flex", gap: 6 }}>
                    <button
                      className="btn btn-ok btn-sm"
                      disabled={busy}
                      onClick={() => handleAction(ci, "APPROVED")}
                    >
                      <Check size={13} /> 同意並重排鎖定
                    </button>
                    <button
                      className="btn btn-danger btn-sm"
                      disabled={busy}
                      onClick={() => handleAction(ci, "REJECTED")}
                    >
                      <X size={13} /> 拒絕（換人重算）
                    </button>
                  </div>
                </div>
                <div style={{ marginTop: 8, fontSize: 13 }}>
                  <div>
                    <strong>原因：</strong>
                    {ci.reason}
                  </div>
                  <div>
                    <strong>調整內容：</strong>
                    {ci.original_arrangement} → <strong>{ci.proposed_arrangement}</strong>
                  </div>
                  {ci.side_effects.length > 0 && (
                    <div style={{ color: "var(--primary)", marginTop: 4 }}>
                      <strong>原班保護與連帶影響：</strong>
                      {ci.side_effects.join("；")}
                    </div>
                  )}
                  <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 3 }}>
                    需確認對象：{ci.approvers.join("、")}
                    {ci.related_items.length > 0 && ` ｜ 連動單號：${ci.related_items.join(", ")}`}
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Recorded Feedbacks */}
      {request.coordination_feedbacks.length > 0 && (
        <div className="card">
          <h3>已登錄之協調回饋紀錄（{request.coordination_feedbacks.length} 筆）</h3>
          <table className="data-table">
            <thead>
              <tr>
                <th>單號</th>
                <th>類型</th>
                <th>日期</th>
                <th>人員</th>
                <th>決定</th>
                <th>備註</th>
              </tr>
            </thead>
            <tbody>
              {request.coordination_feedbacks.map((fb) => (
                <tr key={fb.coordination_id}>
                  <td>{fb.coordination_id}</td>
                  <td>{COORD_TYPE_LABEL[fb.type]}</td>
                  <td>{fb.date}</td>
                  <td>{fb.staff_id}</td>
                  <td>
                    <span className={`badge ${fb.decision === "APPROVED" ? "badge-ok" : "badge-err"}`}>
                      {fb.decision === "APPROVED" ? "已同意" : fb.decision === "REJECTED" ? "已拒絕" : fb.decision}
                    </span>
                  </td>
                  <td>{fb.note || "-"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {/* Per-Staff Fairness & Workload Report */}
      <div className="card">
        <h3>人員工作量、連班疲勞與假日公平統計表</h3>
        {summaries.length === 0 ? (
          <div style={{ color: "var(--text-muted)", fontSize: 13 }}>請先執行「自動排班」產生班表後查看統計。</div>
        ) : (
          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th>編號</th>
                  <th>姓名</th>
                  <th>所屬班</th>
                  <th>總班數</th>
                  <th>總休假</th>
                  <th>正式 L</th>
                  <th>候補 L</th>
                  <th>最長連勤</th>
                  <th>連四段數</th>
                  <th>連五段數</th>
                  <th>本期假日休</th>
                  <th>跨期累計假日休</th>
                  <th>跨班支援</th>
                  <th>畫假調整</th>
                </tr>
              </thead>
              <tbody>
                {summaries.map((sm) => (
                  <tr key={sm.staff_id}>
                    <td>{sm.staff_id}</td>
                    <td style={{ fontWeight: 700 }}>{sm.name}</td>
                    <td>{SHIFT_LABEL[sm.home_shift]}</td>
                    <td>{sm.total_work_days}</td>
                    <td>{sm.total_off_days}</td>
                    <td>{sm.formal_leader_count}</td>
                    <td style={{ color: sm.backup_leader_count > 0 ? "var(--purple)" : undefined, fontWeight: sm.backup_leader_count > 0 ? 700 : 400 }}>
                      {sm.backup_leader_count}
                    </td>
                    <td style={{ color: sm.max_consecutive_work > request.rules.max_consecutive_work_days ? "var(--err)" : undefined }}>
                      {sm.max_consecutive_work}
                    </td>
                    <td>{sm.streak4_count}</td>
                    <td style={{ color: sm.streak5_count > 0 ? "var(--warn)" : undefined, fontWeight: sm.streak5_count > 0 ? 700 : 400 }}>
                      {sm.streak5_count}
                    </td>
                    <td>{sm.holiday_off_count}</td>
                    <td style={{ fontWeight: 700 }}>{sm.effective_holiday_off_total}</td>
                    <td>{sm.cross_shift_days}</td>
                    <td>{sm.adjusted_requested_leaves}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
};
