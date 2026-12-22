import React, { useState } from "react";
import { Calendar, Save, Sliders } from "lucide-react";
import type { DailyShiftDemand, LaborSystem, ObjectiveWeights, ScheduleRequest } from "../types";
import type { CreateMonthlyProjectPayload } from "../api";

export type PresetMode = NonNullable<CreateMonthlyProjectPayload["preset_mode"]>;

const featureLabels = [
  ["require_leader", "每班必有帶班主管 (Leader)", "確保每班有 1 位主管，正式優先、少用候補"],
  ["avoid_long_streaks", "減少高壓連班（少連四／連五）", "預設最多連五，盡量減少連四、連五的疲勞"],
  ["fair_holidays", "假日休假公平分配", "讓每人週末與國定假日的休假天數盡量平均"],
  ["enable_mentoring", "資深帶新人搭配", "限制單班新人上限，並搭配可帶教人員"],
  ["enable_coordination_search", "缺口自動協調與跨班保護", "缺人時建議調假或借調，同時檢查原班規則"],
  ["enforce_statutory_leave_types", "嚴格法定假別（例假／休息日）", "依勞基法區分例假與休息日，特休不抵充例假"],
] as const;

type FeatureKey = typeof featureLabels[number][0];
type Features = Record<FeatureKey, boolean>;

export function presetFeatures(mode: PresetMode): Features {
  return {
    require_leader: mode === "nursing",
    avoid_long_streaks: true,
    fair_holidays: true,
    enable_mentoring: mode === "nursing",
    enable_coordination_search: true,
    enforce_statutory_leave_types: false,
  };
}

export function FeatureToggles({ values, onChange, disabled, mixed = [] }: {
  values: Features;
  onChange: (key: FeatureKey, enabled: boolean) => void;
  disabled: boolean;
  mixed?: FeatureKey[];
}) {
  return <div className="feature-grid">
    {featureLabels.map(([key, title, hint]) => (
      <label className="feature-choice" key={key}>
        <input type="checkbox" disabled={disabled} checked={values[key]}
          ref={input => { if (input) input.indeterminate = mixed.includes(key); }}
          onChange={event => onChange(key, event.target.checked)} />
        <span><strong>{title}</strong><span>{hint}</span></span>
      </label>
    ))}
  </div>;
}

// Keep these groups in sync with ObjectiveWeights in the engine.
const streakWeights = { streak5_total: 350, streak5_concentration: 450, streak4_total: 80, streak4_concentration: 90 };
const holidayWeights = { holiday_fairness_spread: 220, holiday_fairness_dev: 40 };
const weightLabels = [
  ["backup_leader", "候補 Leader 帶班"],
  ["streak5_total", "連五次數"], ["streak5_concentration", "連五集中在同一人"],
  ["streak4_total", "連四次數"], ["streak4_concentration", "連四集中在同一人"],
  ["holiday_fairness_spread", "假日休假天數差距"], ["holiday_fairness_dev", "假日休假偏離平均"],
] as const;

function weightKeys<T extends Partial<ObjectiveWeights>>(group: T) {
  return Object.keys(group) as (keyof T & keyof ObjectiveWeights)[];
}

function applyWeights(weights: ObjectiveWeights, changes: Partial<Features>): ObjectiveWeights {
  const next = { ...weights };
  if (changes.avoid_long_streaks !== undefined) {
    for (const key of weightKeys(streakWeights)) next[key] = changes.avoid_long_streaks ? streakWeights[key] : 0;
  }
  if (changes.fair_holidays !== undefined) {
    for (const key of weightKeys(holidayWeights)) next[key] = changes.fair_holidays ? holidayWeights[key] : 0;
  }
  if (changes.require_leader && !next.backup_leader) next.backup_leader = 1000;
  return next;
}

interface Props {
  request: ScheduleRequest;
  onSave: (next: ScheduleRequest, detail: string) => void;
  busy: boolean;
}

export const RulesTab: React.FC<Props> = ({ request, onSave, busy }) => {
  const [demands, setDemands] = useState(request.demands);
  const [rules, setRules] = useState(request.rules);
  const [coordination, setCoordination] = useState(request.enable_coordination_search);
  const [newHoliday, setNewHoliday] = useState(request.period_start);
  const isTarget = (d: DailyShiftDemand) => request.target_shifts.includes(d.shift);
  const targets = demands.filter(isTarget);
  const first = targets[0];
  const minStaff = first?.min_staff ?? 5;
  const maxStaff = first?.max_staff ?? 7;
  const idealStaff = first?.ideal_staff ?? "";
  const minIndep = first?.min_independent_staff ?? 0;
  const maxJunior = first?.max_junior_staff ?? "";
  const needsLeader = (d: DailyShiftDemand) => d.require_leader;
  const needsMentor = (d: DailyShiftDemand) => d.min_mentors_per_junior > 0;
  const features: Features = {
    require_leader: targets.length > 0 && targets.every(needsLeader),
    enable_mentoring: targets.length > 0 && targets.every(needsMentor),
    enable_coordination_search: coordination,
    enforce_statutory_leave_types: rules.enforce_statutory_leave_types,
    avoid_long_streaks: weightKeys(streakWeights).some(key => rules.weights[key] > 0),
    fair_holidays: weightKeys(holidayWeights).some(key => rules.weights[key] > 0),
  };
  const mixed: FeatureKey[] = [];
  if (!features.require_leader && targets.some(needsLeader)) mixed.push("require_leader");
  if (!features.enable_mentoring && targets.some(needsMentor)) mixed.push("enable_mentoring");

  function updateTargets(patch: (d: DailyShiftDemand) => Partial<DailyShiftDemand>) {
    setDemands(demands.map(d => isTarget(d) ? { ...d, ...patch(d) } : d));
  }

  function applyFeatures(changes: Partial<Features>) {
    if (changes.enable_coordination_search !== undefined) setCoordination(changes.enable_coordination_search);
    setRules(current => ({
      ...current,
      enforce_statutory_leave_types: changes.enforce_statutory_leave_types ?? current.enforce_statutory_leave_types,
      weights: applyWeights(current.weights, changes),
    }));
    updateTargets(d => ({
      require_leader: changes.require_leader ?? d.require_leader,
      ...(changes.enable_mentoring === undefined ? {} : {
        min_mentors_per_junior: changes.enable_mentoring ? 0.5 : 0,
        max_junior_staff: changes.enable_mentoring ? Math.max(1, Math.floor(d.min_staff / 2)) : null,
      }),
    }));
  }

  const invalidRange = targets.some(d => d.min_staff < 1 || d.min_staff > d.max_staff);
  const handleSaveAll = () => {
    const updatedDemands = demands.map(d => !isTarget(d) || d.ideal_staff == null ? d : {
      ...d, ideal_staff: Math.max(d.min_staff, Math.min(d.max_staff, d.ideal_staff)),
    });
    onSave({ ...request, demands: updatedDemands, rules, enable_coordination_search: coordination },
      "更新排班規則、人數範圍與權重設定");
  };

  return (
    <div>
      <section className="card rule-features">
        <div className="rule-heading">
          <h3><Sliders size={17} /> 排班模式與特製項目開關</h3>
          <div className="preset-actions">
            <button className="btn btn-sm" disabled={busy} onClick={() => applyFeatures(presetFeatures("general"))}>套用一般排班</button>
            <button className="btn btn-sm" disabled={busy} onClick={() => applyFeatures(presetFeatures("nursing"))}>套用護理排班</button>
          </div>
        </div>
        <FeatureToggles values={features} disabled={busy} mixed={mixed}
          onChange={(key, enabled) => applyFeatures({ [key]: enabled })} />
        <p className="rule-note">套用模式後仍可逐項調整。請先儲存規則設定，再重新排班。</p>
      </section>
      <div className="grid-2">
        <div className="card">
          <h3>目標班每日人數與經驗搭配</h3>
          <div className="grid-3">
            <div className="form-field">
              <label>最低人數</label>
              <input type="number" min={1} max={30} value={minStaff} onChange={(e) => updateTargets(() => ({ min_staff: Number(e.target.value) }))} />
            </div>
            <div className="form-field">
              <label>理想人數</label>
              <input type="number" min={1} max={30} value={idealStaff} onChange={(e) => updateTargets(() => ({ ideal_staff: e.target.value === "" ? null : Number(e.target.value) }))} />
            </div>
            <div className="form-field">
              <label>最高人數</label>
              <input type="number" min={1} max={30} value={maxStaff} onChange={(e) => updateTargets(() => ({ max_staff: Number(e.target.value) }))} />
            </div>
          </div>
          <div className="grid-2">
            <div className="form-field">
              <label>每班最低獨立作業人數</label>
              <input type="number" min={0} max={20} value={minIndep} onChange={(e) => updateTargets(() => ({ min_independent_staff: Number(e.target.value) }))} />
            </div>
            <div className="form-field">
              <label>每班最多新人數（留空不限）</label>
              <input type="number" min={0} max={10} value={maxJunior} onChange={(e) => updateTargets(() => ({ max_junior_staff: e.target.value === "" ? null : Number(e.target.value) }))} />
            </div>
          </div>
        </div>

        <div className="card">
          <h3>台灣法規固定週期與連勤休息限制</h3>
          <div className="grid-2">
            <div className="form-field">
              <label>工時制度（勞基法第 36 條）</label>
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
        </div>
      </div>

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

      <details className="advanced-weights">
        <summary>進階權重微調（選填，一般使用者免調整）</summary>
        <p className="rule-note">數值越高，排班時越優先考量這項目標。設為 0 可停用該項權重。</p>
        <div className="grid-3">
          {weightLabels.map(([key, label]) => (
            <label key={key} className="form-field">{label}
              <input type="number" min={0} step={1} value={rules.weights[key]}
                onChange={e => setRules({ ...rules, weights: { ...rules.weights, [key]: Math.max(0, Math.trunc(Number(e.target.value))) } })} />
            </label>
          ))}
        </div>
      </details>
      {invalidRange && <p className="banner banner-err" role="alert">最低人數需至少 1 人，且不得高於最高人數。</p>}
      <div style={{ display: "flex", justifyContent: "flex-end" }}>
        <button className="btn btn-primary" disabled={busy || invalidRange} onClick={handleSaveAll}>
          <Save size={15} /> 儲存規則設定
        </button>
      </div>
    </div>
  );
};
