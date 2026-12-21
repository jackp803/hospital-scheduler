import { useEffect, useRef, useState, type FormEvent } from "react";
import { CalendarPlus, UsersRound } from "lucide-react";
import { api } from "../api";
import { SHIFT_LABEL, type ProjectRecord, type ShiftType } from "../types";

interface Props {
  onClose: () => void;
  onCreated: (project: ProjectRecord) => void;
}

function nextMonth() {
  const now = new Date();
  const next = new Date(now.getFullYear(), now.getMonth() + 1, 1);
  return `${next.getFullYear()}-${String(next.getMonth() + 1).padStart(2, "0")}`;
}

export function MonthlySetupModal({ onClose, onCreated }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [month, setMonth] = useState(nextMonth);
  const [shift, setShift] = useState<ShiftType>("EVENING");
  const [names, setNames] = useState("");
  const [title, setTitle] = useState("");
  const [minimum, setMinimum] = useState("5");
  const [ideal, setIdeal] = useState("6");
  const [maximum, setMaximum] = useState("7");
  const [priorRest, setPriorRest] = useState(true);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const parsed = names.split(/[\r\n\t,，、]+/).map(name => name.trim()).filter(Boolean);
  const [year, monthNumber] = month.split("-");
  const dayCount = new Date(Number(year), Number(monthNumber), 0).getDate();
  const shiftName = (s: ShiftType) => s === "DAY" ? SHIFT_LABEL[s] : SHIFT_LABEL[s] + "班";
  const placeholder = month && `${year}年${monthNumber}月 ${shiftName(shift)}排班`;

  useEffect(() => {
    const element = dialog.current!;
    element.showModal();
    return () => element.close();
  }, []);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (pending) return;
    if (!parsed.length) return setError("請至少輸入一位人員姓名。");
    if (+minimum > +maximum || (ideal && (+ideal < +minimum || +ideal > +maximum))) {
      return setError("請確認最低人數 ≤ 理想人數 ≤ 最高人數。");
    }
    setPending(true);
    setError("");
    try {
      const project = await api.createMonthlyProject({
        name: title.trim() || placeholder, year_month: month, target_shifts: [shift],
        staff_names: parsed, min_staff: +minimum, ideal_staff: ideal ? +ideal : null,
        max_staff: +maximum, auto_assume_prior_rest: priorRest,
      });
      onCreated(project);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "無法建立月度排班。");
      setPending(false);
    }
  }

  return <dialog ref={dialog} className="modal-box monthly-setup" aria-labelledby="setup-title"
    onCancel={e => { e.preventDefault(); if (!pending) onClose(); }}>
    <form onSubmit={submit}>
      <h2 id="setup-title"><CalendarPlus size={21} /> 新增月度排班</h2>
      <fieldset disabled={pending}>
        <legend>人員名單</legend>
        <div className="setup-roster-bar">
          <span className="badge badge-accent" role="status"><UsersRound size={14} /> 已辨識 {parsed.length} 位人員</span>
          <button type="button" className="btn btn-sm" onClick={() =>
            setNames(Array.from({ length: 10 }, (_, i) => `範例人員 ${String(i + 1).padStart(2, "0")}`).join("\n"))
          }>帶入 10 位範例名單</button>
        </div>
        <textarea aria-label="人員姓名" autoFocus rows={4} value={names}
          placeholder="每行一位，也可貼上以逗號或定位字元分隔的名單" onChange={e => setNames(e.target.value)} />
      </fieldset>
      <fieldset disabled={pending}>
        <legend>月份與班別</legend>
        <div className="setup-period">
          <label className="form-field">排班月份
            <input required type="month" value={month} onChange={e => setMonth(e.target.value)} />
          </label>
          <div className="form-field">
            <span id="setup-shift">班別</span>
            <div className="shift-options" role="radiogroup" aria-labelledby="setup-shift">
              {(["EVENING", "DAY", "NIGHT"] as const).map(s => (
                <label key={s}>
                  <input type="radio" name="shift" value={s} checked={s === shift} onChange={() => setShift(s)} />
                  <span>{shiftName(s)}</span>
                </label>
              ))}
            </div>
          </div>
        </div>
        <small>{month && `共 ${dayCount} 天，週末自動標為假日`}</small>
        <label className="form-field">專案名稱（選填）<input value={title} placeholder={placeholder} onChange={e => setTitle(e.target.value)} /></label>
      </fieldset>
      <fieldset disabled={pending}>
        <legend>每日上班人數</legend>
        <div className="grid-3">
          <label className="form-field">最低人數<input type="number" min="1" required value={minimum} onChange={e => setMinimum(e.target.value)} /></label>
          <label className="form-field">理想人數<input type="number" min="1" value={ideal} onChange={e => setIdeal(e.target.value)} /></label>
          <label className="form-field">最高人數<input type="number" min="1" required value={maximum} onChange={e => setMaximum(e.target.value)} /></label>
        </div>
      </fieldset>
      <label className="prior-rest"><input type="checkbox" checked={priorRest} disabled={pending} onChange={e => setPriorRest(e.target.checked)} />
        無上月班表時，預設上月底已正常休假（供試排使用）</label>
      {error && <p role="alert" className="banner banner-err">{error}</p>}
      <footer className="monthly-setup-actions">
        <button className="btn btn-ghost" type="button" disabled={pending} onClick={onClose}>取消</button>
        <button className="btn btn-primary" disabled={pending}>{pending ? "建立中…" : "建立並開啟當月排班格子"}</button>
      </footer>
    </form>
  </dialog>;
}
