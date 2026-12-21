"""Unit tests for the independent schedule validator (Stage 3)."""

from datetime import date, timedelta

import pytest

from scheduler_engine.models import (
    CellState,
    CoordinationDecision,
    CoordinationFeedback,
    CoordinationItem,
    CoordinationType,
    DailyShiftDemand,
    ExistingAssignment,
    LaborSystem,
    LeaveCategory,
    LeaveEntry,
    LeaveLockLevel,
    ScheduleAssignment,
    ScheduleRequest,
    ScheduleStatus,
    SchedulingRules,
    ShiftType,
    StaffMember,
)
from scheduler_engine.validator import daterange, validate_schedule


def _make_base_staff(n: int = 7) -> list[StaffMember]:
    staff = []
    for i in range(n):
        sid = f"E{i+1}"
        staff.append(
            StaffMember(
                staff_id=sid,
                name=f"小夜{i+1}",
                home_shift=ShiftType.EVENING,
                formal_leader_shifts=[ShiftType.EVENING] if i in (0, 1) else [],
                backup_leader_shifts=[ShiftType.EVENING] if i == 2 else [],
                seniority_years=6.0 - i * 0.7,
                can_work_independently=(i < n - 1),
                can_mentor=(i < 3),
                is_junior=(i == n - 1),
            )
        )
    return staff


def _make_prior_off(staff: list[StaffMember], period_start: date, days: int = 5) -> list[ExistingAssignment]:
    hist = []
    for s in staff:
        for k in range(1, days + 1):
            hist.append(
                ExistingAssignment(
                    staff_id=s.staff_id,
                    date=period_start - timedelta(days=k),
                    state=CellState.OFF,
                    leave_category=LeaveCategory.REST_DAY,
                )
            )
    return hist


def _make_14d_valid_schedule(staff: list[StaffMember], start: date) -> list[ScheduleAssignment]:
    """Construct a valid 14-day schedule for 7 staff, 5/day, each works 10d and rests 4d, max streak 3."""
    dates = daterange(start, start + timedelta(days=13))
    # Off pattern per staff index (each has 4 off days, max streak <= 3, exactly 2 off per day -> 5 working/day)
    # 7 staff * 4 off = 28 off slots = 14 days * 2 off/day!
    off_days_by_idx = {
        0: {0, 4, 8, 12},
        1: {1, 5, 9, 13},
        2: {2, 6, 10, 13},
        3: {3, 7, 11, 0},
        4: {1, 4, 8, 11},
        5: {2, 5, 9, 12},
        6: {3, 6, 7, 10},
    }
    assignments: list[ScheduleAssignment] = []
    for d_idx, d in enumerate(dates):
        # Pick leader: E1 if working else E2
        leader_id = "E1" if d_idx not in off_days_by_idx[0] else "E2"
        for s_idx, s in enumerate(staff):
            if d_idx in off_days_by_idx[s_idx]:
                assignments.append(
                    ScheduleAssignment(
                        staff_id=s.staff_id,
                        date=d,
                        state=CellState.OFF,
                        leave_category=LeaveCategory.REGULAR_OFF if d_idx in (0, 1, 2, 3, 7, 8, 9, 10) else LeaveCategory.REST_DAY,
                    )
                )
            else:
                assignments.append(
                    ScheduleAssignment(
                        staff_id=s.staff_id,
                        date=d,
                        state=CellState.WORK,
                        shift=ShiftType.EVENING,
                        is_leader=(s.staff_id == leader_id),
                    )
                )
    return assignments


def test_valid_14d_schedule_is_adoptable():
    start = date(2026, 5, 4)  # Monday
    end = date(2026, 5, 17)
    staff = _make_base_staff(7)
    demands = [
        DailyShiftDemand(date=d, shift=ShiftType.EVENING, min_staff=5, max_staff=7, ideal_staff=5)
        for d in daterange(start, end)
    ]
    req = ScheduleRequest(
        period_start=start,
        period_end=end,
        target_shifts=[ShiftType.EVENING],
        staff=staff,
        demands=demands,
        prior_history=_make_prior_off(staff, start, 5),
        rules=SchedulingRules(
            labor_system=LaborSystem.FLEX_2W,
            cycle_anchor_date=start,
            min_off_days_per_14d=4,
            max_consecutive_work_days=5,
            holidays=[date(2026, 5, 9), date(2026, 5, 10), date(2026, 5, 16), date(2026, 5, 17)],
        ),
    )
    assignments = _make_14d_valid_schedule(staff, start)
    report = validate_schedule(req, assignments)
    assert report.passed is True
    assert report.status == ScheduleStatus.ADOPTABLE
    assert report.error_count == 0
    assert report.warning_count == 0
    for sm in report.staff_summaries:
        assert sm.total_work_days == 10
        assert sm.total_off_days == 4
        assert sm.max_consecutive_work <= 3


def test_missing_prior_history_marks_incomplete_warning():
    start = date(2026, 5, 4)
    end = date(2026, 5, 17)
    staff = _make_base_staff(7)
    demands = [
        DailyShiftDemand(date=d, shift=ShiftType.EVENING, min_staff=5, max_staff=7)
        for d in daterange(start, end)
    ]
    req = ScheduleRequest(
        period_start=start,
        period_end=end,
        staff=staff,
        demands=demands,
        prior_history=[],  # missing!
        rules=SchedulingRules(cycle_anchor_date=start),
    )
    report = validate_schedule(req, _make_14d_valid_schedule(staff, start))
    assert report.passed is True
    assert report.status == ScheduleStatus.INCOMPLETE
    assert any(v.code == "MISSING_PRIOR_HISTORY" for v in report.violations)


def test_cross_month_consecutive_work_and_exact_streak_counting():
    start = date(2026, 5, 4)
    end = date(2026, 5, 17)
    staff = [_make_base_staff(1)[0]]
    demands = [
        DailyShiftDemand(date=d, shift=ShiftType.EVENING, min_staff=0, max_staff=2, require_leader=False)
        for d in daterange(start, end)
    ]
    # Prior history: worked 3 days immediately before period_start (May 1, 2, 3)
    prior = [
        ExistingAssignment(staff_id="E1", date=date(2026, 4, 29), state=CellState.OFF),
        ExistingAssignment(staff_id="E1", date=date(2026, 4, 30), state=CellState.OFF),
        ExistingAssignment(staff_id="E1", date=date(2026, 5, 1), state=CellState.WORK, shift=ShiftType.EVENING),
        ExistingAssignment(staff_id="E1", date=date(2026, 5, 2), state=CellState.WORK, shift=ShiftType.EVENING),
        ExistingAssignment(staff_id="E1", date=date(2026, 5, 3), state=CellState.WORK, shift=ShiftType.EVENING),
    ]
    # Period: May 4, 5 (total 5 streak = legal, streak5=1, streak4=0), May 6 OFF,
    # May 7..10 WORK (4 streak = streak4=1), May 11 OFF, May 12..15 WORK (4 streak = streak4=2), May 16..17 OFF
    work_days_valid = {0, 1, 3, 4, 5, 6, 8, 9, 10, 11}  # 10 work, 4 off
    req = ScheduleRequest(
        period_start=start,
        period_end=end,
        staff=staff,
        demands=demands,
        prior_history=prior,
        rules=SchedulingRules(cycle_anchor_date=start, min_off_days_per_14d=4, max_consecutive_work_days=5),
    )
    assignments = [
        ScheduleAssignment(
            staff_id="E1",
            date=start + timedelta(days=i),
            state=CellState.WORK if i in work_days_valid else CellState.OFF,
            shift=ShiftType.EVENING if i in work_days_valid else None,
        )
        for i in range(14)
    ]
    report = validate_schedule(req, assignments)
    assert report.passed is True
    sm = report.staff_summaries[0]
    assert sm.max_consecutive_work == 5
    assert sm.streak5_count == 1
    assert sm.streak4_count == 2  # the 5-day streak must NOT be double counted as streak4!

    # Now make May 6 WORK as well -> 6-day cross-month streak (May 1..6) -> must FAIL!
    assignments[2] = ScheduleAssignment(
        staff_id="E1", date=start + timedelta(days=2), state=CellState.WORK, shift=ShiftType.EVENING
    )
    # Free up May 15 to keep 10 work / 4 off
    assignments[11] = ScheduleAssignment(staff_id="E1", date=start + timedelta(days=11), state=CellState.OFF)
    report_fail = validate_schedule(req, assignments)
    assert report_fail.passed is False
    assert any(v.code == "MAX_CONSECUTIVE_WORK_EXCEEDED" for v in report_fail.violations)


def test_statutory_leave_types_annual_cannot_substitute_regular_off():
    start = date(2026, 5, 4)
    end = date(2026, 5, 17)
    staff = [_make_base_staff(1)[0]]
    demands = [
        DailyShiftDemand(date=d, shift=ShiftType.EVENING, min_staff=0, max_staff=2, require_leader=False)
        for d in daterange(start, end)
    ]
    req = ScheduleRequest(
        period_start=start,
        period_end=end,
        staff=staff,
        demands=demands,
        prior_history=_make_prior_off(staff, start, 5),
        rules=SchedulingRules(
            labor_system=LaborSystem.FLEX_2W,
            cycle_anchor_date=start,
            min_off_days_per_14d=4,
            enforce_statutory_leave_types=True,
        ),
    )
    # 10 work + 4 off, BUT 3 of the 4 off are ANNUAL and only 1 is REGULAR_OFF -> violates FLEX_2W!
    off_map = {
        3: LeaveCategory.REGULAR_OFF,
        6: LeaveCategory.ANNUAL,
        10: LeaveCategory.ANNUAL,
        13: LeaveCategory.ANNUAL,
    }
    assignments = [
        ScheduleAssignment(
            staff_id="E1",
            date=start + timedelta(days=i),
            state=CellState.OFF if i in off_map else CellState.WORK,
            shift=None if i in off_map else ShiftType.EVENING,
            leave_category=off_map.get(i),
        )
        for i in range(14)
    ]
    report = validate_schedule(req, assignments)
    assert report.passed is False
    assert any(v.code == "STATUTORY_REG_REST_VIOLATED" for v in report.violations)


def test_leaves_pending_coordination_and_inter_shift_rest():
    start = date(2026, 5, 4)
    end = date(2026, 5, 7)
    s1 = StaffMember(
        staff_id="D1",
        name="白班1",
        home_shift=ShiftType.DAY,
        support_shifts=[ShiftType.EVENING],
        formal_leader_shifts=[ShiftType.DAY, ShiftType.EVENING],
    )
    demands = [
        DailyShiftDemand(date=d, shift=ShiftType.EVENING, min_staff=0, max_staff=2, require_leader=False)
        for d in daterange(start, end)
    ]
    req = ScheduleRequest(
        period_start=start,
        period_end=end,
        target_shifts=[ShiftType.EVENING],
        staff=[s1],
        demands=demands,
        leaves=[
            LeaveEntry(staff_id="D1", date=date(2026, 5, 4), lock_level=LeaveLockLevel.MANDATORY, category=LeaveCategory.LONG_LEAVE),
            LeaveEntry(staff_id="D1", date=date(2026, 5, 5), lock_level=LeaveLockLevel.REQUESTED, category=LeaveCategory.REST_DAY),
        ],
        prior_history=_make_prior_off([s1], start, 5),
        rules=SchedulingRules(cycle_anchor_date=start, min_rest_hours_between_shifts=11.0),
    )
    # May 4 OFF (mandatory), May 5 WORK EVENING (pending coord for requested leave + cross-shift),
    # May 6 WORK DAY (EVENING 16:00-24:00 -> DAY 08:00-16:00 = only 8h rest -> VIOLATION!), May 7 OFF
    coord = CoordinationItem(
        coordination_id="C1",
        type=CoordinationType.CROSS_SHIFT_SUPPORT,
        reason="缺人",
        staff_id="D1",
        staff_name="白班1",
        date=date(2026, 5, 5),
        original_arrangement="畫假",
        proposed_arrangement="支援小夜",
        decision=CoordinationDecision.PENDING,
    )
    assignments = [
        ScheduleAssignment(staff_id="D1", date=date(2026, 5, 4), state=CellState.OFF),
        ScheduleAssignment(
            staff_id="D1",
            date=date(2026, 5, 5),
            state=CellState.WORK,
            shift=ShiftType.EVENING,
            is_pending_coordination=True,
            coordination_id="C1",
        ),
        ScheduleAssignment(staff_id="D1", date=date(2026, 5, 6), state=CellState.WORK, shift=ShiftType.DAY),
        ScheduleAssignment(staff_id="D1", date=date(2026, 5, 7), state=CellState.OFF),
    ]
    report = validate_schedule(req, assignments, [coord])
    assert report.passed is False
    assert any(v.code == "MIN_REST_HOURS_VIOLATED" for v in report.violations)
    # Fix May 6 to OFF -> now only pending coordination remains -> status must be NEEDS_COORDINATION!
    assignments[2] = ScheduleAssignment(staff_id="D1", date=date(2026, 5, 6), state=CellState.OFF)
    report2 = validate_schedule(req, assignments, [coord])
    assert report2.passed is True
    assert report2.status == ScheduleStatus.NEEDS_COORDINATION


def test_experience_and_mentoring_rules():
    start = date(2026, 5, 4)
    end = date(2026, 5, 4)
    staff = [
        StaffMember(
            staff_id="L1", name="組長", home_shift=ShiftType.EVENING,
            formal_leader_shifts=[ShiftType.EVENING], can_work_independently=True, can_mentor=True
        ),
        StaffMember(
            staff_id="J1", name="新人1", home_shift=ShiftType.EVENING,
            can_work_independently=False, is_junior=True
        ),
        StaffMember(
            staff_id="J2", name="新人2", home_shift=ShiftType.EVENING,
            can_work_independently=False, is_junior=True
        ),
    ]
    demands = [
        DailyShiftDemand(
            date=start,
            shift=ShiftType.EVENING,
            min_staff=3,
            max_staff=3,
            min_independent_staff=1,
            max_junior_staff=2,
            min_mentors_per_junior=0.5,
            leader_can_mentor=False,  # Leader cannot also mentor!
        )
    ]
    req = ScheduleRequest(
        period_start=start,
        period_end=end,
        staff=staff,
        demands=demands,
        prior_history=_make_prior_off(staff, start, 5),
        rules=SchedulingRules(cycle_anchor_date=start, min_off_days_per_14d=0),
    )
    assignments = [
        ScheduleAssignment(staff_id="L1", date=start, state=CellState.WORK, shift=ShiftType.EVENING, is_leader=True),
        ScheduleAssignment(staff_id="J1", date=start, state=CellState.WORK, shift=ShiftType.EVENING),
        ScheduleAssignment(staff_id="J2", date=start, state=CellState.WORK, shift=ShiftType.EVENING),
    ]
    report = validate_schedule(req, assignments)
    assert report.passed is False
    assert any(v.code == "INSUFFICIENT_MENTORS" for v in report.violations)
