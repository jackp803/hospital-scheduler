"""Independent schedule validator (Stage 3).

Completely decoupled from OR-Tools CP-SAT: recomputes every hard rule,
statutory cycle, streak count, rest gap, experience ratio, and coordination
status directly from the final assignment table.
"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import date, timedelta
from typing import Iterable, Optional

from .models import (
    CellState,
    CoordinationDecision,
    CoordinationItem,
    CoordinationType,
    DailyShiftDemand,
    ExistingAssignment,
    LaborSystem,
    LeaveCategory,
    LeaveLockLevel,
    ScheduleAssignment,
    ScheduleRequest,
    ScheduleStatus,
    ShiftType,
    StaffMember,
    StaffSummary,
    ValidationReport,
    Violation,
    ViolationSeverity,
)


def daterange(start: date, end: date) -> list[date]:
    days = (end - start).days + 1
    return [start + timedelta(days=i) for i in range(days)]


def get_aligned_windows(
    period_start: date,
    period_end: date,
    anchor_date: date,
    window_days: int,
) -> list[tuple[date, date]]:
    """Return all fixed windows [w_start, w_end] of length `window_days` aligned
    to `anchor_date` that intersect [period_start, period_end]."""
    offset = (period_start - anchor_date).days
    first_idx = math.floor(offset / window_days)
    windows: list[tuple[date, date]] = []
    idx = first_idx
    while True:
        w_start = anchor_date + timedelta(days=idx * window_days)
        w_end = w_start + timedelta(days=window_days - 1)
        if w_start > period_end:
            break
        if w_end >= period_start:
            windows.append((w_start, w_end))
        idx += 1
    return windows


def _compute_streaks(
    timeline_dates: list[date],
    work_map: dict[date, bool],
    period_start: date,
    period_end: date,
) -> tuple[int, int, int, list[tuple[date, date, int]]]:
    """Compute exact work runs across timeline_dates.

    Returns:
      - max_consecutive: max run length touching [period_start, period_end]
      - streak4_count: number of COMPLETE runs of exact length 4 touching period
      - streak5_count: number of COMPLETE runs of exact length 5 touching period
      - runs: list of (run_start, run_end, length) touching period
    """
    runs: list[tuple[date, date, int]] = []
    cur_start: Optional[date] = None
    cur_len = 0
    prev_d: Optional[date] = None

    for d in timeline_dates:
        is_work = work_map.get(d, False)
        if is_work:
            if cur_start is None:
                cur_start = d
                cur_len = 1
            else:
                cur_len += 1
        else:
            if cur_start is not None and prev_d is not None:
                runs.append((cur_start, prev_d, cur_len))
                cur_start = None
                cur_len = 0
        prev_d = d

    if cur_start is not None and prev_d is not None:
        runs.append((cur_start, prev_d, cur_len))

    # Filter to runs that overlap [period_start, period_end]
    period_runs = [r for r in runs if r[1] >= period_start and r[0] <= period_end]
    max_consec = max((r[2] for r in period_runs), default=0)
    streak4 = sum(1 for r in period_runs if r[2] == 4)
    streak5 = sum(1 for r in period_runs if r[2] == 5)
    return max_consec, streak4, streak5, period_runs


def resolve_locks(request: ScheduleRequest):
    """Intersect original locks and conditions, preserving any stronger requirement."""
    locks: dict[tuple[str, date], ExistingAssignment] = {}
    conflicts = set()
    entries = [ex for ex in request.existing_assignments if ex.locked]
    for fb in request.coordination_feedbacks:
        if fb.decision in (CoordinationDecision.APPROVED, CoordinationDecision.CONDITIONAL):
            entries.extend(fb.condition_assignments)
    for ex in entries:
        if not request.period_start <= ex.date <= request.period_end:
            continue
        key = (ex.staff_id, ex.date)
        old = locks.get(key)
        if old and (old.state != ex.state or
                    (old.state == CellState.WORK and old.shift != ex.shift) or
                    (old.leave_category and ex.leave_category and old.leave_category != ex.leave_category)):
            conflicts.add(key)
            continue
        locks[key] = ex.model_copy(update={
            "locked": True,
            "is_leader": ex.is_leader or bool(old and old.is_leader),
            "leave_category": ex.leave_category or (old.leave_category if old else None),
        })
    for lv in request.leaves:
        key = (lv.staff_id, lv.date)
        lock = locks.get(key)
        if lock and ((lv.lock_level == LeaveLockLevel.MANDATORY and lock.state == CellState.WORK)
                     or (lock.state == CellState.OFF and lock.leave_category and lock.leave_category != lv.category)):
            conflicts.add(key)
    return locks, conflicts


def validate_schedule(
    request: ScheduleRequest,
    assignments: Iterable[ScheduleAssignment],
    coordination_items: Optional[list[CoordinationItem]] = None,
) -> ValidationReport:
    """Independently verify a schedule against all rules in `request`."""
    coordination_items = coordination_items or []
    violations: list[Violation] = []
    incomplete_checks: list[str] = []

    period_dates = daterange(request.period_start, request.period_end)
    period_date_set = set(period_dates)
    holidays_set = set(request.rules.holidays)

    staff_by_id: dict[str, StaffMember] = {s.staff_id: s for s in request.staff if s.active}
    assignment_list = list(assignments)

    # Index leaves: (staff_id, date) -> LeaveEntry (MANDATORY takes precedence if duplicated)
    leave_map: dict[tuple[str, date], tuple[LeaveLockLevel, LeaveCategory]] = {}
    for lv in request.leaves:
        key = (lv.staff_id, lv.date)
        existing = leave_map.get(key)
        if existing is None or lv.lock_level == LeaveLockLevel.MANDATORY:
            leave_map[key] = (lv.lock_level, lv.category)

    # Index approved coordination feedbacks
    approved_leave_overrides: set[tuple[str, date]] = set()
    approved_cross_shifts: set[tuple[str, date, ShiftType]] = set()
    rejected_pairs: set[tuple[str, date, Optional[ShiftType]]] = set()
    approved_backfills = set()

    for fb in request.coordination_feedbacks:
        if fb.decision in (CoordinationDecision.APPROVED, CoordinationDecision.CONDITIONAL):
            if fb.type.value == "LEAVE_ADJUSTMENT":
                approved_leave_overrides.add((fb.staff_id, fb.date))
            elif fb.type == CoordinationType.CHAIN_SWAP:
                approved_backfills.add((fb.staff_id, fb.date, fb.to_shift))
            elif fb.to_shift is not None:
                approved_cross_shifts.add((fb.staff_id, fb.date, fb.to_shift))
        elif fb.decision == CoordinationDecision.REJECTED:
            rejected_pairs.add((fb.staff_id, fb.date, fb.to_shift))

    locked_map, conflicts = resolve_locks(request)
    for sid, d in sorted(conflicts):
        violations.append(Violation(code="CONFLICTING_LOCKS", severity=ViolationSeverity.ERROR,
            message=f"{sid} 在 {d} 的鎖定指派、必休或協調條件互相衝突。", staff_id=sid, date=d))
    external = {(ex.staff_id, ex.date): ex for ex in request.existing_assignments
                if ex.is_external_shift_baseline and ex.date in period_date_set}
    external_baseline_staff_ids = {sid for sid, _ in external}
    locked_staff_ids = {sid for sid, _ in locked_map}
    # Index pending coordination items by id
    pending_coord_ids: set[str] = {
        c.coordination_id for c in coordination_items if c.decision == CoordinationDecision.PENDING
    }

    # Index assignments per (staff_id, date)
    cell_by_staff_date: dict[tuple[str, date], list[ScheduleAssignment]] = defaultdict(list)
    staff_in_schedule: set[str] = set()
    has_pending_cells = False

    for a in assignment_list:
        if a.staff_id not in staff_by_id:
            violations.append(
                Violation(
                    code="UNKNOWN_STAFF",
                    severity=ViolationSeverity.ERROR,
                    message=f"人員 {a.staff_id} 不在有效人員名單內。",
                    date=a.date,
                    staff_id=a.staff_id,
                )
            )
            continue
        if a.date in period_date_set:
            cell_by_staff_date[(a.staff_id, a.date)].append(a)
            staff_in_schedule.add(a.staff_id)
            if a.is_pending_coordination:
                has_pending_cells = True

    # Determine which staff are participating in this validation scope
    target_shift_set = set(request.target_shifts)
    active_scope_staff: list[StaffMember] = [
        s
        for s in staff_by_id.values()
        if s.home_shift in target_shift_set
        or s.staff_id in staff_in_schedule
        or s.staff_id in locked_staff_ids
        or s.staff_id in external_baseline_staff_ids
    ]

    # Index prior history by (staff_id, date)
    prior_map: dict[tuple[str, date], ExistingAssignment] = {
        (p.staff_id, p.date): p for p in request.prior_history
    }

    # 1. Cell-level integrity, duplicate shift check, leave/lock/qualification checks
    works_by_date_shift: dict[tuple[date, ShiftType], list[ScheduleAssignment]] = defaultdict(list)

    for s in active_scope_staff:
        for d in period_dates:
            key = (s.staff_id, d)
            base = external.get(key)
            if (s.staff_id in external_baseline_staff_ids and s.home_shift not in target_shift_set
                    and key not in locked_map and key not in leave_map
                    and (base is None or base.state in (CellState.UNKNOWN, CellState.UNASSIGNED))):
                msg = f"{s.name} 在 {d} 缺少原班資料，無法確認支援或補位。"
                incomplete_checks.append(msg)
                violations.append(Violation(code="MISSING_EXTERNAL_BASELINE", severity=ViolationSeverity.WARNING,
                    message=msg, date=d, staff_id=s.staff_id))
            cells = cell_by_staff_date.get(key, [])
            if not cells:
                incomplete_checks.append(f"{s.name} 在 {d} 缺少排班資料（視為未知，未計為休假）。")
                violations.append(
                    Violation(
                        code="MISSING_CELL",
                        severity=ViolationSeverity.WARNING,
                        message=f"{s.name} 在 {d} 缺少排班格子（未知狀態）。",
                        date=d,
                        staff_id=s.staff_id,
                    )
                )
                continue

            work_cells = [c for c in cells if c.state == CellState.WORK]
            unknown_cells = [c for c in cells if c.state in (CellState.UNKNOWN, CellState.UNASSIGNED)]

            if any(c.state != CellState.WORK and (c.is_leader or c.is_backup_leader or c.is_pending_coordination)
                   for c in cells):
                violations.append(Violation(code="INVALID_OFF_FLAGS", severity=ViolationSeverity.ERROR,
                    message=f"{s.name} 在 {d} 未出勤，卻有帶班或協調標記。", date=d, staff_id=s.staff_id))
            if len(cells) > 1 and len(work_cells) != len(cells):
                violations.append(Violation(code="CONFLICTING_CELL_STATES", severity=ViolationSeverity.ERROR,
                    message=f"{s.name} 在 {d} 有矛盾或重複的排班格。", date=d, staff_id=s.staff_id))

            if unknown_cells:
                incomplete_checks.append(f"{s.name} 在 {d} 為未知／未排狀態。")
                violations.append(
                    Violation(
                        code="UNKNOWN_CELL",
                        severity=ViolationSeverity.WARNING,
                        message=f"{s.name} 在 {d} 為未知或未排狀態，無法當作休假驗證。",
                        date=d,
                        staff_id=s.staff_id,
                    )
                )

            if len(work_cells) > 1:
                violations.append(
                    Violation(
                        code="MULTIPLE_SHIFTS_SAME_DAY",
                        severity=ViolationSeverity.ERROR,
                        message=f"{s.name} 在 {d} 被安排了 {len(work_cells)} 個班別（規定一天最多一班）。",
                        date=d,
                        staff_id=s.staff_id,
                    )
                )

            # Check locked existing assignments
            locked_ex = locked_map.get((s.staff_id, d))
            if locked_ex is not None:
                if locked_ex.state == CellState.WORK:
                    matched = any(
                        c.state == CellState.WORK
                        and c.shift == locked_ex.shift
                        and (not locked_ex.is_leader or c.is_leader)
                        for c in cells
                    )
                    if not matched:
                        violations.append(
                            Violation(
                                code="LOCKED_ASSIGNMENT_VIOLATED",
                                severity=ViolationSeverity.ERROR,
                                message=f"{s.name} 在 {d} 的已鎖定班別 ({locked_ex.shift.value if locked_ex.shift else ''}) 被更動。",
                                date=d,
                                shift=locked_ex.shift,
                                staff_id=s.staff_id,
                            )
                        )
                elif locked_ex.state == CellState.OFF:
                    if work_cells:
                        violations.append(
                            Violation(
                                code="LOCKED_OFF_VIOLATED",
                                severity=ViolationSeverity.ERROR,
                                message=f"{s.name} 在 {d} 的已鎖定休假被改排上班。",
                                date=d,
                                staff_id=s.staff_id,
                            )
                        )

            # Check leaves & shift qualification
            lv_info = leave_map.get((s.staff_id, d))
            fixed_cat = lv_info[1] if lv_info else (locked_ex.leave_category if locked_ex else None)
            if fixed_cat and any(c.state == CellState.OFF and c.leave_category not in (None, fixed_cat) for c in cells):
                violations.append(Violation(code="LEAVE_CATEGORY_TAMPERED", severity=ViolationSeverity.ERROR,
                    message=f"{s.name} 在 {d} 的固定假別應為 {fixed_cat.value}。", date=d, staff_id=s.staff_id))
            for wc in work_cells:
                if wc.shift is None:
                    violations.append(
                        Violation(
                            code="WORK_WITHOUT_SHIFT",
                            severity=ViolationSeverity.ERROR,
                            message=f"{s.name} 在 {d} 標記為上班但未指定班別。",
                            date=d,
                            staff_id=s.staff_id,
                        )
                    )
                    continue

                works_by_date_shift[(d, wc.shift)].append(wc)

                key = (s.staff_id, d, wc.shift)
                pending = [c for c in coordination_items if wc.is_pending_coordination
                           and c.decision == CoordinationDecision.PENDING and c.staff_id == s.staff_id
                           and c.date == d and c.to_shift in (None, wc.shift)]
                tracked = bool(wc.coordination_id) and any(
                    c.coordination_id == wc.coordination_id for c in pending)
                if wc.is_pending_coordination and not tracked:
                    violations.append(Violation(code="UNTRACKED_COORDINATION", severity=ViolationSeverity.ERROR,
                        message=f"{s.name} 在 {d} 缺少對應的協調單。", date=d, staff_id=s.staff_id))
                baseline = external.get((s.staff_id, d))
                if (baseline and baseline.state == CellState.OFF and wc.shift == s.home_shift
                        and key not in approved_backfills
                        and not (locked_ex and locked_ex.state == CellState.WORK and locked_ex.shift == wc.shift)
                        and not (tracked and any(c.type == CoordinationType.CHAIN_SWAP for c in pending))):
                    violations.append(Violation(code="UNAPPROVED_CHAIN_SWAP", severity=ViolationSeverity.ERROR,
                        message=f"{s.name} 在 {d} 的原班補位未經同意。", date=d, staff_id=s.staff_id))
                expected_backup = wc.is_leader and s.is_backup_leader_for(wc.shift) and not s.is_formal_leader_for(wc.shift)
                if wc.is_backup_leader != expected_backup:
                    violations.append(Violation(code="INVALID_BACKUP_LEADER", severity=ViolationSeverity.ERROR,
                        message=f"{s.name} 在 {d} 的候補帶班標記與資格不符。", date=d, staff_id=s.staff_id))

                # Leave violation checks
                if lv_info is not None:
                    lock_level, _cat = lv_info
                    if lock_level == LeaveLockLevel.MANDATORY:
                        violations.append(
                            Violation(
                                code="MANDATORY_LEAVE_VIOLATED",
                                severity=ViolationSeverity.ERROR,
                                message=f"{s.name} 在 {d} 為必休／長假，不可安排上班。",
                                date=d,
                                shift=wc.shift,
                                staff_id=s.staff_id,
                            )
                        )
                    elif lock_level == LeaveLockLevel.REQUESTED:
                        is_approved = (s.staff_id, d) in approved_leave_overrides
                        is_pending_tracked = tracked and any(
                            c.type == CoordinationType.LEAVE_ADJUSTMENT or
                            (c.to_shift is None and c.type == CoordinationType.CROSS_SHIFT_SUPPORT and wc.shift != s.home_shift)
                            for c in pending
                        )
                        if not is_approved and not is_pending_tracked:
                            violations.append(
                                Violation(
                                    code="UNAPPROVED_LEAVE_OVERRIDE",
                                    severity=ViolationSeverity.ERROR,
                                    message=f"{s.name} 在 {d} 有一般畫假，尚未協調同意不可直接排班。",
                                    date=d,
                                    shift=wc.shift,
                                    staff_id=s.staff_id,
                                )
                            )

                # Shift qualification & cross-shift approval check
                if wc.shift != s.home_shift:
                    if wc.shift not in s.support_shifts:
                        violations.append(
                            Violation(
                                code="UNQUALIFIED_SHIFT",
                                severity=ViolationSeverity.ERROR,
                                message=f"{s.name} 不具備支援 {wc.shift.value} 的資格。",
                                date=d,
                                shift=wc.shift,
                                staff_id=s.staff_id,
                            )
                        )
                    else:
                        is_locked_same = (
                            locked_ex is not None
                            and locked_ex.state == CellState.WORK
                            and locked_ex.shift == wc.shift
                        )
                        is_approved_cross = (s.staff_id, d, wc.shift) in approved_cross_shifts
                        is_pending_tracked = tracked and any(c.type == CoordinationType.CROSS_SHIFT_SUPPORT for c in pending)
                        if not (is_locked_same or is_approved_cross or is_pending_tracked):
                            violations.append(
                                Violation(
                                    code="UNAPPROVED_CROSS_SHIFT",
                                    severity=ViolationSeverity.ERROR,
                                    message=f"{s.name} 跨班支援 {d} {wc.shift.value} 尚未確認同意，也未標記為待協調。",
                                    date=d,
                                    shift=wc.shift,
                                    staff_id=s.staff_id,
                                )
                            )

                # Leader qualification check
                if wc.is_leader and not s.can_lead_shift(wc.shift):
                    violations.append(
                        Violation(
                            code="UNQUALIFIED_LEADER",
                            severity=ViolationSeverity.ERROR,
                            message=f"{s.name} 不具備 {wc.shift.value} 的 Leader 帶班資格。",
                            date=d,
                            shift=wc.shift,
                            staff_id=s.staff_id,
                        )
                    )

                # Rejected feedback check
                if (s.staff_id, d, wc.shift) in rejected_pairs or (s.staff_id, d, None) in rejected_pairs:
                    violations.append(
                        Violation(
                            code="REJECTED_COORDINATION_REUSED",
                            severity=ViolationSeverity.ERROR,
                            message=f"{s.name} 在 {d} 的調整建議已被拒絕，不應重複排入。",
                            date=d,
                            shift=wc.shift,
                            staff_id=s.staff_id,
                        )
                    )

    # 2. Daily shift demand checks (headcount, leader, experience/mentoring)
    # Also auto-infer protective demands for imported external shift baselines that lack explicit demands,
    # guaranteeing cross-shift coordination NEVER violates the source shift's staffing/leader principles.
    demands_by_key: dict[tuple[date, ShiftType], DailyShiftDemand] = {
        (dm.date, dm.shift): dm for dm in request.demands if dm.date in period_date_set
    }
    if not any(sh in target_shift_set for _, sh in demands_by_key):
        violations.append(Violation(code="NO_DEMANDS_IN_PERIOD", severity=ViolationSeverity.ERROR,
            message="排班期間沒有目標班別的人力需求。"))
    else:
        for d in period_dates:
            for sh in target_shift_set:
                if (d, sh) not in demands_by_key:
                    violations.append(Violation(code="MISSING_DEMAND", severity=ViolationSeverity.ERROR,
                        message=f"{d} {sh.value} 缺少需求，停班請明列零人。", date=d, shift=sh))
    if len(demands_by_key) != sum(dm.date in period_date_set for dm in request.demands):
        violations.append(Violation(code="DUPLICATE_DEMAND", severity=ViolationSeverity.ERROR,
            message="同日同班有重複的人力需求。"))
    ext_baseline_groups: dict[tuple[date, ShiftType], list[ExistingAssignment]] = defaultdict(list)
    for ex in request.existing_assignments:
        if ex.is_external_shift_baseline and ex.date in period_date_set and ex.state == CellState.WORK and ex.shift is not None:
            if ex.shift not in target_shift_set:
                ext_baseline_groups[(ex.date, ex.shift)].append(ex)
    for (d, ext_sh), ext_works in ext_baseline_groups.items():
        if (d, ext_sh) not in demands_by_key:
            base_staff = [staff_by_id[e.staff_id] for e in ext_works if e.staff_id in staff_by_id]
            has_base_leader = any(e.is_leader for e in ext_works) or any(
                st.can_lead_shift(ext_sh) for st in base_staff
            )
            demands_by_key[(d, ext_sh)] = DailyShiftDemand(
                date=d,
                shift=ext_sh,
                min_staff=len(ext_works),
                max_staff=max(len(ext_works) + 2, len(ext_works)),
                require_leader=has_base_leader,
                leader_included_in_count=True,
                min_independent_staff=sum(1 for st in base_staff if st.can_work_independently),
            )

    demands_to_check: list[DailyShiftDemand] = list(demands_by_key.values())
    for dm in demands_to_check:
        # Only check non-target shifts if external baseline data was actually provided for that shift
        if dm.shift not in target_shift_set:
            has_any_for_shift = any(
                ex.shift == dm.shift for ex in request.existing_assignments
            ) or bool(works_by_date_shift.get((dm.date, dm.shift)))
            if not has_any_for_shift:
                continue

        assigned = works_by_date_shift.get((dm.date, dm.shift), [])
        leaders = [c for c in assigned if c.is_leader]
        total_count = len(assigned) if dm.leader_included_in_count else (len(assigned) - len(leaders))

        if total_count < dm.min_staff:
            violations.append(
                Violation(
                    code="UNDERSTAFFED",
                    severity=ViolationSeverity.ERROR,
                    message=f"{dm.date} {dm.shift.value} 僅安排 {total_count} 人，低於最低需求 {dm.min_staff} 人。",
                    date=dm.date,
                    shift=dm.shift,
                )
            )
        if total_count > dm.max_staff:
            violations.append(
                Violation(
                    code="OVERSTAFFED",
                    severity=ViolationSeverity.ERROR,
                    message=f"{dm.date} {dm.shift.value} 安排 {total_count} 人，超過最高上限 {dm.max_staff} 人。",
                    date=dm.date,
                    shift=dm.shift,
                )
            )

        if dm.require_leader or leaders:
            if len(leaders) == 0:
                violations.append(
                    Violation(
                        code="MISSING_LEADER",
                        severity=ViolationSeverity.ERROR,
                        message=f"{dm.date} {dm.shift.value} 缺少合格當班 Leader。",
                        date=dm.date,
                        shift=dm.shift,
                    )
                )
            elif len(leaders) > 1:
                violations.append(
                    Violation(
                        code="MULTIPLE_LEADERS",
                        severity=ViolationSeverity.ERROR,
                        message=f"{dm.date} {dm.shift.value} 指定了 {len(leaders)} 位當班 Leader（應明確指定 1 位）。",
                        date=dm.date,
                        shift=dm.shift,
                    )
                )

        # Experience & mentoring rules
        assigned_staff = [staff_by_id[c.staff_id] for c in assigned if c.staff_id in staff_by_id]
        indep_count = sum(1 for st in assigned_staff if st.can_work_independently)
        junior_count = sum(1 for st in assigned_staff if st.is_junior)
        if dm.leader_can_mentor:
            mentor_count = sum(1 for st in assigned_staff if st.can_mentor)
        else:
            leader_ids = {c.staff_id for c in leaders}
            mentor_count = sum(
                1 for st in assigned_staff if st.can_mentor and st.staff_id not in leader_ids
            )

        if indep_count < dm.min_independent_staff:
            violations.append(
                Violation(
                    code="INSUFFICIENT_INDEPENDENT_STAFF",
                    severity=ViolationSeverity.ERROR,
                    message=(
                        f"{dm.date} {dm.shift.value} 可獨立作業人員僅 {indep_count} 人，"
                        f"低於設定下限 {dm.min_independent_staff} 人。"
                    ),
                    date=dm.date,
                    shift=dm.shift,
                )
            )
        if dm.max_junior_staff is not None and junior_count > dm.max_junior_staff:
            violations.append(
                Violation(
                    code="TOO_MANY_JUNIORS",
                    severity=ViolationSeverity.ERROR,
                    message=(
                        f"{dm.date} {dm.shift.value} 新人數 {junior_count} 人，"
                        f"超過設定上限 {dm.max_junior_staff} 人。"
                    ),
                    date=dm.date,
                    shift=dm.shift,
                )
            )
        if dm.min_mentors_per_junior > 0 and junior_count > 0:
            required_mentors = math.ceil(junior_count * dm.min_mentors_per_junior - 1e-9)
            if mentor_count < required_mentors:
                violations.append(
                    Violation(
                        code="INSUFFICIENT_MENTORS",
                        severity=ViolationSeverity.ERROR,
                        message=(
                            f"{dm.date} {dm.shift.value} 有 {junior_count} 名新人，需至少 {required_mentors} 名"
                            f"可帶教人員（目前僅 {mentor_count} 名）。"
                        ),
                        date=dm.date,
                        shift=dm.shift,
                    )
                )

    # 3. Per-staff checks: 14-day fixed cycle off, statutory leave types, max consecutive, inter-shift rest, workload
    max_consec_limit = request.rules.max_consecutive_work_days
    min_rest_hours = request.rules.min_rest_hours_between_shifts
    shift_defs = request.shift_definitions

    windows_14d = get_aligned_windows(
        request.period_start, request.period_end, request.rules.cycle_anchor_date, 14
    )
    windows_7d = get_aligned_windows(
        request.period_start, request.period_end, request.rules.cycle_anchor_date, 7
    )
    windows_28d = get_aligned_windows(
        request.period_start, request.period_end, request.rules.cycle_anchor_date, 28
    )

    earliest_needed = min(
        request.period_start - timedelta(days=max_consec_limit),
        windows_14d[0][0] if windows_14d else request.period_start,
        windows_28d[0][0]
        if (request.rules.enforce_statutory_leave_types and request.rules.labor_system == LaborSystem.FLEX_4W and windows_28d)
        else request.period_start,
    )

    staff_summaries: list[StaffSummary] = []
    missing_prior_warned = False

    for s in active_scope_staff:
        # Build unified state/shift/category maps across [earliest_needed .. period_end]
        state_map: dict[date, CellState] = {}
        work_shift_map: dict[date, Optional[ShiftType]] = {}
        leave_cat_map: dict[date, Optional[LeaveCategory]] = {}

        # Fill prior history
        d_cur = earliest_needed
        while d_cur < request.period_start:
            p_ex = prior_map.get((s.staff_id, d_cur))
            if p_ex is not None:
                state_map[d_cur] = CellState.UNKNOWN if p_ex.state == CellState.UNASSIGNED else p_ex.state
                work_shift_map[d_cur] = p_ex.shift if p_ex.state == CellState.WORK else None
                leave_cat_map[d_cur] = p_ex.leave_category
            else:
                state_map[d_cur] = CellState.UNKNOWN
                work_shift_map[d_cur] = None
                leave_cat_map[d_cur] = None
            d_cur += timedelta(days=1)

        if CellState.UNKNOWN in state_map.values() and not missing_prior_warned:
            missing_prior_warned = True
            incomplete_checks.append(
                f"{earliest_needed} 起的上期班表不完整，跨月連勤、班間休息或固定週期尚未完整驗證。"
            )
            violations.append(
                Violation(
                    code="MISSING_PRIOR_HISTORY",
                    severity=ViolationSeverity.WARNING,
                    message=f"缺少上期尾端班表，月初跨月連勤、班間休息及固定週期檢查尚未完整驗證。",
                    date=request.period_start,
                )
            )

        # Fill current period
        total_work = 0
        total_off = 0
        formal_leader_cnt = 0
        backup_leader_cnt = 0
        hol_off = 0
        hol_work = 0
        cross_shift_days = 0
        adjusted_req_leaves = 0

        for d in period_dates:
            cells = cell_by_staff_date.get((s.staff_id, d), [])
            work_cells = [c for c in cells if c.state == CellState.WORK]
            off_cells = [c for c in cells if c.state == CellState.OFF]
            if work_cells:
                wc = work_cells[0]
                state_map[d] = CellState.WORK
                work_shift_map[d] = wc.shift
                leave_cat_map[d] = None
                total_work += 1
                if wc.is_leader:
                    if s.is_formal_leader_for(wc.shift) if wc.shift else False:
                        formal_leader_cnt += 1
                    else:
                        backup_leader_cnt += 1
                if d in holidays_set:
                    hol_work += 1
                if wc.shift is not None and wc.shift != s.home_shift:
                    cross_shift_days += 1
                lv = leave_map.get((s.staff_id, d))
                if lv is not None and lv[0] == LeaveLockLevel.REQUESTED:
                    adjusted_req_leaves += 1
            elif off_cells:
                oc = off_cells[0]
                state_map[d] = CellState.OFF
                work_shift_map[d] = None
                lv = leave_map.get((s.staff_id, d))
                lock = locked_map.get((s.staff_id, d))
                leave_cat_map[d] = (lv[1] if lv else None) or (lock.leave_category if lock else None) or oc.leave_category
                total_off += 1
                if d in holidays_set:
                    hol_off += 1
            else:
                state_map[d] = CellState.UNKNOWN
                work_shift_map[d] = None
                leave_cat_map[d] = None

        # 3a. Max consecutive work days + exact streak 4 / streak 5 counts
        timeline = daterange(earliest_needed, request.period_end)
        work_bool_map = {d: (state_map[d] == CellState.WORK) for d in timeline}
        max_consec, streak4, streak5, period_runs = _compute_streaks(
            timeline, work_bool_map, request.period_start, request.period_end
        )
        for r_start, r_end, r_len in period_runs:
            if r_len > max_consec_limit:
                violations.append(
                    Violation(
                        code="MAX_CONSECUTIVE_WORK_EXCEEDED",
                        severity=ViolationSeverity.ERROR,
                        message=(
                            f"{s.name} 從 {r_start} 至 {r_end} 連續上班 {r_len} 天，"
                            f"超過上限 {max_consec_limit} 天。"
                        ),
                        date=r_end,
                        staff_id=s.staff_id,
                    )
                )

        # 3b. Inter-shift minimum rest hours
        check_start = request.period_start - timedelta(days=1)
        d_iter = check_start
        while d_iter < request.period_end:
            d_next = d_iter + timedelta(days=1)
            s1 = work_shift_map.get(d_iter)
            s2 = work_shift_map.get(d_next)
            if (state_map.get(d_iter) == state_map.get(d_next) == CellState.WORK
                    and (s1 not in shift_defs or s2 not in shift_defs)):
                violations.append(Violation(code="MISSING_SHIFT_DEFINITION", severity=ViolationSeverity.ERROR,
                    message=f"{s.name} 在 {d_iter} 至 {d_next} 缺少班別定義，無法驗證休息時間。",
                    date=d_next, staff_id=s.staff_id))
            elif s1 is not None and s2 is not None:
                end1 = shift_defs[s1].end_offset_minutes
                start2 = 1440 + shift_defs[s2].start_offset_minutes
                rest_hours = (start2 - end1) / 60.0
                if rest_hours < min_rest_hours - 1e-6:
                    violations.append(
                        Violation(
                            code="MIN_REST_HOURS_VIOLATED",
                            severity=ViolationSeverity.ERROR,
                            message=(
                                f"{s.name} 在 {d_iter} ({s1.value}) 接 {d_next} ({s2.value}) "
                                f"僅休息 {rest_hours:.1f} 小時，低於規定 {min_rest_hours:.1f} 小時。"
                            ),
                            date=d_next,
                            shift=s2,
                            staff_id=s.staff_id,
                        )
                    )
            d_iter = d_next

        # 3c. Fixed 14-day cycle: at least min_off_days_per_14d total off days
        min_off_14 = request.rules.min_off_days_per_14d
        max_work_14 = 14 - min_off_14
        for w_start, w_end in windows_14d:
            w_dates = daterange(w_start, w_end)
            in_known_range = [d for d in w_dates if d <= request.period_end]
            unknown_in_window = [d for d in in_known_range if state_map.get(d, CellState.UNKNOWN) == CellState.UNKNOWN]
            work_in_window = sum(1 for d in in_known_range if state_map.get(d) == CellState.WORK)
            off_in_window = sum(1 for d in in_known_range if state_map.get(d) == CellState.OFF)
            future_days = sum(1 for d in w_dates if d > request.period_end)

            if work_in_window > max_work_14:
                violations.append(
                    Violation(
                        code="CYCLE_14D_OFF_VIOLATED",
                        severity=ViolationSeverity.ERROR,
                        message=(
                            f"{s.name} 在固定兩週週期 ({w_start}～{w_end}) 已排 {work_in_window} 班，"
                            f"無法達成兩週至少休 {min_off_14} 天。"
                        ),
                        date=w_end if w_end <= request.period_end else request.period_end,
                        staff_id=s.staff_id,
                    )
                )
            elif future_days == 0 and not unknown_in_window and off_in_window < min_off_14:
                violations.append(
                    Violation(
                        code="CYCLE_14D_OFF_VIOLATED",
                        severity=ViolationSeverity.ERROR,
                        message=(
                            f"{s.name} 在固定兩週週期 ({w_start}～{w_end}) 僅休 {off_in_window} 天，"
                            f"低於規定至少 {min_off_14} 天。"
                        ),
                        date=w_end,
                        staff_id=s.staff_id,
                    )
                )
            elif unknown_in_window and w_start < request.period_start:
                msg = f"{s.name} 在固定兩週週期 ({w_start}～{w_end}) 缺少上期資料，休假總數尚未完整驗證。"
                if msg not in incomplete_checks and not missing_prior_warned:
                    incomplete_checks.append(msg)

        # 3d. Optional statutory leave type checks (勞基法第 36 條)
        if request.rules.enforce_statutory_leave_types:
            sys = request.rules.labor_system

            def _check_statutory(wins: list[tuple[date, date]], min_reg: int, min_reg_rest: int, label: str) -> None:
                for w_start, w_end in wins:
                    w_dates = daterange(w_start, min(w_end, request.period_end))
                    remaining = max(0, (w_end - request.period_end).days)
                    remaining += sum(state_map.get(d) == CellState.UNKNOWN for d in w_dates)
                    reg_cnt = sum(1 for d in w_dates if state_map.get(d) == CellState.OFF and leave_cat_map.get(d) == LeaveCategory.REGULAR_OFF)
                    reg_rest_cnt = sum(
                        1
                        for d in w_dates
                        if state_map.get(d) == CellState.OFF
                        and leave_cat_map.get(d) in (LeaveCategory.REGULAR_OFF, LeaveCategory.REST_DAY)
                    )
                    if reg_cnt + remaining < min_reg:
                        violations.append(
                            Violation(
                                code="STATUTORY_REGULAR_OFF_VIOLATED",
                                severity=ViolationSeverity.ERROR,
                                message=f"{s.name} 在{label} ({w_start}～{w_end}) 例假僅 {reg_cnt} 日，低於法定 {min_reg} 日。",
                                date=w_end,
                                staff_id=s.staff_id,
                            )
                        )
                    if reg_rest_cnt + remaining < min_reg_rest:
                        violations.append(
                            Violation(
                                code="STATUTORY_REG_REST_VIOLATED",
                                severity=ViolationSeverity.ERROR,
                                message=(
                                    f"{s.name} 在{label} ({w_start}～{w_end}) 例假＋休息日僅 {reg_rest_cnt} 日，"
                                    f"低於法定 {min_reg_rest} 日（特休不可抵充例假／休息日）。"
                                ),
                                date=w_end,
                                staff_id=s.staff_id,
                            )
                        )

            if sys == LaborSystem.STANDARD:
                _check_statutory(windows_7d, min_reg=1, min_reg_rest=2, label="一般工時七日週期")
            elif sys == LaborSystem.FLEX_2W:
                _check_statutory(windows_7d, min_reg=1, min_reg_rest=1, label="二週彈性七日週期")
                _check_statutory(windows_14d, min_reg=2, min_reg_rest=4, label="二週彈性十四日週期")
            elif sys == LaborSystem.FLEX_4W:
                _check_statutory(windows_14d, min_reg=2, min_reg_rest=2, label="四週彈性十四日週期")
                _check_statutory(windows_28d, min_reg=4, min_reg_rest=8, label="四週彈性二十八日週期")

        # 3e. Individual period shift count limits
        if s.min_shifts_in_period is not None and total_work < s.min_shifts_in_period:
            violations.append(
                Violation(
                    code="BELOW_MIN_PERIOD_SHIFTS",
                    severity=ViolationSeverity.ERROR,
                    message=f"{s.name} 本期僅排 {total_work} 班，低於應排下限 {s.min_shifts_in_period} 班。",
                    staff_id=s.staff_id,
                )
            )
        if s.max_shifts_in_period is not None and total_work > s.max_shifts_in_period:
            violations.append(
                Violation(
                    code="ABOVE_MAX_PERIOD_SHIFTS",
                    severity=ViolationSeverity.ERROR,
                    message=f"{s.name} 本期排 {total_work} 班，超過應排上限 {s.max_shifts_in_period} 班。",
                    staff_id=s.staff_id,
                )
            )

        staff_summaries.append(
            StaffSummary(
                staff_id=s.staff_id,
                name=s.name,
                home_shift=s.home_shift,
                total_work_days=total_work,
                total_off_days=total_off,
                formal_leader_count=formal_leader_cnt,
                backup_leader_count=backup_leader_cnt,
                max_consecutive_work=max_consec,
                streak4_count=streak4,
                streak5_count=streak5,
                holiday_off_count=hol_off,
                holiday_work_count=hol_work,
                effective_holiday_off_total=hol_off + s.prior_holiday_off_count,
                cross_shift_days=cross_shift_days,
                adjusted_requested_leaves=adjusted_req_leaves,
            )
        )

    error_count = sum(1 for v in violations if v.severity == ViolationSeverity.ERROR)
    warning_count = sum(1 for v in violations if v.severity == ViolationSeverity.WARNING)
    passed = error_count == 0

    if error_count > 0:
        status = ScheduleStatus.INCOMPLETE
    elif has_pending_cells or pending_coord_ids:
        status = ScheduleStatus.NEEDS_COORDINATION
    elif incomplete_checks:
        status = ScheduleStatus.INCOMPLETE
    else:
        status = ScheduleStatus.ADOPTABLE

    return ValidationReport(
        passed=passed,
        status=status,
        error_count=error_count,
        warning_count=warning_count,
        violations=violations,
        incomplete_checks=incomplete_checks,
        staff_summaries=staff_summaries,
    )
