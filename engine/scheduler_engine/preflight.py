"""Stage 0: Pre-flight capacity, conflict, and bottleneck checker."""

from __future__ import annotations

from collections import defaultdict
from datetime import date

from .models import (
    CellState,
    LeaveLockLevel,
    PreflightIssue,
    PreflightReport,
    ScheduleRequest,
    ShiftType,
    ViolationSeverity,
)
from .validator import daterange, get_aligned_windows


def run_preflight(request: ScheduleRequest) -> PreflightReport:
    """Fast deterministic sanity & capacity check before launching CP-SAT."""
    issues: list[PreflightIssue] = []
    tight_dates: list[dict] = []

    period_dates = daterange(request.period_start, request.period_end)
    period_set = set(period_dates)
    active_staff = [s for s in request.staff if s.active]
    staff_by_id = {s.staff_id: s for s in active_staff}

    # Check duplicate staff IDs
    seen_ids: set[str] = set()
    for s in request.staff:
        if s.staff_id in seen_ids:
            issues.append(
                PreflightIssue(
                    code="DUPLICATE_STAFF_ID",
                    severity=ViolationSeverity.ERROR,
                    message=f"人員識別碼 {s.staff_id} ({s.name}) 重複。",
                    staff_id=s.staff_id,
                )
            )
        seen_ids.add(s.staff_id)

    # Index leaves & check unknown staff or direct conflicts with locked work
    leaves_by_key: dict[tuple[str, date], LeaveLockLevel] = {}
    for lv in request.leaves:
        if lv.staff_id not in staff_by_id:
            issues.append(
                PreflightIssue(
                    code="LEAVE_UNKNOWN_STAFF",
                    severity=ViolationSeverity.ERROR,
                    message=f"休假資料中的人員 {lv.staff_id} ({lv.date}) 對應不到有效人員名單。",
                    date=lv.date,
                    staff_id=lv.staff_id,
                )
            )
            continue
        prev = leaves_by_key.get((lv.staff_id, lv.date))
        if prev is None or lv.lock_level == LeaveLockLevel.MANDATORY:
            leaves_by_key[(lv.staff_id, lv.date)] = lv.lock_level

    for ex in request.existing_assignments:
        if ex.staff_id not in staff_by_id:
            issues.append(
                PreflightIssue(
                    code="ASSIGNMENT_UNKNOWN_STAFF",
                    severity=ViolationSeverity.ERROR,
                    message=f"既有班表中的人員 {ex.staff_id} ({ex.date}) 對應不到有效人員名單。",
                    date=ex.date,
                    staff_id=ex.staff_id,
                )
            )
            continue
        if ex.locked and ex.state == CellState.WORK:
            lv = leaves_by_key.get((ex.staff_id, ex.date))
            if lv == LeaveLockLevel.MANDATORY:
                issues.append(
                    PreflightIssue(
                        code="LOCKED_WORK_CONFLICTS_MANDATORY_LEAVE",
                        severity=ViolationSeverity.ERROR,
                        message=f"{staff_by_id[ex.staff_id].name} 在 {ex.date} 同時出現在必休與已鎖定上班中。",
                        date=ex.date,
                        shift=ex.shift,
                        staff_id=ex.staff_id,
                    )
                )

    # Check daily home-shift availability & bottlenecks for each target shift
    target_shifts = set(request.target_shifts)
    demands_by_shift: dict[ShiftType, list] = defaultdict(list)
    for dm in request.demands:
        if dm.date in period_set and dm.shift in target_shifts:
            demands_by_shift[dm.shift].append(dm)

    for shift in request.target_shifts:
        home_staff = [s for s in active_staff if s.home_shift == shift]
        shift_demands = sorted(demands_by_shift.get(shift, []), key=lambda x: x.date)
        if not shift_demands:
            issues.append(
                PreflightIssue(
                    code="NO_DEMAND_DEFINED",
                    severity=ViolationSeverity.WARNING,
                    message=f"目標班別 {shift.value} 在排班區間內未設定任何每日人數需求。",
                    shift=shift,
                )
            )
            continue

        for dm in shift_demands:
            avail_all = [s for s in home_staff if (s.staff_id, dm.date) not in leaves_by_key]
            avail_no_mandatory = [
                s
                for s in home_staff
                if leaves_by_key.get((s.staff_id, dm.date)) != LeaveLockLevel.MANDATORY
            ]
            avail_formal_leaders = [s for s in avail_all if s.is_formal_leader_for(shift)]
            avail_any_leaders = [s for s in avail_all if s.can_lead_shift(shift)]
            avail_indep = [s for s in avail_all if s.can_work_independently]

            slack = len(avail_all) - dm.min_staff
            if slack <= 1 or len(avail_formal_leaders) <= 1:
                tight_dates.append(
                    {
                        "date": dm.date.isoformat(),
                        "shift": shift.value,
                        "min_staff": dm.min_staff,
                        "available_home_staff": len(avail_all),
                        "slack": slack,
                        "available_formal_leaders": len(avail_formal_leaders),
                        "available_any_leaders": len(avail_any_leaders),
                    }
                )

            if len(avail_all) < dm.min_staff:
                req_off_cnt = len(avail_no_mandatory) - len(avail_all)
                issues.append(
                    PreflightIssue(
                        code="DAILY_HOME_STAFF_SHORTAGE",
                        severity=ViolationSeverity.WARNING,
                        message=(
                            f"{dm.date} {shift.value} 最低需 {dm.min_staff} 人，本班保留所有畫假後僅 "
                            f"{len(avail_all)} 人可排（另 {req_off_cnt} 人為一般畫假可列入協調）。"
                        ),
                        date=dm.date,
                        shift=shift,
                    )
                )

            if dm.require_leader and len(avail_any_leaders) == 0:
                issues.append(
                    PreflightIssue(
                        code="DAILY_LEADER_SHORTAGE",
                        severity=ViolationSeverity.WARNING,
                        message=f"{dm.date} {shift.value} 保留畫假後無任何合格 Leader（正式或候補）可排班。",
                        date=dm.date,
                        shift=shift,
                    )
                )
            elif dm.require_leader and len(avail_formal_leaders) == 0:
                issues.append(
                    PreflightIssue(
                        code="DAILY_FORMAL_LEADER_SHORTAGE",
                        severity=ViolationSeverity.WARNING,
                        message=f"{dm.date} {shift.value} 無正式 Leader 可排，將需要使用候補 Leader 或進行協調。",
                        date=dm.date,
                        shift=shift,
                    )
                )

            if len(avail_indep) < dm.min_independent_staff:
                issues.append(
                    PreflightIssue(
                        code="DAILY_INDEPENDENT_SHORTAGE",
                        severity=ViolationSeverity.WARNING,
                        message=(
                            f"{dm.date} {shift.value} 可獨立作業人員僅 {len(avail_indep)} 人，"
                            f"低於最低門檻 {dm.min_independent_staff} 人。"
                        ),
                        date=dm.date,
                        shift=shift,
                    )
                )

        # Whole-period 14-day cycle theoretical capacity check (upper bound)
        windows_14d = get_aligned_windows(
            request.period_start, request.period_end, request.rules.cycle_anchor_date, 14
        )
        max_work_14 = 14 - request.rules.min_off_days_per_14d
        for w_start, w_end in windows_14d:
            if w_start < request.period_start or w_end > request.period_end:
                continue
            w_demands = [dm for dm in shift_demands if w_start <= dm.date <= w_end]
            needed_slots = sum(dm.min_staff for dm in w_demands)
            w_dates = daterange(w_start, w_end)
            max_home_slots = 0
            max_leader_slots = 0
            for s in home_staff:
                avail_days = sum(1 for d in w_dates if (s.staff_id, d) not in leaves_by_key)
                cap = min(max_work_14, avail_days)
                max_home_slots += cap
                if s.can_lead_shift(shift):
                    max_leader_slots += cap

            if max_home_slots < needed_slots:
                issues.append(
                    PreflightIssue(
                        code="CYCLE_CAPACITY_SHORTAGE",
                        severity=ViolationSeverity.WARNING,
                        message=(
                            f"固定兩週週期 ({w_start}～{w_end}) {shift.value} 最低需 {needed_slots} 人次，"
                            f"本班理論上限僅 {max_home_slots} 人次（必有缺口，需調假或跨班支援）。"
                        ),
                        date=w_start,
                        shift=shift,
                    )
                )
            needed_leaders = sum(1 for dm in w_demands if dm.require_leader)
            if max_leader_slots < needed_leaders:
                issues.append(
                    PreflightIssue(
                        code="CYCLE_LEADER_CAPACITY_SHORTAGE",
                        severity=ViolationSeverity.WARNING,
                        message=(
                            f"固定兩週週期 ({w_start}～{w_end}) {shift.value} 需 {needed_leaders} 個帶班班次，"
                            f"本班合格 Leader 理論上限僅 {max_leader_slots} 班次。"
                        ),
                        date=w_start,
                        shift=shift,
                    )
                )

    has_errors = any(i.severity == ViolationSeverity.ERROR for i in issues)
    return PreflightReport(ok=not has_errors, issues=issues, tight_dates=tight_dates)
