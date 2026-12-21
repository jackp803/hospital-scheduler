import React, { useState } from "react";
import { Calendar, Save, Sliders } from "lucide-react";
import type { LaborSystem, ScheduleRequest } from "../types";

interface Props {
  request: ScheduleRequest;
  onSave: (next: ScheduleRequest, detail: string) => void;
  busy: boolean;
}

export const RulesTab: React.FC<Props> = ({ request, onSave, busy }) => {
  const firstDemand = request.demands.find((d) => request.target_shifts.includes(d.shift));
  const [minStaff, setMinStaff] = useState(firstDemand?.min_staff ?? 5);
  const [maxStaff, setMaxStaff] = useState(firstDemand?.max_staff ?? 7);
  const [idealStaff, setIdealStaff] = useState<number>(firstDemand?.ideal_staff ?? 6);
  const [minIndep, setMinIndep] = useState(firstDemand?.min_independent_staff ?? 0);
  const [maxJunior, setMaxJunior] = useState<string>(
    firstDemand?.max_junior_staff != null ? String(firstDemand.max_junior_staff) : ""
  );

  const [rules, setRules] = useState(request.rules);
  const [newHoliday, setNewHoliday] = useState(request.period_start);

  const handleSaveAll = () => {
    const updatedDemands = request.demands.map((dm) => {
      if (!request.target_shifts.includes(dm.shift)) return dm;
      const clampedIdeal = Math.max(minStaff, Math.min(maxStaff, idealStaff));
      return {
        ...dm,
        min_staff: minStaff,
        max_staff: maxStaff,
        ideal_staff: clampedIdeal,
        min_independent_staff: minIndep,
        max_junior_staff: maxJunior.trim() === "" ? null : Number(maxJunior),
      };
    });
    onSave({ ...request, demands: updatedDemands, rules }, "更新排班規則、人數範圍與權重設定");
  };

  return (
    <div>
      <div className="grid-2">
        <div className="card">
          <h3>
            <Sliders size={16} color="var(--primary)" /> 目標班每日人數與經驗搭配門檻
          </h3>
          <div className="grid-3">
            <div className="form-field">
              <label>最低人數 (Min)</label>
              <input type="number" min={1} max={30} value={minStaff} onChange={(e) => setMinStaff(Number(e.target.value))} />
            </div>
            <div className="form-field">
              <label>理想人數 (Ideal)</label>
              <input type="number" min={1} max={30} value={idealStaff} onChange={(e) => setIdealStaff(Number(e.target.value))} />
            </div>
            <div className="form-field">
              <label>最高人數 (Max)</label>
              <input type="number" min={1} max={30} value={maxStaff} onChange={(e) => setMaxStaff(Number(e.target.value))} />
            </div>
          </div>
          <div className="grid-2">
            <div className="form-field">
              <label>每班最低獨立作業人數</label>
              <input type="number" min={0} max={20} value={minIndep} onChange={(e) => setMinIndep(Number(e.target.value))} />
            </div>
            <div className="form-field">
              <label>每班最多新人數（留空不限）</label>
              <input type="number" min={0} max={10} value={maxJunior} onChange={(e) => setMaxJunior(e.target.value)} />
            </div>
          </div>
        </div>

        <div className="card">
          <h3>台灣法規固定週期與連勤休息限制</h3>
          <div className="grid-2">
            <div className="form-field">
              <label>院方工時制度（勞基法第 36 條）</label>
              <select
                value={rules.labor_system}
                onChange={(e) => setRules({ ...rules, labor_system: e.target.value as LaborSystem })}
              >
                <option value="STANDARD">一般工時（每 7 日 1 例 + 1 休）</option>
                <option value="FLEX_2W">二週彈性工時（每 14 日至少 4 休）</option>
                <option value="FLEX_4W">四週彈性工時（每 28 日至少 8 休）</option>
              </select>
            </div>
            <div className="form-field">
              <label>固定週期起算日（跨月延續）</label>
              <input
                type="date"
                value={rules.cycle_anchor_date}
                onChange={(e) => setRules({ ...rules, cycle_anchor_date: e.target.value })}
              />
            </div>
          </div>
          <div className="grid-3">
            <div className="form-field">
              <label>兩週最少總休假</label>
              <input
                type="number"
                min={0}
                max={10}
                value={rules.min_off_days_per_14d}
                onChange={(e) => setRules({ ...rules, min_off_days_per_14d: Number(e.target.value) })}
              />
            </div>
            <div className="form-field">
              <label>最多連續上班天數</label>
              <input
                type="number"
                min={1}
                max={12}
                value={rules.max_consecutive_work_days}
                onChange={(e) => setRules({ ...rules, max_consecutive_work_days: Number(e.target.value) })}
              />
            </div>
            <div className="form-field">
              <label>班間最短休息（小時）</label>
              <input
                type="number"
                step="0.5"
                min={0}
                max={24}
                value={rules.min_rest_hours_between_shifts}
                onChange={(e) => setRules({ ...rules, min_rest_hours_between_shifts: Number(e.target.value) })}
              />
            </div>
          </div>
          <label style={{ fontSize: 12, display: "flex", alignItems: "center", gap: 6, cursor: "pointer" }}>
            <input
              type="checkbox"
              checked={rules.enforce_statutory_leave_types}
              onChange={(e) => setRules({ ...rules, enforce_statutory_leave_types: e.target.checked })}
            />
            啟用嚴格假別檢查（特休不可抵充法定例假／休息日）
          </label>
        </div>
      </div>

      {/* Holiday Calendar & Soft Objective Weights */}
      <div className="grid-2">
        <div className="card">
          <h3>
            <Calendar size={16} color="var(--primary)" /> 假日日曆設定（共 {rules.holidays.length} 天）
          </h3>
          <div className="holiday-add">
            <input
              type="date"
              value={newHoliday}
              onChange={(e) => setNewHoliday(e.target.value)}
              aria-label="假日日期"
            />
            <button
              className="btn btn-sm"
              onClick={() => {
                if (newHoliday && !rules.holidays.includes(newHoliday)) {
                  setRules({ ...rules, holidays: [...rules.holidays, newHoliday].sort() });
                }
              }}
            >
              加入假日（如國定假日）
            </button>
          </div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
            {rules.holidays.map((hd) => (
              <button key={hd} className="badge holiday-chip" aria-label={`移除假日 ${hd}`} onClick={() => setRules({ ...rules, holidays: rules.holidays.filter((x) => x !== hd) })}>
                {hd} ×
              </button>
            ))}
          </div>
        </div>

        <div className="card">
          <h3>軟性優化目標權重（數值越高代表越重視）</h3>
          <div className="grid-2">
            <div className="form-field">
              <label>少用候補 Leader 權重</label>
              <input
                type="number"
                value={rules.weights.backup_leader}
                onChange={(e) => setRules({ ...rules, weights: { ...rules.weights, backup_leader: Number(e.target.value) } })}
              />
            </div>
            <div className="form-field">
              <label>減少「連五」懲罰權重</label>
              <input
                type="number"
                value={rules.weights.streak5_total}
                onChange={(e) => setRules({ ...rules, weights: { ...rules.weights, streak5_total: Number(e.target.value) } })}
              />
            </div>
            <div className="form-field">
              <label>減少「連四」懲罰權重</label>
              <input
                type="number"
                value={rules.weights.streak4_total}
                onChange={(e) => setRules({ ...rules, weights: { ...rules.weights, streak4_total: Number(e.target.value) } })}
              />
            </div>
            <div className="form-field">
              <label>假日休假公平權重</label>
              <input
                type="number"
                value={rules.weights.holiday_fairness_spread}
                onChange={(e) =>
                  setRules({ ...rules, weights: { ...rules.weights, holiday_fairness_spread: Number(e.target.value) } })
                }
              />
            </div>
          </div>
        </div>
      </div>

      <div style={{ display: "flex", justifyContent: "flex-end" }}>
        <button className="btn btn-primary" disabled={busy} onClick={handleSaveAll}>
          <Save size={15} /> 儲存規則設定
        </button>
      </div>
    </div>
  );
};
