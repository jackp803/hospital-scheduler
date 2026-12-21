"""Stage 1 & 2: OR-Tools CP-SAT hospital scheduling engine.

Supports:
- Strict home-shift scheduling preserving all mandatory & requested leaves
- Exact complete streak-4 / streak-5 minimization with per-staff concentration penalties
- Holiday off fairness (with cross-period carryover & long-leave awareness)
- Multi-solution generation (3-5 structurally distinct trade-off candidates)
- Assumption-based conflict diagnosis (MUS) when mathematically infeasible
- Stage 2 coordination search:
  - Scenario A: Home requested-leave adjustment (mandatory leaves remain hard-locked)
  - Scenario B: Cross-shift support & chain-swap backfill (preserving source shift rules)
- Independent post-validation via `validator.validate_schedule`
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Optional

from ortools.sat.python import cp_model

from .models import (
    CandidateMetrics,
    CandidateSolution,
    CellState,
    CoordinationDecision,
    CoordinationItem,
    CoordinationType,
    DailyShiftDemand,
    ExistingAssignment,
    GapDiagnosis,
    LeaveCategory,
    LeaveLockLevel,
    ObjectiveWeights,
    ScheduleAssignment,
    ScheduleRequest,
    ScheduleStatus,
    ShiftType,
    SolveResponse,
    SolverOutcomeStatus,
    StaffMember,
)
from .preflight import run_preflight
from .validator import daterange, get_aligned_windows, validate_schedule


@dataclass(frozen=True)
class _StrategyProfile:
    key: str
    name: str
    description: str
    weights: ObjectiveWeights
    allow_leave_adjustment: bool = False
    allow_cross_shift: bool = False


def _make_stage1_strategies(base: ObjectiveWeights) -> list[_StrategyProfile]:
    return [
        _StrategyProfile(
            key="balanced",
            name="方案 A：綜合均衡（原班優先）",
            description="保留所有畫假與原班人員，平衡候補 Leader、高壓連班與假日休假公平。",
            weights=base,
        ),
        _StrategyProfile(
            key="low_fatigue",
            name="方案 B：低疲勞優先（減少連四／連五）",
            description="大幅降低連續上班四天與五天的段數，並避免連班集中於同一人。",
            weights=base.model_copy(
                update={
                    "streak5_total": base.streak5_total * 4,
                    "streak5_concentration": base.streak5_concentration * 4,
                    "streak4_total": base.streak4_total * 4,
                    "streak4_concentration": base.streak4_concentration * 4,
                }
            ),
        ),
        _StrategyProfile(
            key="holiday_fair",
            name="方案 C：假日休假公平優先",
            description="優先縮小每位人員的假日休假天數差距，並均衡正式 Leader 帶班次數。",
            weights=base.model_copy(
                update={
                    "holiday_fairness_spread": base.holiday_fairness_spread * 5,
                    "holiday_fairness_dev": base.holiday_fairness_dev * 4,
                    "leader_load_spread": base.leader_load_spread * 3,
                }
            ),
        ),
        _StrategyProfile(
            key="workload_ideal",
            name="方案 D：工作量與理想人數優先",
            description="優先均衡每人排班天數並貼近每日理想人力設定。",
            weights=base.model_copy(
                update={
                    "workload_spread": base.workload_spread * 5,
                    "workload_target_dev": base.workload_target_dev * 4,
                    "ideal_staff_dev": base.ideal_staff_dev * 4,
                }
            ),
        ),
    ]


def _forbidden_shift_pairs(request: ScheduleRequest) -> set[tuple[ShiftType, ShiftType]]:
    min_rest = request.rules.min_rest_hours_between_shifts
    defs = request.shift_definitions
    forbidden: set[tuple[ShiftType, ShiftType]] = set()
    for s1, d1 in defs.items():
        for s2, d2 in defs.items():
            rest_hours = ((1440 + d2.start_offset_minutes) - d1.end_offset_minutes) / 60.0
            if rest_hours < min_rest - 1e-6:
                forbidden.add((s1, s2))
    return forbidden


def _build_and_solve_single(
    request: ScheduleRequest,
    strategy: _StrategyProfile,
    previous_work_signatures: list[dict[tuple[str, date, ShiftType], int]],
    time_limit_sec: float,
    min_hamming_distance: int = 0,
) -> tuple[SolverOutcomeStatus, Optional[CandidateSolution], Optional[dict[tuple[str, date, ShiftType], int]]]:
    """Build and solve one CP-SAT instance under the given strategy profile."""
    period_dates = daterange(request.period_start, request.period_end)
    period_set = set(period_dates)
    holidays_in_period = [d for d in period_dates if d in set(request.rules.holidays)]

    active_staff_all = [s for s in request.staff if s.active]
    staff_by_id = {s.staff_id: s for s in active_staff_all}

    target_shifts = list(dict.fromkeys(request.target_shifts))
    target_shift_set = set(target_shifts)

    # External shifts that actually have baseline schedules imported
    external_baseline_by_key: dict[tuple[str, date], ExistingAssignment] = {}
    external_shifts_present: set[ShiftType] = set()
    external_staff_ids: set[str] = set()
    locked_by_key: dict[tuple[str, date], ExistingAssignment] = {}

    for ex in request.existing_assignments:
        if ex.date not in period_set:
            continue
        if ex.locked:
            locked_by_key[(ex.staff_id, ex.date)] = ex
        if ex.is_external_shift_baseline:
            external_baseline_by_key[(ex.staff_id, ex.date)] = ex
            external_staff_ids.add(ex.staff_id)
            if ex.state == CellState.WORK and ex.shift is not None and ex.shift not in target_shift_set:
                external_shifts_present.add(ex.shift)

    # Active shifts in this model
    if strategy.allow_cross_shift:
        active_shifts = list(dict.fromkeys(target_shifts + sorted(external_shifts_present, key=lambda x: x.value)))
    else:
        active_shifts = list(target_shifts)
    active_shift_set = set(active_shifts)

    # Process coordination feedbacks
    approved_leave_overrides: set[tuple[str, date]] = set()
    approved_cross_shifts: set[tuple[str, date, ShiftType]] = set()
    rejected_moves: set[tuple[str, date, Optional[ShiftType]]] = set()

    for fb in request.coordination_feedbacks:
        if fb.decision in (CoordinationDecision.APPROVED, CoordinationDecision.CONDITIONAL):
            if fb.type == CoordinationType.LEAVE_ADJUSTMENT:
                approved_leave_overrides.add((fb.staff_id, fb.date))
            elif fb.to_shift is not None:
                approved_cross_shifts.add((fb.staff_id, fb.date, fb.to_shift))
                active_shift_set.add(fb.to_shift)
            for cond in fb.condition_assignments:
                if cond.date in period_set:
                    locked_by_key[(cond.staff_id, cond.date)] = cond
        elif fb.decision == CoordinationDecision.REJECTED:
            rejected_moves.add((fb.staff_id, fb.date, fb.to_shift))

    # Determine staff in model scope
    approved_cross_staff_ids = {sid for (sid, _d, _sh) in approved_cross_shifts}
    scope_staff: list[StaffMember] = []
    for s in active_staff_all:
        if s.home_shift in target_shift_set:
            scope_staff.append(s)
        elif s.staff_id in approved_cross_staff_ids:
            scope_staff.append(s)
        elif strategy.allow_cross_shift and (
            s.staff_id in external_staff_ids or any(ts in s.support_shifts for ts in target_shifts)
        ):
            scope_staff.append(s)

    if not scope_staff:
        return SolverOutcomeStatus.INFEASIBLE, None, None

    # Index leaves (MANDATORY takes precedence)
    leave_map: dict[tuple[str, date], tuple[LeaveLockLevel, LeaveCategory]] = {}
    for lv in request.leaves:
        if lv.date not in period_set:
            continue
        key = (lv.staff_id, lv.date)
        prev = leave_map.get(key)
        if prev is None or lv.lock_level == LeaveLockLevel.MANDATORY:
            leave_map[key] = (lv.lock_level, lv.category)

    # Index demands in active_shifts
    demands_by_key: dict[tuple[date, ShiftType], DailyShiftDemand] = {}
    for dm in request.demands:
        if dm.date in period_set and dm.shift in active_shift_set:
            demands_by_key[(dm.date, dm.shift)] = dm

    # External-shift protection: if an external shift baseline was imported WITHOUT explicit
    # DailyShiftDemand entries, automatically infer protective demands from the baseline so
    # cross-shift borrowing NEVER leaves the external shift understaffed, leaderless, or short of mentors!
    if external_shifts_present:
        ext_baseline_by_date_shift: dict[tuple[date, ShiftType], list[ExistingAssignment]] = {}
        for (_sid, _d), ex in external_baseline_by_key.items():
            if ex.state == CellState.WORK and ex.shift in external_shifts_present:
                ext_baseline_by_date_shift.setdefault((ex.date, ex.shift), []).append(ex)

        for (d, ext_sh), ext_works in ext_baseline_by_date_shift.items():
            if (d, ext_sh) not in demands_by_key and ext_sh in active_shift_set:
                base_staff = [staff_by_id[e.staff_id] for e in ext_works if e.staff_id in staff_by_id]
                has_base_leader = any(e.is_leader for e in ext_works) or any(
                    st.can_lead_shift(ext_sh) for st in base_staff
                )
                base_indep = sum(1 for st in base_staff if st.can_work_independently)
                demands_by_key[(d, ext_sh)] = DailyShiftDemand(
                    date=d,
                    shift=ext_sh,
                    min_staff=len(ext_works),
                    max_staff=max(len(ext_works) + 2, len(ext_works)),
                    ideal_staff=len(ext_works),
                    require_leader=has_base_leader,
                    leader_included_in_count=True,
                    min_independent_staff=min(base_indep, len(ext_works)),
                )

    # Index prior history
    prior_map: dict[tuple[str, date], ExistingAssignment] = {
        (p.staff_id, p.date): p for p in request.prior_history
    }

    model = cp_model.CpModel()
    w = strategy.weights

    # Decision variables
    work: dict[tuple[str, date, ShiftType], cp_model.IntVar] = {}
    leader: dict[tuple[str, date, ShiftType], cp_model.IntVar] = {}
    is_work: dict[tuple[str, date], cp_model.IntVar] = {}
    is_off: dict[tuple[str, date], cp_model.IntVar] = {}

    leave_adj_vars: list[tuple[str, date, cp_model.IntVar]] = []
    cross_shift_vars: list[tuple[str, date, ShiftType, cp_model.IntVar]] = []
    chain_swap_vars: list[tuple[str, date, Optional[ShiftType], cp_model.IntVar]] = []
    baseline_diff_vars: list[cp_model.IntVar] = []

    for s in scope_staff:
        for d in period_dates:
            day_work_vars: list[cp_model.IntVar] = []
            lv_info = leave_map.get((s.staff_id, d))
            locked_ex = locked_by_key.get((s.staff_id, d))
            ext_base = external_baseline_by_key.get((s.staff_id, d))

            for sh in active_shifts:
                wvar = model.NewBoolVar(f"w_{s.staff_id}_{d.isoformat()}_{sh.value}")
                lvar = model.NewBoolVar(f"l_{s.staff_id}_{d.isoformat()}_{sh.value}")
                work[(s.staff_id, d, sh)] = wvar
                leader[(s.staff_id, d, sh)] = lvar
                day_work_vars.append(wvar)

                # Leader requires working and qualification
                model.Add(lvar <= wvar)
                if not s.can_lead_shift(sh):
                    model.Add(lvar == 0)

                # Shift qualification & home/cross-shift gating
                is_home = sh == s.home_shift
                is_approved_cross = (s.staff_id, d, sh) in approved_cross_shifts
                is_locked_same = (
                    locked_ex is not None and locked_ex.state == CellState.WORK and locked_ex.shift == sh
                )

                if not is_home:
                    if sh not in s.support_shifts:
                        model.Add(wvar == 0)
                    elif not (strategy.allow_cross_shift or is_approved_cross or is_locked_same):
                        model.Add(wvar == 0)

                # Rejected feedback exclusion
                if (s.staff_id, d, sh) in rejected_moves or (s.staff_id, d, None) in rejected_moves:
                    model.Add(wvar == 0)

                # Track cross-shift support penalty (only for unapproved, unlocked cross-shift moves)
                if not is_home and sh in s.support_shifts and strategy.allow_cross_shift:
                    if not is_approved_cross and not is_locked_same:
                        cross_shift_vars.append((s.staff_id, d, sh, wvar))

            # Daily work / off indicator
            iw = model.NewBoolVar(f"iw_{s.staff_id}_{d.isoformat()}")
            io = model.NewBoolVar(f"io_{s.staff_id}_{d.isoformat()}")
            is_work[(s.staff_id, d)] = iw
            is_off[(s.staff_id, d)] = io
            model.Add(iw + io == 1)

            if not request.rules.allow_multiple_shifts_per_day:
                model.Add(sum(day_work_vars) == iw)
            else:
                model.AddMaxEquality(iw, day_work_vars)

            # Mandatory / Requested leave constraints
            if lv_info is not None:
                lock_lvl, _cat = lv_info
                if lock_lvl == LeaveLockLevel.MANDATORY:
                    model.Add(iw == 0)
                elif lock_lvl == LeaveLockLevel.REQUESTED:
                    if (s.staff_id, d) in approved_leave_overrides:
                        pass  # user already approved overriding this leave
                    elif not strategy.allow_leave_adjustment:
                        model.Add(iw == 0)
                    else:
                        leave_adj_vars.append((s.staff_id, d, iw))

            # Locked existing assignments
            if locked_ex is not None:
                if locked_ex.state == CellState.WORK and locked_ex.shift in active_shift_set:
                    model.Add(work[(s.staff_id, d, locked_ex.shift)] == 1)
                    if locked_ex.is_leader:
                        model.Add(leader[(s.staff_id, d, locked_ex.shift)] == 1)
                elif locked_ex.state == CellState.OFF:
                    model.Add(iw == 0)

            # External baseline preservation / chain-swap tracking
            if ext_base is not None:
                if ext_base.state == CellState.WORK and ext_base.shift in active_shift_set:
                    base_w = work[(s.staff_id, d, ext_base.shift)]
                    changed = model.NewBoolVar(f"extchg_{s.staff_id}_{d.isoformat()}")
                    model.Add(changed == 1 - base_w)
                    baseline_diff_vars.append(changed)
                    # If external staff stops working their home shift WITHOUT moving to target shift,
                    # that's an external modification too
                    chain_swap_vars.append((s.staff_id, d, ext_base.shift, changed))
                elif ext_base.state == CellState.OFF:
                    # External staff was OFF; if assigned to their home shift, it's a chain-swap backfill!
                    if s.home_shift in active_shift_set:
                        backfill = work[(s.staff_id, d, s.home_shift)]
                        baseline_diff_vars.append(backfill)
                        chain_swap_vars.append((s.staff_id, d, None, backfill))

    # 1. Daily shift demands (headcount, leader, experience & mentoring)
    ideal_dev_vars: list[cp_model.IntVar] = []
    for (d, sh), dm in demands_by_key.items():
        day_w = [work[(s.staff_id, d, sh)] for s in scope_staff]
        day_l = [leader[(s.staff_id, d, sh)] for s in scope_staff]

        if dm.leader_included_in_count:
            count_expr = sum(day_w)
        else:
            count_expr = sum(day_w) - sum(day_l)

        model.Add(count_expr >= dm.min_staff)
        model.Add(count_expr <= dm.max_staff)

        if dm.require_leader:
            model.Add(sum(day_l) == 1)

        # Experience constraints
        if dm.min_independent_staff > 0:
            indep_vars = [work[(s.staff_id, d, sh)] for s in scope_staff if s.can_work_independently]
            model.Add(sum(indep_vars) >= dm.min_independent_staff)

        junior_vars = [work[(s.staff_id, d, sh)] for s in scope_staff if s.is_junior]
        if dm.max_junior_staff is not None:
            model.Add(sum(junior_vars) <= dm.max_junior_staff)

        if dm.min_mentors_per_junior > 0 and junior_vars:
            ratio_scaled = int(round(dm.min_mentors_per_junior * 100))
            if dm.leader_can_mentor:
                mentor_expr = sum(work[(s.staff_id, d, sh)] for s in scope_staff if s.can_mentor)
            else:
                mentor_expr = sum(
                    work[(s.staff_id, d, sh)] - leader[(s.staff_id, d, sh)]
                    for s in scope_staff
                    if s.can_mentor
                )
            model.Add(100 * mentor_expr >= ratio_scaled * sum(junior_vars))

        if dm.ideal_staff is not None:
            dev = model.NewIntVar(0, len(scope_staff), f"ideal_dev_{d.isoformat()}_{sh.value}")
            model.Add(dev >= count_expr - dm.ideal_staff)
            model.Add(dev >= dm.ideal_staff - count_expr)
            ideal_dev_vars.append(dev)

    # 2. Per-staff constraints: max consecutive work, inter-shift rest, 14-day cycle off, period shifts
    max_consec = request.rules.max_consecutive_work_days
    forbidden_pairs = _forbidden_shift_pairs(request)
    windows_14d = get_aligned_windows(
        request.period_start, request.period_end, request.rules.cycle_anchor_date, 14
    )
    min_off_14 = request.rules.min_off_days_per_14d
    max_work_14 = 14 - min_off_14

    streak5_all: list[cp_model.IntVar] = []
    streak4_all: list[cp_model.IntVar] = []
    streak5_excess: list[cp_model.IntVar] = []
    streak4_excess: list[cp_model.IntVar] = []
    max_streak5_var = model.NewIntVar(0, len(period_dates), "max_streak5")

    prior_lookback = max(max_consec, 5)
    prior_dates = [
        request.period_start - timedelta(days=k) for k in range(prior_lookback, 0, -1)
    ]
    full_timeline_dates = prior_dates + period_dates

    for s in scope_staff:
        # Build timeline of 0/1 constants (prior) + BoolVars (period)
        # Note: UNKNOWN prior is treated conservatively as 0 for streak building here (flagged by validator)
        t_work: list[int | cp_model.IntVar] = []
        t_off: list[int | cp_model.IntVar] = []
        for pd in prior_dates:
            p_ex = prior_map.get((s.staff_id, pd))
            if p_ex is not None and p_ex.state == CellState.WORK:
                t_work.append(1)
                t_off.append(0)
            else:
                t_work.append(0)
                t_off.append(1)
        for d in period_dates:
            t_work.append(is_work[(s.staff_id, d)])
            t_off.append(is_off[(s.staff_id, d)])

        # 2a. Max consecutive work days (strict: any window of max_consec + 1 has sum <= max_consec)
        win_len = max_consec + 1
        for i in range(len(t_work) - win_len + 1):
            # Only add if window touches period_dates
            if i + win_len - 1 >= len(prior_dates):
                model.Add(sum(t_work[i : i + win_len]) <= max_consec)

        # 2b. Exact complete streak-5 and streak-4 indicators (linear lower-bound encoding)
        staff_s5: list[cp_model.IntVar] = []
        staff_s4: list[cp_model.IntVar] = []
        n_t = len(t_work)

        def _add_exact_streak(length: int, bucket: list[cp_model.IntVar], prefix: str) -> None:
            if length > max_consec:
                return
            for i in range(n_t - length + 1):
                end_idx = i + length - 1
                # Only count streaks that overlap the current period
                if end_idx < len(prior_dates):
                    continue
                terms: list[int | cp_model.IntVar] = list(t_work[i : i + length])
                # Left boundary must be OFF (or start of padded history)
                if i > 0:
                    terms.append(t_off[i - 1])
                # Right boundary must be OFF (virtual OFF after period_end)
                if end_idx + 1 < n_t:
                    terms.append(t_off[end_idx + 1])
                # Linear lower bound: indicator >= sum(terms) - len(terms) + 1
                ind = model.NewBoolVar(f"{prefix}_{s.staff_id}_{i}")
                model.Add(ind >= sum(terms) - len(terms) + 1)
                bucket.append(ind)

        _add_exact_streak(5, staff_s5, "st5")
        _add_exact_streak(4, staff_s4, "st4")

        streak5_all.extend(staff_s5)
        streak4_all.extend(staff_s4)

        if staff_s5:
            s5_sum = sum(staff_s5)
            model.Add(max_streak5_var >= s5_sum)
            ex5 = model.NewIntVar(0, len(staff_s5), f"ex5_{s.staff_id}")
            model.Add(ex5 >= s5_sum - 1)
            streak5_excess.append(ex5)
        if staff_s4:
            s4_sum = sum(staff_s4)
            ex4 = model.NewIntVar(0, len(staff_s4), f"ex4_{s.staff_id}")
            model.Add(ex4 >= s4_sum - 1)
            streak4_excess.append(ex4)

        # 2c. Inter-shift minimum rest hours
        if forbidden_pairs:
            # Boundary: period_start - 1 -> period_start
            prev_day = request.period_start - timedelta(days=1)
            p_prev = prior_map.get((s.staff_id, prev_day))
            if p_prev is not None and p_prev.state == CellState.WORK and p_prev.shift is not None:
                for sh2 in active_shifts:
                    if (p_prev.shift, sh2) in forbidden_pairs:
                        model.Add(work[(s.staff_id, request.period_start, sh2)] == 0)
            # Within period
            for d_idx in range(len(period_dates) - 1):
                d1, d2 = period_dates[d_idx], period_dates[d_idx + 1]
                for sh1, sh2 in forbidden_pairs:
                    if sh1 in active_shift_set and sh2 in active_shift_set:
                        model.Add(work[(s.staff_id, d1, sh1)] + work[(s.staff_id, d2, sh2)] <= 1)

        # 2d. Fixed 14-day cycle: at least min_off_days_per_14d off (equivalently <= 14 - min_off work)
        for w_start, w_end in windows_14d:
            w_dates = daterange(w_start, w_end)
            prior_work_cnt = 0
            for d in w_dates:
                if d < request.period_start:
                    p_ex = prior_map.get((s.staff_id, d))
                    if p_ex is not None and p_ex.state == CellState.WORK:
                        prior_work_cnt += 1
            period_in_w = [d for d in w_dates if request.period_start <= d <= request.period_end]
            if period_in_w:
                model.Add(
                    prior_work_cnt + sum(is_work[(s.staff_id, d)] for d in period_in_w) <= max_work_14
                )

        # 2e. Individual period shift limits
        total_w_expr = sum(is_work[(s.staff_id, d)] for d in period_dates)
        if s.min_shifts_in_period is not None:
            model.Add(total_w_expr >= s.min_shifts_in_period)
        if s.max_shifts_in_period is not None:
            model.Add(total_w_expr <= s.max_shifts_in_period)

    # 3. Soft objectives
    obj_terms: list[cp_model.LinearExpr] = []

    # 3a. Backup leader minimization (whole period)
    backup_leader_vars = [
        leader[(s.staff_id, d, sh)]
        for s in scope_staff
        for d in period_dates
        for sh in active_shifts
        if s.is_backup_leader_for(sh) and not s.is_formal_leader_for(sh)
    ]
    if backup_leader_vars:
        obj_terms.append(w.backup_leader * sum(backup_leader_vars))

    # 3b. Streak-5 & Streak-4 penalties + concentration penalties
    if streak5_all:
        obj_terms.append(w.streak5_total * sum(streak5_all))
        obj_terms.append(w.streak5_concentration * max_streak5_var)
    if streak5_excess:
        obj_terms.append(w.streak5_concentration * sum(streak5_excess))
    if streak4_all:
        obj_terms.append(w.streak4_total * sum(streak4_all))
    if streak4_excess:
        obj_terms.append(w.streak4_concentration * sum(streak4_excess))

    # 3c. Holiday off fairness (among home staff of target shifts without heavy mandatory long leave)
    home_target_staff = [s for s in scope_staff if s.home_shift in target_shift_set]
    if holidays_in_period and len(home_target_staff) >= 2:
        fair_staff: list[StaffMember] = []
        for s in home_target_staff:
            mand_hols = sum(
                1
                for hd in holidays_in_period
                if leave_map.get((s.staff_id, hd), (None, None))[0] == LeaveLockLevel.MANDATORY
            )
            if mand_hols <= len(holidays_in_period) // 2:
                fair_staff.append(s)

        if len(fair_staff) >= 2:
            max_possible_hol = len(holidays_in_period) + max(
                (s.prior_holiday_off_count for s in fair_staff), default=0
            )
            hol_min = model.NewIntVar(0, max_possible_hol, "hol_min")
            hol_max = model.NewIntVar(0, max_possible_hol, "hol_max")
            for s in fair_staff:
                h_expr = s.prior_holiday_off_count + sum(is_off[(s.staff_id, hd)] for hd in holidays_in_period)
                model.Add(hol_min <= h_expr)
                model.Add(hol_max >= h_expr)
            obj_terms.append(w.holiday_fairness_spread * (hol_max - hol_min))

    # 3d. Workload spread & target shift deviation (among home target staff without heavy mandatory leave)
    if len(home_target_staff) >= 2:
        full_avail_staff = [
            s
            for s in home_target_staff
            if sum(
                1
                for d in period_dates
                if leave_map.get((s.staff_id, d), (None, None))[0] == LeaveLockLevel.MANDATORY
            )
            <= 3
        ]
        if len(full_avail_staff) >= 2:
            wl_min = model.NewIntVar(0, len(period_dates), "wl_min")
            wl_max = model.NewIntVar(0, len(period_dates), "wl_max")
            for s in full_avail_staff:
                w_expr = sum(is_work[(s.staff_id, d)] for d in period_dates)
                model.Add(wl_min <= w_expr)
                model.Add(wl_max >= w_expr)
            obj_terms.append(w.workload_spread * (wl_max - wl_min))

    for s in home_target_staff:
        if s.target_shifts_in_period is not None:
            w_expr = sum(is_work[(s.staff_id, d)] for d in period_dates)
            tdev = model.NewIntVar(0, len(period_dates), f"tdev_{s.staff_id}")
            model.Add(tdev >= w_expr - s.target_shifts_in_period)
            model.Add(tdev >= s.target_shifts_in_period - w_expr)
            obj_terms.append(w.workload_target_dev * tdev)

    # 3e. Formal leader load spread per target shift
    for sh in target_shifts:
        formal_leaders = [s for s in home_target_staff if s.is_formal_leader_for(sh)]
        if len(formal_leaders) >= 2:
            fl_min = model.NewIntVar(0, len(period_dates), f"fl_min_{sh.value}")
            fl_max = model.NewIntVar(0, len(period_dates), f"fl_max_{sh.value}")
            for s in formal_leaders:
                fl_expr = sum(leader[(s.staff_id, d, sh)] for d in period_dates)
                model.Add(fl_min <= fl_expr)
                model.Add(fl_max >= fl_expr)
            obj_terms.append(w.leader_load_spread * (fl_max - fl_min))

    # 3f. Ideal staff deviation
    if ideal_dev_vars:
        obj_terms.append(w.ideal_staff_dev * sum(ideal_dev_vars))

    # 3g. Coordination penalties (Stage 2 only)
    if leave_adj_vars:
        obj_terms.append(w.leave_adjustment * sum(v for _, _, v in leave_adj_vars))
    if cross_shift_vars:
        obj_terms.append(w.cross_shift_support * sum(v for _, _, _, v in cross_shift_vars))
    if chain_swap_vars:
        obj_terms.append(w.chain_swap_change * sum(v for _, _, _, v in chain_swap_vars))
    if baseline_diff_vars:
        obj_terms.append(w.change_from_baseline * sum(baseline_diff_vars))

    # 4. Diversity constraints against previous solutions
    if min_hamming_distance > 0 and previous_work_signatures:
        for prev_idx, prev_sig in enumerate(previous_work_signatures):
            diff_terms: list[cp_model.LinearExpr] = []
            for key, prev_val in prev_sig.items():
                if key in work:
                    diff_terms.append(1 - work[key] if prev_val == 1 else work[key])
            if diff_terms:
                model.Add(sum(diff_terms) >= min_hamming_distance)

    model.Minimize(sum(obj_terms) if obj_terms else 0)

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = max(0.5, time_limit_sec)
    solver.parameters.num_search_workers = 4
    status = solver.Solve(model)

    if status == cp_model.INFEASIBLE:
        return SolverOutcomeStatus.INFEASIBLE, None, None
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return SolverOutcomeStatus.UNKNOWN, None, None

    outcome = SolverOutcomeStatus.OPTIMAL if status == cp_model.OPTIMAL else SolverOutcomeStatus.FEASIBLE

    # Extract assignments & coordination items
    assignments: list[ScheduleAssignment] = []
    coord_items: list[CoordinationItem] = []
    coord_seq = 0
    signature: dict[tuple[str, date, ShiftType], int] = {}

    # Track pending changes per date for cross-shift & chain-swap linking
    cross_items_by_date: dict[date, list[CoordinationItem]] = {}
    chain_items_by_date: dict[date, list[CoordinationItem]] = {}

    for s in scope_staff:
        for d in period_dates:
            worked_shift: Optional[ShiftType] = None
            worked_is_leader = False
            for sh in active_shifts:
                val = int(solver.Value(work[(s.staff_id, d, sh)]))
                signature[(s.staff_id, d, sh)] = val
                if val == 1:
                    worked_shift = sh
                    worked_is_leader = bool(solver.Value(leader[(s.staff_id, d, sh)]))

            lv_info = leave_map.get((s.staff_id, d))
            locked_ex = locked_by_key.get((s.staff_id, d))
            ext_base = external_baseline_by_key.get((s.staff_id, d))

            if worked_shift is not None:
                is_pending = False
                coord_id: Optional[str] = None
                is_backup = worked_is_leader and s.is_backup_leader_for(worked_shift) and not s.is_formal_leader_for(worked_shift)

                # Check if this used a requested leave adjustment
                if (
                    lv_info is not None
                    and lv_info[0] == LeaveLockLevel.REQUESTED
                    and (s.staff_id, d) not in approved_leave_overrides
                ):
                    coord_seq += 1
                    coord_id = f"COORD-{strategy.key.upper()}-{coord_seq:03d}"
                    is_pending = True
                    reason = "本班缺 Leader" if worked_is_leader else "本班人力不足"
                    coord_items.append(
                        CoordinationItem(
                            coordination_id=coord_id,
                            type=CoordinationType.LEAVE_ADJUSTMENT,
                            reason=reason,
                            staff_id=s.staff_id,
                            staff_name=s.name,
                            date=d,
                            original_arrangement=f"一般畫假 ({lv_info[1].value})",
                            proposed_arrangement=f"調整為上 {worked_shift.value}" + ("（擔任 Leader）" if worked_is_leader else ""),
                            side_effects=["調整後仍符合兩週至少休四天與最多連上五天規則"],
                            approvers=[s.name],
                            decision=CoordinationDecision.PENDING,
                        )
                    )

                # Check if this is an unapproved cross-shift support
                if (
                    worked_shift != s.home_shift
                    and (s.staff_id, d, worked_shift) not in approved_cross_shifts
                    and not (locked_ex is not None and locked_ex.state == CellState.WORK and locked_ex.shift == worked_shift)
                ):
                    coord_seq += 1
                    coord_id = f"COORD-{strategy.key.upper()}-{coord_seq:03d}"
                    is_pending = True
                    orig_desc = (
                        f"原班 {ext_base.shift.value}"
                        if (ext_base is not None and ext_base.state == CellState.WORK and ext_base.shift)
                        else "原班休假"
                    )
                    ci = CoordinationItem(
                        coordination_id=coord_id,
                        type=CoordinationType.CROSS_SHIFT_SUPPORT,
                        reason="跨班支援補齊目標班缺口" + ("（含 Leader）" if worked_is_leader else ""),
                        staff_id=s.staff_id,
                        staff_name=s.name,
                        date=d,
                        original_arrangement=orig_desc,
                        proposed_arrangement=f"跨班支援 {worked_shift.value}" + ("（擔任 Leader）" if worked_is_leader else ""),
                        side_effects=["已同步驗證原班人數、Leader、經驗配置及個人連勤／班間休息皆合規"],
                        approvers=[s.name, f"{s.home_shift.value} 排班負責人"],
                        decision=CoordinationDecision.PENDING,
                    )
                    coord_items.append(ci)
                    cross_items_by_date.setdefault(d, []).append(ci)

                # Check if this is a chain-swap backfill on an external shift
                elif (
                    ext_base is not None
                    and ext_base.state == CellState.OFF
                    and worked_shift == s.home_shift
                ):
                    coord_seq += 1
                    coord_id = f"COORD-{strategy.key.upper()}-{coord_seq:03d}"
                    is_pending = True
                    ci = CoordinationItem(
                        coordination_id=coord_id,
                        type=CoordinationType.CHAIN_SWAP,
                        reason=f"連動補位：填補 {s.home_shift.value} 因跨班支援產生的缺口",
                        staff_id=s.staff_id,
                        staff_name=s.name,
                        date=d,
                        original_arrangement="原班排休",
                        proposed_arrangement=f"補位上 {worked_shift.value}",
                        side_effects=["需與當日跨班支援同步確認，整組方案才成立"],
                        approvers=[s.name, f"{s.home_shift.value} 排班負責人"],
                        decision=CoordinationDecision.PENDING,
                    )
                    coord_items.append(ci)
                    chain_items_by_date.setdefault(d, []).append(ci)

                assignments.append(
                    ScheduleAssignment(
                        staff_id=s.staff_id,
                        date=d,
                        state=CellState.WORK,
                        shift=worked_shift,
                        is_leader=worked_is_leader,
                        is_backup_leader=is_backup,
                        is_pending_coordination=is_pending,
                        coordination_id=coord_id,
                        locked=(locked_ex is not None and locked_ex.locked),
                    )
                )
            else:
                lock_lvl = lv_info[0] if lv_info else LeaveLockLevel.SCHEDULED_OFF
                cat = lv_info[1] if lv_info else LeaveCategory.REST_DAY
                assignments.append(
                    ScheduleAssignment(
                        staff_id=s.staff_id,
                        date=d,
                        state=CellState.OFF,
                        leave_lock_level=lock_lvl,
                        leave_category=cat,
                        locked=(locked_ex is not None and locked_ex.locked),
                    )
                )

    # Link cross-shift support & chain-swap items occurring on the same date
    for d, ch_list in chain_items_by_date.items():
        cr_list = cross_items_by_date.get(d, [])
        if cr_list:
            for ch in ch_list:
                ch.related_items.extend(c.coordination_id for c in cr_list)
            for cr in cr_list:
                cr.related_items.extend(c.coordination_id for c in ch_list)
                cr.side_effects.append(
                    "需連動補位：" + "、".join(f"{c.staff_name}（{c.proposed_arrangement}）" for c in ch_list)
                )

    # Run independent validator (Stage 3)
    validation = validate_schedule(request, assignments, coord_items)

    # Compute rich candidate metrics for side-by-side comparison
    home_summaries = [sm for sm in validation.staff_summaries if sm.home_shift in target_shift_set]
    hol_vals = [sm.effective_holiday_off_total for sm in home_summaries] or [0]
    work_vals = [sm.total_work_days for sm in home_summaries] or [0]
    cross_staff_ids = {c.staff_id for c in coord_items if c.type == CoordinationType.CROSS_SHIFT_SUPPORT}
    cross_cnt = sum(1 for c in coord_items if c.type == CoordinationType.CROSS_SHIFT_SUPPORT)
    leave_adj_cnt = sum(1 for c in coord_items if c.type == CoordinationType.LEAVE_ADJUSTMENT)
    baseline_chg = sum(int(solver.Value(v)) for v in baseline_diff_vars)

    metrics = CandidateMetrics(
        confirmed_gap_count=sum(1 for a in assignments if a.is_pending_coordination),
        pending_coordination_count=len(coord_items),
        cross_shift_support_count=cross_cnt,
        cross_shift_staff_count=len(cross_staff_ids),
        leave_adjustment_count=leave_adj_cnt,
        backup_leader_count=sum(sm.backup_leader_count for sm in home_summaries),
        total_streak5_count=sum(sm.streak5_count for sm in home_summaries),
        max_streak5_per_staff=max((sm.streak5_count for sm in home_summaries), default=0),
        total_streak4_count=sum(sm.streak4_count for sm in home_summaries),
        max_streak4_per_staff=max((sm.streak4_count for sm in home_summaries), default=0),
        holiday_off_min=min(hol_vals),
        holiday_off_max=max(hol_vals),
        holiday_off_spread=max(hol_vals) - min(hol_vals),
        work_days_min=min(work_vals),
        work_days_max=max(work_vals),
        baseline_changes=baseline_chg,
        objective_score=int(round(solver.ObjectiveValue())),
    )

    candidate = CandidateSolution(
        solution_id=f"SOL-{strategy.key.upper()}-{len(previous_work_signatures) + 1}",
        strategy_name=strategy.name,
        strategy_description=strategy.description,
        status=validation.status,
        assignments=assignments,
        coordination_items=coord_items,
        metrics=metrics,
        validation=validation,
    )
    return outcome, candidate, signature


def _diagnose_infeasibility(request: ScheduleRequest) -> GapDiagnosis:
    """Use CP-SAT Assumption Literals to pinpoint minimal conflict causes (MUS)."""
    period_dates = daterange(request.period_start, request.period_end)
    period_set = set(period_dates)
    target_shifts = list(dict.fromkeys(request.target_shifts))
    target_shift_set = set(target_shifts)
    home_staff = [s for s in request.staff if s.active and s.home_shift in target_shift_set]

    leave_map: dict[tuple[str, date], LeaveLockLevel] = {}
    for lv in request.leaves:
        if lv.date in period_set:
            prev = leave_map.get((lv.staff_id, lv.date))
            if prev is None or lv.lock_level == LeaveLockLevel.MANDATORY:
                leave_map[(lv.staff_id, lv.date)] = lv.lock_level

    prior_map = {(p.staff_id, p.date): p for p in request.prior_history}
    demands = [dm for dm in request.demands if dm.date in period_set and dm.shift in target_shift_set]

    model = cp_model.CpModel()
    work: dict[tuple[str, date, ShiftType], cp_model.IntVar] = {}
    leader: dict[tuple[str, date, ShiftType], cp_model.IntVar] = {}
    is_work: dict[tuple[str, date], cp_model.IntVar] = {}

    assumption_labels: dict[int, tuple[str, Optional[date]]] = {}
    assumptions: list[cp_model.IntVar] = []

    for s in home_staff:
        for d in period_dates:
            day_w = []
            for sh in target_shifts:
                wv = model.NewBoolVar(f"dw_{s.staff_id}_{d.isoformat()}_{sh.value}")
                lv = model.NewBoolVar(f"dl_{s.staff_id}_{d.isoformat()}_{sh.value}")
                work[(s.staff_id, d, sh)] = wv
                leader[(s.staff_id, d, sh)] = lv
                model.Add(lv <= wv)
                if not s.can_lead_shift(sh):
                    model.Add(lv == 0)
                if sh != s.home_shift:
                    model.Add(wv == 0)
                day_w.append(wv)
            iw = model.NewBoolVar(f"diw_{s.staff_id}_{d.isoformat()}")
            is_work[(s.staff_id, d)] = iw
            model.Add(sum(day_w) == iw)

            lv_lvl = leave_map.get((s.staff_id, d))
            if lv_lvl == LeaveLockLevel.MANDATORY:
                model.Add(iw == 0)
            elif lv_lvl == LeaveLockLevel.REQUESTED:
                a_lv = model.NewBoolVar(f"a_lv_{s.staff_id}_{d.isoformat()}")
                model.Add(iw == 0).OnlyEnforceIf(a_lv)
                assumptions.append(a_lv)
                assumption_labels[a_lv.Index()] = (f"{s.name} 在 {d} 的一般畫假限制", d)

    # Hard personal time rules (consec & 14d cycle)
    max_consec = request.rules.max_consecutive_work_days
    prior_dates = [request.period_start - timedelta(days=k) for k in range(max_consec, 0, -1)]
    windows_14d = get_aligned_windows(
        request.period_start, request.period_end, request.rules.cycle_anchor_date, 14
    )
    max_work_14 = 14 - request.rules.min_off_days_per_14d

    for s in home_staff:
        t_work: list[int | cp_model.IntVar] = [
            1 if (prior_map.get((s.staff_id, pd)) and prior_map[(s.staff_id, pd)].state == CellState.WORK) else 0
            for pd in prior_dates
        ] + [is_work[(s.staff_id, d)] for d in period_dates]
        for i in range(len(t_work) - max_consec):
            if i + max_consec >= len(prior_dates):
                model.Add(sum(t_work[i : i + max_consec + 1]) <= max_consec)
        for w_start, w_end in windows_14d:
            w_dates = daterange(w_start, w_end)
            prior_w = sum(
                1
                for d in w_dates
                if d < request.period_start
                and prior_map.get((s.staff_id, d))
                and prior_map[(s.staff_id, d)].state == CellState.WORK
            )
            p_in_w = [d for d in w_dates if request.period_start <= d <= request.period_end]
            if p_in_w:
                model.Add(prior_w + sum(is_work[(s.staff_id, d)] for d in p_in_w) <= max_work_14)

    # Demanded staffing & leaders guarded by assumptions
    for dm in demands:
        day_w = [work[(s.staff_id, dm.date, dm.shift)] for s in home_staff]
        day_l = [leader[(s.staff_id, dm.date, dm.shift)] for s in home_staff]
        a_min = model.NewBoolVar(f"a_min_{dm.date.isoformat()}_{dm.shift.value}")
        model.Add(sum(day_w) >= dm.min_staff).OnlyEnforceIf(a_min)
        assumptions.append(a_min)
        assumption_labels[a_min.Index()] = (
            f"{dm.date} {dm.shift.value} 最低人數需求（{dm.min_staff} 人）無法滿足",
            dm.date,
        )
        if dm.require_leader:
            a_ldr = model.NewBoolVar(f"a_ldr_{dm.date.isoformat()}_{dm.shift.value}")
            model.Add(sum(day_l) == 1).OnlyEnforceIf(a_ldr)
            assumptions.append(a_ldr)
            assumption_labels[a_ldr.Index()] = (
                f"{dm.date} {dm.shift.value} 缺少合格 Leader（正式或候補）",
                dm.date,
            )

    model.AddAssumptions(assumptions)
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = 3.0
    status = solver.Solve(model)

    reasons: list[str] = []
    conflict_dates: set[date] = set()
    if status == cp_model.INFEASIBLE:
        core = solver.SufficientAssumptionsForInfeasibility()
        for lit_idx in core:
            info = assumption_labels.get(lit_idx)
            if info:
                reasons.append(info[0])
                if info[1] is not None:
                    conflict_dates.add(info[1])

    has_external_data = any(ex.is_external_shift_baseline for ex in request.existing_assignments)
    if not reasons:
        reasons.append("在保留本班所有必休、畫假、兩週至少休四天與最多連上五天下，總體人力或資格容量不足。")

    summary = (
        f"本班在保留所有畫假下已數學證明無解（涉及 {len(conflict_dates)} 個關鍵衝突日期）。"
        + ("尚未匯入其他班班表，建議按需匯入他班班表以分析跨班支援人選。" if not has_external_data else "已啟動跨班支援與畫假協調模擬。")
    )
    return GapDiagnosis(
        summary=summary,
        reasons=reasons[:12],
        conflict_dates=sorted(conflict_dates),
        needs_external_shift_import=not has_external_data,
    )


def solve_schedule(request: ScheduleRequest) -> SolveResponse:
    """Full scheduling pipeline: Stage 0 Preflight -> Stage 1 Strict Multi-Solution
    -> Stage 2 Diagnosis & Coordination (if infeasible) -> Stage 3 Independent Validation."""
    t0 = time.perf_counter()

    # Stage 0: Pre-flight check
    preflight = run_preflight(request)
    if not preflight.ok:
        return SolveResponse(
            outcome=SolverOutcomeStatus.INFEASIBLE,
            preflight=preflight,
            solutions=[],
            diagnosis=GapDiagnosis(
                summary="匯入資料存在嚴重錯誤（請先修正預檢紅燈項目後再排班）。",
                reasons=[i.message for i in preflight.issues if i.severity.value == "ERROR"],
            ),
            solve_time_ms=int((time.perf_counter() - t0) * 1000),
        )

    period_len = (request.period_end - request.period_start).days + 1
    min_hamming = max(4, min(10, period_len // 3))

    # Stage 1: Strict home-only, preserve all leaves
    stage1_strategies = _make_stage1_strategies(request.rules.weights)[: request.max_solutions]
    per_run_limit = max(1.0, request.time_limit_seconds / max(1, len(stage1_strategies)))

    solutions: list[CandidateSolution] = []
    signatures: list[dict[tuple[str, date, ShiftType], int]] = []
    first_outcome: SolverOutcomeStatus = SolverOutcomeStatus.UNKNOWN

    for idx, strat in enumerate(stage1_strategies):
        outcome, cand, sig = _build_and_solve_single(
            request=request,
            strategy=strat,
            previous_work_signatures=signatures,
            time_limit_sec=per_run_limit,
            min_hamming_distance=(min_hamming if idx > 0 else 0),
        )
        if idx == 0:
            first_outcome = outcome
        if cand is not None and sig is not None:
            solutions.append(cand)
            signatures.append(sig)
        elif idx == 0:
            # First strict run already INFEASIBLE or UNKNOWN -> no need to run remaining strict strategies
            break

    if solutions:
        return SolveResponse(
            outcome=first_outcome,
            preflight=preflight,
            solutions=solutions,
            diagnosis=None,
            solve_time_ms=int((time.perf_counter() - t0) * 1000),
        )

    # Distinguish UNKNOWN (timeout) from proven INFEASIBLE!
    if first_outcome == SolverOutcomeStatus.UNKNOWN:
        return SolveResponse(
            outcome=SolverOutcomeStatus.UNKNOWN,
            preflight=preflight,
            solutions=[],
            diagnosis=GapDiagnosis(
                summary="求解達到時間上限尚未找到可行班表，尚不能斷定人力一定不足，建議拉長運算時間後重試。",
                reasons=["CP-SAT 回傳 UNKNOWN（時間限制到達）。"],
            ),
            solve_time_ms=int((time.perf_counter() - t0) * 1000),
        )

    # Stage 2: Proven INFEASIBLE in strict mode -> Diagnose MUS + Coordination Alternatives
    diagnosis = _diagnose_infeasibility(request)
    coord_solutions: list[CandidateSolution] = []
    coord_sigs: list[dict[tuple[str, date, ShiftType], int]] = []

    if request.enable_coordination_search:
        base_w = request.rules.weights
        has_external = any(ex.is_external_shift_baseline for ex in request.existing_assignments)

        coord_strategies: list[_StrategyProfile] = []
        if has_external:
            coord_strategies.append(
                _StrategyProfile(
                    key="cross_shift",
                    name="協調方案 A：保留畫假，尋找跨班支援",
                    description="完整保留本班所有畫假，從已匯入的其他班班表中尋找符合原班與個人規則的支援或連動補位人選。",
                    weights=base_w,
                    allow_leave_adjustment=False,
                    allow_cross_shift=True,
                )
            )
        coord_strategies.append(
            _StrategyProfile(
                key="leave_adj",
                name="協調方案 B：減少跨班，協調本班一般畫假",
                description="不動必休與其他班表，僅針對最少筆數的本班「一般畫假」提出協調建議。",
                weights=base_w,
                allow_leave_adjustment=True,
                allow_cross_shift=False,
            )
        )
        if has_external:
            coord_strategies.append(
                _StrategyProfile(
                    key="combined_coord",
                    name="協調方案 C：跨班支援與畫假協調綜合最小干擾",
                    description="同時評估跨班支援與一般畫假調整，尋找整體干擾最小的條件式方案。",
                    weights=base_w,
                    allow_leave_adjustment=True,
                    allow_cross_shift=True,
                )
            )

        for strat in coord_strategies:
            if len(coord_solutions) >= request.max_solutions:
                break
            c_out, c_cand, c_sig = _build_and_solve_single(
                request=request,
                strategy=strat,
                previous_work_signatures=coord_sigs,
                time_limit_sec=max(1.5, request.time_limit_seconds / 2),
                min_hamming_distance=0,
            )
            if c_cand is not None and c_sig is not None:
                # Deduplicate identical solutions between combined and individual
                if c_sig not in coord_sigs:
                    coord_solutions.append(c_cand)
                    coord_sigs.append(c_sig)

    return SolveResponse(
        outcome=SolverOutcomeStatus.INFEASIBLE,
        preflight=preflight,
        solutions=coord_solutions,
        diagnosis=diagnosis,
        solve_time_ms=int((time.perf_counter() - t0) * 1000),
    )
