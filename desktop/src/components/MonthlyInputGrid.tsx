import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Keyboard, Play, Plus, Save } from "lucide-react";
import type { ScheduleRequest, ShiftType, StaffMember } from "../types";

type Target = { kind: "staff"; id: string } | { kind: "cell"; id: string; date: string };
type Shortcut = 0 | 1 | 2 | 3 | 4;
const shortcuts: Shortcut[] = [1, 2, 3, 4, 0];
const staffActions = ["清除角色", "正式 Leader", "Leader 候補", "可帶教（資深）", "新人（需帶教）"];
const cellActions = ["清除設定", "固定休假／必休", "一般畫假", "固定上班", "固定當班 Leader"];
const idleActions = ["清除", "正式L / 必休", "候補L / 畫假", "帶教 / 上班", "新人 / 當班L"];
const cellLabels = ["", "必休", "畫假", "上班", "當班 L"];
const cellClasses = ["cell-off", "cell-mandatory", "cell-requested", "cell-work", "cell-leader"];
const cellId = (id: string, date: string) => `${id}__${date}`;
const targetId = (t: Target) => t.kind === "staff" ? `staff:${t.id}` : `cell:${cellId(t.id, t.date)}`;
const weekday = (date: string) => "週" + "日一二三四五六"[new Date(date + "T00:00:00Z").getUTCDay()];

function dateRange(start: string, end: string) {
  const dates: string[] = [];
  for (let day = Date.parse(start); day <= Date.parse(end); day += 86400000) {
    dates.push(new Date(day).toISOString().slice(0, 10));
  }
  return dates;
}

function updateRole(s: StaffMember, key: Shortcut, shift: ShiftType): StaffMember {
  const formal = s.formal_leader_shifts.filter(sh => sh !== shift);
  const backup = s.backup_leader_shifts.filter(sh => sh !== shift);
  switch (key) {
    case 1: return { ...s, formal_leader_shifts: s.formal_leader_shifts.includes(shift) ? formal : [...formal, shift], backup_leader_shifts: backup };
    case 2: return { ...s, backup_leader_shifts: s.backup_leader_shifts.includes(shift) ? backup : [...backup, shift], formal_leader_shifts: formal };
    case 3: return { ...s, can_mentor: !s.can_mentor };
    case 4: return { ...s, is_junior: !s.is_junior, can_work_independently: s.is_junior };
    case 0: return { ...s, formal_leader_shifts: formal, backup_leader_shifts: backup, can_mentor: false, is_junior: false, can_work_independently: true };
  }
}

function applyShortcut(req: ScheduleRequest, t: Target, key: Shortcut): ScheduleRequest {
  const shift = req.target_shifts[0];
  if (t.kind === "staff") {
    return { ...req, staff: req.staff.map(s => s.staff_id === t.id ? updateRole(s, key, shift) : s) };
  }
  const other = (a: { staff_id: string; date: string }) => a.staff_id !== t.id || a.date !== t.date;
  const leaves = req.leaves.filter(other);
  const existing_assignments = req.existing_assignments.filter(a => other(a) || !a.locked);
  if (key === 1 || key === 2) {
    leaves.push({ staff_id: t.id, date: t.date, lock_level: key === 1 ? "MANDATORY" : "REQUESTED",
      category: key === 1 ? "LONG_LEAVE" : "REST_DAY" });
  }
  if (key === 3 || key === 4) {
    // A baseline and its replacement cannot both describe this person's day.
    return { ...req, leaves, existing_assignments: [...req.existing_assignments.filter(other), {
      staff_id: t.id, date: t.date, state: "WORK", shift, locked: true, is_leader: key === 4, is_external_shift_baseline: false,
    }] };
  }
  return { ...req, leaves, existing_assignments };
}

function nextStaffId(req: ScheduleRequest, shift: ShiftType) {
  const prefix = shift[0];
  const ids = new Set([
    ...req.staff, ...req.leaves, ...req.prior_history, ...req.existing_assignments, ...req.coordination_feedbacks,
  ].map(item => item.staff_id.toUpperCase()));
  let next = 1;
  for (const id of ids) {
    if (id.startsWith(prefix) && /^\d{1,6}$/.test(id.slice(1))) next = Math.max(next, Number(id.slice(1)) + 1);
  }
  while (ids.has(prefix + String(next).padStart(2, "0"))) next++;
  return prefix + String(next).padStart(2, "0");
}

// The API stores assumed rest as the same uninterrupted OFF / REST_DAY block
// for the whole roster. Never copy a person's imported work or mixed leave.
function sharedPriorRest(req: ScheduleRequest, staffId: string): ScheduleRequest["prior_history"] {
  if (!req.prior_history.length || !req.staff.length) return [];
  const roster = new Set(req.staff.map(s => s.staff_id));
  const byDate = new Map<string, Set<string>>();
  for (const entry of req.prior_history) {
    if (!roster.has(entry.staff_id)) continue;
    if (entry.date >= req.period_start || entry.state !== "OFF" || entry.leave_category !== "REST_DAY" ||
        entry.shift || entry.locked || entry.is_external_shift_baseline || entry.is_leader) return [];
    const group = byDate.get(entry.date) ?? new Set<string>();
    group.add(entry.staff_id);
    byDate.set(entry.date, group);
  }
  const dates = [...byDate.keys()].sort();
  if (!dates.length || dates.some((date, i) => byDate.get(date)!.size !== roster.size ||
      Date.parse(date) !== Date.parse(req.period_start) - (dates.length - i) * 86400000)) return [];
  return dates.map(date => ({
    staff_id: staffId, date, state: "OFF", leave_category: "REST_DAY", shift: null,
    is_leader: false, locked: false, is_external_shift_baseline: false,
  }));
}

interface Props {
  request: ScheduleRequest;
  initiallyEditing: boolean;
  busy: boolean;
  dirty: boolean;
  onChange: (draft: ScheduleRequest) => void;
  onSave: (draft: ScheduleRequest) => void;
  onSaveAndSolve: (draft: ScheduleRequest) => void;
}

export function MonthlyInputGrid({ request, initiallyEditing, busy, dirty, onChange, onSave, onSaveAndSolve }: Props) {
  const [editMode, setEditMode] = useState(initiallyEditing);
  const [hover, setHover] = useState<Target | null>(null);
  const [flash, setFlash] = useState<{ target: string; key: Shortcut } | null>(null);
  const [newName, setNewName] = useState<string | null>(null);
  const draft = useRef(request);
  const target = useRef<Target | null>(null);
  const lastTarget = useRef<Target | null>(null);
  const paint = useRef<{ id: string; key: Shortcut } | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout>>();
  const editing = editMode && !busy;
  const shift = request.target_shifts[0];

  useLayoutEffect(() => { draft.current = request; }, [request]);
  function change(next: ScheduleRequest) {
    draft.current = next;
    onChange(next);
  }
  function aim(next: Target | null) {
    target.current = next;
    if (next) lastTarget.current = next;
    setHover(next);
  }
  function apply(t: Target, key: Shortcut) {
    change(applyShortcut(draft.current, t, key));
    setFlash({ target: targetId(t), key });
    clearTimeout(timer.current);
    timer.current = setTimeout(() => setFlash(null), 240);
  }
  const handler = useRef(apply);
  useLayoutEffect(() => { handler.current = apply; });
  useEffect(() => () => clearTimeout(timer.current), []);
  useEffect(() => {
    if (!editing) return;
    const stop = () => { paint.current = null; };
    function keydown(e: KeyboardEvent) {
      if (e.key === "Escape") { setEditMode(false); aim(null); return; }
      if (!target.current || e.isComposing || e.altKey || e.ctrlKey || e.metaKey ||
          (e.target instanceof Element && e.target.closest("input, textarea, select, [contenteditable=true]"))) return;
      const digit = /^Numpad[0-4]$/.test(e.code) ? e.code.slice(-1) : e.key;
      const clear = digit === "Delete" || digit === "Backspace";
      if (!clear && !/^[0-4]$/.test(digit)) return;
      e.preventDefault();
      if (!e.repeat) handler.current(target.current, clear ? 0 : Number(digit) as Shortcut);
    }
    window.addEventListener("keydown", keydown);
    window.addEventListener("pointerup", stop);
    window.addEventListener("pointercancel", stop);
    window.addEventListener("blur", stop);
    return () => {
      stop();
      window.removeEventListener("keydown", keydown);
      window.removeEventListener("pointerup", stop);
      window.removeEventListener("pointercancel", stop);
      window.removeEventListener("blur", stop);
    };
  }, [editing]);

  const dates = useMemo(() => dateRange(request.period_start, request.period_end), [request.period_start, request.period_end]);
  const staff = request.staff.filter(s => s.active);
  const cells = useMemo(() => {
    const map = new Map<string, Shortcut>();
    for (const a of request.existing_assignments) {
      if (a.locked && a.state === "WORK") map.set(cellId(a.staff_id, a.date), a.is_leader ? 4 : 3);
    }
    for (const l of request.leaves) {
      if (l.lock_level !== "SCHEDULED_OFF") map.set(cellId(l.staff_id, l.date), l.lock_level === "MANDATORY" ? 1 : 2);
    }
    return map;
  }, [request.existing_assignments, request.leaves]);
  const stateOf = (id: string, day: string) => cells.get(cellId(id, day)) ?? 0;
  const currentStaff = staff.find(s => s.staff_id === hover?.id);
  const flashed = (t: Target) => flash?.target === targetId(t);
  const hoveredDay = editing && hover?.kind === "cell" ? hover.date : null;
  const actions = !hover ? idleActions : hover.kind === "staff" ? staffActions : cellActions;
  const targetClass = (t: Target) => [
    editing && hover && targetId(hover) === targetId(t) && "is-hovered",
    flashed(t) && "is-flashed",
  ].filter(Boolean).join(" ");
  function addStaff() {
    const name = newName?.trim();
    if (!name) return;
    const req = draft.current;
    const staffId = nextStaffId(req, shift);
    const prior_history = [...req.prior_history, ...sharedPriorRest(req, staffId)];
    change({ ...req, prior_history, staff: [...req.staff, {
      staff_id: staffId, name, home_shift: shift, support_shifts: [], formal_leader_shifts: [], backup_leader_shifts: [],
      active: true, can_work_independently: true, can_mentor: false, is_junior: false, seniority_years: 0, prior_holiday_off_count: 0,
    }] });
    setNewName(null);
  }

  return <section className="monthly-input">
    <header className="card monthly-input-toolbar">
      <button className="btn edit-toggle" aria-pressed={editMode} disabled={busy} onClick={() => setEditMode(!editMode)}>
        <span className="switch-track" aria-hidden="true" /> 快速編輯
        <span>{editMode ? "開啟 · Esc 結束" : "關閉"}</span>
      </button>
      <span className={dirty ? "badge badge-warn" : "badge badge-ok"} role="status">{dirty ? "有未儲存變更" : "已儲存"}</span>
      <button className="btn save-input" disabled={busy || !dirty} onClick={() => onSave(draft.current)}><Save size={14} /> 儲存變更</button>
      <button className="btn btn-primary" disabled={busy} onClick={() => onSaveAndSolve(draft.current)}><Play size={14} /> 儲存並開始自動排班</button>
    </header>
    {editing && <aside className="card monthly-hotkey-hud"
      onPointerEnter={() => aim(lastTarget.current)} onPointerLeave={() => aim(null)}>
      <div className="hud-target">
        <Keyboard size={16} />
        <strong>{hover && currentStaff ? <>
          {hover.kind === "staff" ? "人員角色" : "日期班休"} · {currentStaff.name}
          {hover.kind === "cell" && ` · ${hover.date.slice(5).replace("-", "/")}（${weekday(hover.date)}）`}
        </> : "指向人名設定角色，指向日期格設定班休"}</strong>
        <span>按數字鍵套用 · 按住滑鼠橫向拖曳可連續填入</span>
      </div>
      <div className="monthly-hotkeys">{shortcuts.map(key => (
        <button key={key} disabled={!hover}
          className={`btn btn-sm btn-ghost ${hover && flashed(hover) && flash?.key === key ? "is-flashed" : ""}`}
          onClick={() => hover && apply(hover, key)}>
          <kbd>{key}</kbd> {actions[key]}
        </button>
      ))}</div>
    </aside>}
    <div className="schedule-scroll" onPointerLeave={() => aim(null)}>
      <table className="schedule-table monthly-input-table">
        <thead onPointerEnter={() => aim(null)}><tr><th className="sticky-col" scope="col">人員／資格</th>
          {dates.map(day => <th scope="col" key={day} className={`${request.rules.holidays.includes(day) ? "holiday-hdr" : ""} ${hoveredDay === day ? "is-column" : ""}`}>
            <button className="day-toggle" disabled={!editing} aria-pressed={request.rules.holidays.includes(day)}
              title={day + " 切換假日"} onClick={() => {
                const req = draft.current;
                const holidays = req.rules.holidays.includes(day) ? req.rules.holidays.filter(d => d !== day) : [...req.rules.holidays, day].sort();
                change({ ...req, rules: { ...req.rules, holidays } });
              }}><strong>{Number(day.slice(-2))}</strong><small>{weekday(day)}</small></button>
          </th>)}</tr></thead>
        <tbody>{staff.map(s => {
          const t: Target = { kind: "staff", id: s.staff_id };
          const formal = s.formal_leader_shifts.includes(shift);
          const backup = s.backup_leader_shifts.includes(shift);
          const states = dates.map(day => stateOf(s.staff_id, day));
          return <tr key={s.staff_id} className={editing && hover?.id === s.staff_id ? "is-row" : ""}>
            <th scope="row" className={`sticky-col ${targetClass(t)}`} onPointerEnter={() => aim(t)}>
              <div className="staff-line">
                <button className="monthly-staff-name" disabled={!editing} onFocus={() => aim(t)}
                  title={`${s.name}（${s.staff_id}）`} onClick={() => apply(t, formal || backup ? 2 : 1)}>{s.name}</button>
                {formal && <span className="badge badge-blue">正式L</span>}
                {backup && <span className="badge badge-purple">候補L</span>}
                {s.can_mentor && <span className="badge badge-ok">帶教</span>}
                {s.is_junior && <span className="badge badge-warn">新人</span>}
              </div>
              <small>必休 {states.filter(v => v === 1).length} · 畫假 {states.filter(v => v === 2).length}</small>
            </th>
            {dates.map((day, i) => {
              const cell: Target = { kind: "cell", id: s.staff_id, date: day };
              const state = states[i];
              const next = (state >= 3 ? 0 : state + 1) as Shortcut;
              return <td key={day} className={hoveredDay === day ? "is-column" : ""} onPointerEnter={e => {
                aim(cell);
                if (editing && (e.buttons & 1) && paint.current?.id === s.staff_id) apply(cell, paint.current.key);
              }}>
                <button className={`cell-btn ${cellClasses[state]} ${targetClass(cell)}`} disabled={!editing}
                  aria-label={`${s.name} ${day} ${cellLabels[state] || "自動排班"}`}
                  onFocus={() => aim(cell)}
                  onPointerDown={e => {
                    if (e.button !== 0) return;
                    aim(cell); paint.current = { id: s.staff_id, key: next }; apply(cell, next);
                  }} onClick={e => { if (e.detail === 0) apply(cell, next); }}>{cellLabels[state] || "·"}</button>
              </td>;
            })}
          </tr>;
        })}</tbody>
        <tfoot onPointerEnter={() => aim(null)}>
          <tr><td className="sticky-col">{newName === null ?
            <button className="btn btn-sm" disabled={!editing} onClick={() => setNewName("")}><Plus size={13} /> 新增人員</button> :
            <form className="inline-staff" onSubmit={e => { e.preventDefault(); addStaff(); }}>
              <input placeholder="輸入姓名" aria-label="新人員姓名" disabled={!editing} autoFocus value={newName} onChange={e => setNewName(e.target.value)} />
              <button className="btn btn-sm" disabled={!editing || !newName.trim()}>新增</button>
              <button type="button" className="btn btn-sm" onClick={() => setNewName(null)}>取消</button>
            </form>}</td><td colSpan={dates.length}/></tr>
          <tr className="daily-summary"><th scope="row" className="sticky-col">當日可用人數<br/><small>可用／最低 · Leader</small></th>
            {dates.map(day => {
              const available = staff.filter(s => s.home_shift === shift && ![1, 2].includes(stateOf(s.staff_id, day)));
              const demand = request.demands.find(d => d.date === day && d.shift === shift);
              const min = demand?.min_staff ?? 0;
              const leader = available.some(s => s.formal_leader_shifts.includes(shift) || s.backup_leader_shifts.includes(shift));
              const short = available.length < min;
              return <td key={day} className={hoveredDay === day ? "is-column" : ""}><span className={`badge ${short ? "badge-err" : available.length <= min + 1 ? "badge-warn" : "badge-ok"}`}>
                {available.length}/{min}</span>
                {demand?.require_leader && <span className={`badge ${leader ? "badge-ok" : "badge-err"}`}>{leader ? "有 L" : "缺 L"}</span>}</td>;
            })}</tr>
        </tfoot>
      </table>
    </div>
  </section>;
}
