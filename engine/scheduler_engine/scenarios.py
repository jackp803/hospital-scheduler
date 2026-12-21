"""Five realistic mock hospital evening-shift scheduling scenarios for verification."""

from __future__ import annotations

from datetime import date, timedelta

from .models import (
    CellState,
    DailyShiftDemand,
    ExistingAssignment,
    LaborSystem,
    LeaveCategory,
    LeaveEntry,
    LeaveLockLevel,
    ScheduleRequest,
    SchedulingRules,
    ShiftType,
    StaffMember,
)
from .validator import daterange


def _weekends(start: date, end: date) -> list[date]:
    return [d for d in daterange(start, end) if d.weekday() in (5, 6)]


def _prior_all_off(staff: list[StaffMember], period_start: date, days: int = 7) -> list[ExistingAssignment]:
    out: list[ExistingAssignment] = []
    for s in staff:
        for k in range(1, days + 1):
            out.append(
                ExistingAssignment(
                    staff_id=s.staff_id,
                    date=period_start - timedelta(days=k),
                    state=CellState.OFF,
                    leave_category=LeaveCategory.REST_DAY,
                )
            )
    return out


def scenario_1_normal_evening_month() -> ScheduleRequest:
    """Scenario 1: 28-day evening shift, 9 nurses (5-7/day, ideal 6), mandatory long leave + requested leaves."""
    start = date(2026, 6, 1)  # Monday
    end = date(2026, 6, 28)   # Sunday (exact 2 x 14-day cycles)

    staff = [
        StaffMember(
            staff_id="E01", name="林靜宜", home_shift=ShiftType.EVENING,
            formal_leader_shifts=[ShiftType.EVENING], seniority_years=9.5,
            can_work_independently=True, can_mentor=True, prior_holiday_off_count=2,
        ),
        StaffMember(
            staff_id="E02", name="陳雅婷", home_shift=ShiftType.EVENING,
            formal_leader_shifts=[ShiftType.EVENING], seniority_years=7.2,
            can_work_independently=True, can_mentor=True, prior_holiday_off_count=1,
        ),
        StaffMember(
            staff_id="E03", name="張家豪", home_shift=ShiftType.EVENING,
            formal_leader_shifts=[ShiftType.EVENING], seniority_years=6.0,
            can_work_independently=True, can_mentor=True, prior_holiday_off_count=3,
        ),
        StaffMember(
            staff_id="E04", name="王怡君", home_shift=ShiftType.EVENING,
            backup_leader_shifts=[ShiftType.EVENING], seniority_years=4.5,
            can_work_independently=True, can_mentor=True, prior_holiday_off_count=2,
        ),
        StaffMember(
            staff_id="E05", name="李宗翰", home_shift=ShiftType.EVENING,
            backup_leader_shifts=[ShiftType.EVENING], seniority_years=3.8,
            can_work_independently=True, can_mentor=False, prior_holiday_off_count=1,
        ),
        StaffMember(
            staff_id="E06", name="黃詩涵", home_shift=ShiftType.EVENING,
            seniority_years=3.0, can_work_independently=True, can_mentor=False, prior_holiday_off_count=2,
        ),
        StaffMember(
            staff_id="E07", name="吳承恩", home_shift=ShiftType.EVENING,
            seniority_years=2.4, can_work_independently=True, can_mentor=False, prior_holiday_off_count=3,
        ),
        StaffMember(
            staff_id="E08", name="劉品妍", home_shift=ShiftType.EVENING,
            seniority_years=0.8, can_work_independently=False, is_junior=True, prior_holiday_off_count=2,
        ),
        StaffMember(
            staff_id="E09", name="許宇辰", home_shift=ShiftType.EVENING,
            seniority_years=0.5, can_work_independently=False, is_junior=True, prior_holiday_off_count=1,
        ),
    ]

    demands = [
        DailyShiftDemand(
            date=d, shift=ShiftType.EVENING,
            min_staff=5, max_staff=7, ideal_staff=6,
            require_leader=True, leader_included_in_count=True,
            min_independent_staff=4, max_junior_staff=2,
            min_mentors_per_junior=0.5, leader_can_mentor=True,
        )
        for d in daterange(start, end)
    ]

    leaves = [
        # E06 mandatory 5-day long leave (June 8-12)
        *[
            LeaveEntry(
                staff_id="E06", date=date(2026, 6, day),
                lock_level=LeaveLockLevel.MANDATORY, category=LeaveCategory.LONG_LEAVE,
                note="核准長假", source="長假清冊.xlsx",
            )
            for day in range(8, 13)
        ],
        # Requested leaves across staff
        LeaveEntry(staff_id="E01", date=date(2026, 6, 6), lock_level=LeaveLockLevel.REQUESTED, category=LeaveCategory.REST_DAY),
        LeaveEntry(staff_id="E01", date=date(2026, 6, 20), lock_level=LeaveLockLevel.REQUESTED, category=LeaveCategory.REST_DAY),
        LeaveEntry(staff_id="E02", date=date(2026, 6, 13), lock_level=LeaveLockLevel.REQUESTED, category=LeaveCategory.REST_DAY),
        LeaveEntry(staff_id="E02", date=date(2026, 6, 14), lock_level=LeaveLockLevel.REQUESTED, category=LeaveCategory.REST_DAY),
        LeaveEntry(staff_id="E03", date=date(2026, 6, 7), lock_level=LeaveLockLevel.REQUESTED, category=LeaveCategory.REST_DAY),
        LeaveEntry(staff_id="E04", date=date(2026, 6, 19), lock_level=LeaveLockLevel.REQUESTED, category=LeaveCategory.ANNUAL),
        LeaveEntry(staff_id="E05", date=date(2026, 6, 21), lock_level=LeaveLockLevel.REQUESTED, category=LeaveCategory.REST_DAY),
        LeaveEntry(staff_id="E07", date=date(2026, 6, 10), lock_level=LeaveLockLevel.REQUESTED, category=LeaveCategory.REST_DAY),
        LeaveEntry(staff_id="E08", date=date(2026, 6, 14), lock_level=LeaveLockLevel.REQUESTED, category=LeaveCategory.REST_DAY),
        LeaveEntry(staff_id="E09", date=date(2026, 6, 27), lock_level=LeaveLockLevel.REQUESTED, category=LeaveCategory.REST_DAY),
    ]

    return ScheduleRequest(
        period_start=start,
        period_end=end,
        target_shifts=[ShiftType.EVENING],
        staff=staff,
        demands=demands,
        leaves=leaves,
        prior_history=_prior_all_off(staff, start, 7),
        rules=SchedulingRules(
            labor_system=LaborSystem.FLEX_2W,
            cycle_anchor_date=start,
            min_off_days_per_14d=4,
            max_consecutive_work_days=5,
            min_rest_hours_between_shifts=11.0,
            holidays=_weekends(start, end) + [date(2026, 6, 19)],  # 端午節
        ),
        max_solutions=4,
        time_limit_seconds=8.0,
    )


def scenario_2_tight_backup_leader() -> ScheduleRequest:
    """Scenario 2: Only 2 formal leaders with overlapping leaves -> backup leader used strictly minimal times."""
    start = date(2026, 6, 1)
    end = date(2026, 6, 14)

    staff = [
        StaffMember(
            staff_id="E01", name="正式組長甲", home_shift=ShiftType.EVENING,
            formal_leader_shifts=[ShiftType.EVENING], seniority_years=8.0, can_mentor=True,
        ),
        StaffMember(
            staff_id="E02", name="正式組長乙", home_shift=ShiftType.EVENING,
            formal_leader_shifts=[ShiftType.EVENING], seniority_years=6.5, can_mentor=True,
        ),
        StaffMember(
            staff_id="E03", name="候補組長丙", home_shift=ShiftType.EVENING,
            backup_leader_shifts=[ShiftType.EVENING], seniority_years=4.0, can_mentor=True,
        ),
        *[
            StaffMember(
                staff_id=f"E0{i}", name=f"小夜護理師{i}", home_shift=ShiftType.EVENING,
                seniority_years=3.0,
            )
            for i in range(4, 9)
        ],
    ]

    demands = [
        DailyShiftDemand(date=d, shift=ShiftType.EVENING, min_staff=5, max_staff=7, ideal_staff=5)
        for d in daterange(start, end)
    ]

    # On June 5, BOTH formal leaders are on mandatory leave -> backup leader MUST cover June 5 (1 time),
    # and solver should cover all other 13 days with formal leaders (backup_leader_count == 1)!
    leaves = [
        LeaveEntry(staff_id="E01", date=date(2026, 6, 5), lock_level=LeaveLockLevel.MANDATORY, category=LeaveCategory.LONG_LEAVE),
        LeaveEntry(staff_id="E02", date=date(2026, 6, 5), lock_level=LeaveLockLevel.MANDATORY, category=LeaveCategory.LONG_LEAVE),
        LeaveEntry(staff_id="E01", date=date(2026, 6, 9), lock_level=LeaveLockLevel.REQUESTED, category=LeaveCategory.REST_DAY),
        LeaveEntry(staff_id="E02", date=date(2026, 6, 11), lock_level=LeaveLockLevel.REQUESTED, category=LeaveCategory.REST_DAY),
    ]

    return ScheduleRequest(
        period_start=start,
        period_end=end,
        target_shifts=[ShiftType.EVENING],
        staff=staff,
        demands=demands,
        leaves=leaves,
        prior_history=_prior_all_off(staff, start, 7),
        rules=SchedulingRules(
            cycle_anchor_date=start,
            min_off_days_per_14d=4,
            max_consecutive_work_days=5,
            holidays=_weekends(start, end),
        ),
        max_solutions=3,
        time_limit_seconds=6.0,
    )


def scenario_3_cross_month_boundary() -> ScheduleRequest:
    """Scenario 3: Mid-cycle start (cycle anchor 7 days before period_start) + heavy prior-month consecutive runs."""
    start = date(2026, 7, 1)
    end = date(2026, 7, 14)
    anchor = date(2026, 6, 22)  # Fixed 14d cycle starts 9 days before July 1 -> [Jun 22..Jul 5] & [Jul 6..Jul 19]

    staff = [
        StaffMember(
            staff_id=f"E0{i}", name=f"跨月小夜{i}", home_shift=ShiftType.EVENING,
            formal_leader_shifts=[ShiftType.EVENING] if i in (1, 2, 3) else [],
            backup_leader_shifts=[ShiftType.EVENING] if i == 4 else [],
            seniority_years=7.0 - i * 0.5,
        )
        for i in range(1, 9)
    ]

    # Build 9-day prior history (June 22 - June 30):
    # - E01 worked 5 consecutive days right before July 1 (Jun 26..30) -> MUST rest on July 1!
    # - E02 worked 4 consecutive days (Jun 27..30) -> can work July 1 at most 1 day then MUST rest July 2!
    # - E03 worked 8 of 9 days in [Jun 22..30] (only 1 off) -> in remaining 5 days [Jul 1..5] MUST rest >= 3 days!
    prior: list[ExistingAssignment] = []
    prior_dates = daterange(anchor, start - timedelta(days=1))  # 9 days: Jun 22..Jun 30
    for s in staff:
        for idx, pd in enumerate(prior_dates):
            if s.staff_id == "E01":
                worked = idx in (0, 4, 5, 6, 7, 8)  # 5 consec at end (Jun 26..30)
            elif s.staff_id == "E02":
                worked = idx in (0, 1, 5, 6, 7, 8)  # 4 consec at end (Jun 27..30)
            elif s.staff_id == "E03":
                worked = idx != 4  # worked 8 of 9 days in cycle -> only 2 work slots left in Jul 1..5!
            else:
                worked = idx in (0, 1, 3, 4, 6, 7)
            prior.append(
                ExistingAssignment(
                    staff_id=s.staff_id,
                    date=pd,
                    state=CellState.WORK if worked else CellState.OFF,
                    shift=ShiftType.EVENING if worked else None,
                    leave_category=None if worked else LeaveCategory.REST_DAY,
                )
            )

    demands = [
        DailyShiftDemand(date=d, shift=ShiftType.EVENING, min_staff=5, max_staff=7, ideal_staff=5)
        for d in daterange(start, end)
    ]

    return ScheduleRequest(
        period_start=start,
        period_end=end,
        target_shifts=[ShiftType.EVENING],
        staff=staff,
        demands=demands,
        prior_history=prior,
        rules=SchedulingRules(
            cycle_anchor_date=anchor,
            min_off_days_per_14d=4,
            max_consecutive_work_days=5,
            holidays=_weekends(start, end),
        ),
        max_solutions=3,
        time_limit_seconds=6.0,
    )


def scenario_4_infeasible_leave_coordination() -> ScheduleRequest:
    """Scenario 4: Shortage on June 10 due to 2 mandatory + 2 requested leaves out of 8 staff -> triggers MUS & leave coord."""
    start = date(2026, 6, 1)
    end = date(2026, 6, 14)

    staff = [
        StaffMember(
            staff_id=f"E0{i}", name=f"小夜{i}", home_shift=ShiftType.EVENING,
            formal_leader_shifts=[ShiftType.EVENING] if i in (1, 2) else [],
            backup_leader_shifts=[ShiftType.EVENING] if i == 3 else [],
        )
        for i in range(1, 9)  # 8 staff total
    ]
    demands = [
        DailyShiftDemand(date=d, shift=ShiftType.EVENING, min_staff=5, max_staff=7, ideal_staff=5)
        for d in daterange(start, end)
    ]
    # June 10: E04 & E05 MANDATORY off; E06 & E07 REQUESTED off -> only 4 left for min 5!
    leaves = [
        LeaveEntry(staff_id="E04", date=date(2026, 6, 10), lock_level=LeaveLockLevel.MANDATORY, category=LeaveCategory.LONG_LEAVE),
        LeaveEntry(staff_id="E05", date=date(2026, 6, 10), lock_level=LeaveLockLevel.MANDATORY, category=LeaveCategory.LONG_LEAVE),
        LeaveEntry(staff_id="E06", date=date(2026, 6, 10), lock_level=LeaveLockLevel.REQUESTED, category=LeaveCategory.REST_DAY),
        LeaveEntry(staff_id="E07", date=date(2026, 6, 10), lock_level=LeaveLockLevel.REQUESTED, category=LeaveCategory.REST_DAY),
    ]

    return ScheduleRequest(
        period_start=start,
        period_end=end,
        target_shifts=[ShiftType.EVENING],
        staff=staff,
        demands=demands,
        leaves=leaves,
        prior_history=_prior_all_off(staff, start, 7),
        rules=SchedulingRules(
            cycle_anchor_date=start,
            min_off_days_per_14d=4,
            max_consecutive_work_days=5,
            holidays=_weekends(start, end),
        ),
        max_solutions=3,
        time_limit_seconds=6.0,
    )


def scenario_5_cross_shift_with_chain_swap() -> ScheduleRequest:
    """Scenario 5: Evening shortage on June 8 due to 4 MANDATORY leaves (no home leave can fix it!).
    Day shift baseline is imported on-demand; borrowing D01 to Evening leaves Day short (4 < 5),
    so the solver must simultaneously chain-swap D06 (who was OFF) into Day shift AND check 11h rest!"""
    start = date(2026, 6, 1)
    end = date(2026, 6, 14)
    dates = daterange(start, end)

    evening_staff = [
        StaffMember(
            staff_id=f"E0{i}", name=f"小夜{i}", home_shift=ShiftType.EVENING,
            formal_leader_shifts=[ShiftType.EVENING] if i in (1, 2) else [],
            backup_leader_shifts=[ShiftType.EVENING] if i == 3 else [],
        )
        for i in range(1, 9)  # 8 evening staff
    ]
    day_staff = [
        StaffMember(
            staff_id=f"D0{i}", name=f"白班{i}", home_shift=ShiftType.DAY,
            support_shifts=[ShiftType.EVENING] if i in (1, 2) else [],
            formal_leader_shifts=[ShiftType.DAY] if i in (1, 2, 3) else [],
            backup_leader_shifts=[ShiftType.DAY] if i == 4 else [],
        )
        for i in range(1, 9)  # 8 day staff (80 capacity vs 70 demand -> can legally backfill a borrow!)
    ]
    all_staff = evening_staff + day_staff

    demands = [
        DailyShiftDemand(date=d, shift=ShiftType.EVENING, min_staff=5, max_staff=7, ideal_staff=5)
        for d in dates
    ] + [
        DailyShiftDemand(date=d, shift=ShiftType.DAY, min_staff=5, max_staff=7, ideal_staff=5)
        for d in dates
    ]

    # On June 8 (index 7), 4 evening staff have MANDATORY leaves -> only 4 evening staff available (< 5)
    leaves = [
        LeaveEntry(staff_id=f"E0{i}", date=date(2026, 6, 8), lock_level=LeaveLockLevel.MANDATORY, category=LeaveCategory.LONG_LEAVE)
        for i in (5, 6, 7, 8)
    ]

    # Construct valid Day shift baseline (8 staff, >=5 working/day, >=4 off/14d each, max streak <= 5).
    # Specifically on June 8 (d_idx=7): D01..D05 work DAY (exact 5!), D06, D07, D08 are OFF.
    # Also on June 9 (d_idx=8): D01 is OFF (so moving D01 to Evening June 8 satisfies 11h rest!),
    # while D02 works DAY on June 9 (so D02 CANNOT move to Evening June 8: 16-24 -> 08-16 is only 8h < 11h!).
    # D06..D08 each have 5+ off days so pulling one in to backfill Day on June 8 keeps >= 4 off/14d!
    day_off_idx = {
        "D01": {1, 5, 8, 12},        # Works Jun 8 (idx 7), OFF Jun 9 (idx 8) -> legal Evening support!
        "D02": {0, 4, 9, 13},        # Works Jun 8 & Jun 9 -> Evening Jun 8 -> Day Jun 9 violates 11h rest!
        "D03": {2, 6, 10, 13},
        "D04": {3, 6, 11, 0},
        "D05": {1, 4, 10, 12},
        "D06": {2, 5, 7, 9, 11},     # OFF Jun 8 (idx 7), 5 off days -> can backfill Day!
        "D07": {3, 7, 8, 11, 13},    # OFF Jun 8 (idx 7), 5 off days -> can backfill Day!
        "D08": {0, 4, 7, 10, 12},    # OFF Jun 8 (idx 7), 5 off days -> can backfill Day!
    }

    existing: list[ExistingAssignment] = []
    for d_idx, d in enumerate(dates):
        leader_id = "D01" if d_idx not in day_off_idx["D01"] else "D02"
        # On Jun 8 (idx 7), D02 is formal leader too, so if D01 moves to Evening, D02 still covers Day leader!
        if d_idx == 7:
            leader_id = "D02"
        for s in day_staff:
            is_off = d_idx in day_off_idx[s.staff_id]
            existing.append(
                ExistingAssignment(
                    staff_id=s.staff_id,
                    date=d,
                    state=CellState.OFF if is_off else CellState.WORK,
                    shift=None if is_off else ShiftType.DAY,
                    is_leader=(not is_off and s.staff_id == leader_id),
                    leave_category=LeaveCategory.REST_DAY if is_off else None,
                    locked=False,
                    is_external_shift_baseline=True,
                )
            )

    return ScheduleRequest(
        period_start=start,
        period_end=end,
        target_shifts=[ShiftType.EVENING],
        staff=all_staff,
        demands=demands,
        leaves=leaves,
        prior_history=_prior_all_off(all_staff, start, 7),
        existing_assignments=existing,
        rules=SchedulingRules(
            cycle_anchor_date=start,
            min_off_days_per_14d=4,
            max_consecutive_work_days=5,
            min_rest_hours_between_shifts=11.0,
            holidays=_weekends(start, end),
        ),
        max_solutions=3,
        time_limit_seconds=8.0,
    )


ALL_SCENARIOS = {
    "1_normal_month": scenario_1_normal_evening_month,
    "2_tight_backup_leader": scenario_2_tight_backup_leader,
    "3_cross_month_boundary": scenario_3_cross_month_boundary,
    "4_infeasible_leave_coord": scenario_4_infeasible_leave_coordination,
    "5_cross_shift_chain_swap": scenario_5_cross_shift_with_chain_swap,
}
