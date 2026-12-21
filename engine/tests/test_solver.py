"""End-to-end solver tests across all 5 hospital scenarios + coordination feedback loop."""

from datetime import date

from scheduler_engine.models import (
    CellState,
    CoordinationDecision,
    CoordinationFeedback,
    CoordinationType,
    ScheduleStatus,
    ShiftType,
    SolverOutcomeStatus,
)
from scheduler_engine.scenarios import (
    scenario_1_normal_evening_month,
    scenario_2_tight_backup_leader,
    scenario_3_cross_month_boundary,
    scenario_4_infeasible_leave_coordination,
    scenario_5_cross_shift_with_chain_swap,
)
from scheduler_engine.solver import solve_schedule


def test_scenario_1_normal_month_produces_multiple_distinct_adoptable_solutions():
    req = scenario_1_normal_evening_month()
    res = solve_schedule(req)

    assert res.outcome in (SolverOutcomeStatus.OPTIMAL, SolverOutcomeStatus.FEASIBLE)
    assert len(res.solutions) >= 3
    for sol in res.solutions:
        assert sol.validation.passed is True
        assert sol.status == ScheduleStatus.ADOPTABLE
        assert sol.metrics.backup_leader_count == 0  # 3 formal leaders should avoid backup completely
        assert sol.metrics.pending_coordination_count == 0
        for sm in sol.validation.staff_summaries:
            assert sm.max_consecutive_work <= 5

    # Verify solutions are structurally distinct
    sigs = [
        {(a.staff_id, a.date, a.shift) for a in sol.assignments if a.state == CellState.WORK}
        for sol in res.solutions
    ]
    for i in range(len(sigs)):
        for j in range(i + 1, len(sigs)):
            assert len(sigs[i].symmetric_difference(sigs[j])) >= 4


def test_scenario_2_tight_backup_leader_minimized_globally():
    req = scenario_2_tight_backup_leader()
    res = solve_schedule(req)

    assert res.outcome in (SolverOutcomeStatus.OPTIMAL, SolverOutcomeStatus.FEASIBLE)
    assert len(res.solutions) >= 1
    best = res.solutions[0]
    assert best.validation.passed is True
    assert best.status == ScheduleStatus.ADOPTABLE
    # Only June 5 has both formal leaders on mandatory leave -> backup leader should be used EXACTLY once!
    assert best.metrics.backup_leader_count == 1
    june5_leaders = [
        a for a in best.assignments if a.date == date(2026, 6, 5) and a.is_leader
    ]
    assert len(june5_leaders) == 1
    assert june5_leaders[0].staff_id == "E03"
    assert june5_leaders[0].is_backup_leader is True


def test_scenario_3_cross_month_boundary_honors_prior_streaks_and_cycle():
    req = scenario_3_cross_month_boundary()
    res = solve_schedule(req)

    assert res.outcome in (SolverOutcomeStatus.OPTIMAL, SolverOutcomeStatus.FEASIBLE)
    sol = res.solutions[0]
    assert sol.validation.passed is True
    assert sol.status == ScheduleStatus.ADOPTABLE

    # E01 worked Jun 26..30 (5 consecutive) -> MUST be OFF on Jul 1!
    e01_jul1 = next(a for a in sol.assignments if a.staff_id == "E01" and a.date == date(2026, 7, 1))
    assert e01_jul1.state == CellState.OFF

    # E03 worked 8 of 9 days in [Jun 22..30] -> in [Jul 1..5] can work at most 2 days (so >= 3 off in Jul 1..5)!
    e03_first5_work = sum(
        1
        for a in sol.assignments
        if a.staff_id == "E03"
        and date(2026, 7, 1) <= a.date <= date(2026, 7, 5)
        and a.state == CellState.WORK
    )
    assert e03_first5_work <= 2


def test_scenario_4_infeasible_diagnosis_and_coordination_feedback_loop():
    req = scenario_4_infeasible_leave_coordination()
    res = solve_schedule(req)

    # Strict stage proves INFEASIBLE
    assert res.outcome == SolverOutcomeStatus.INFEASIBLE
    assert res.diagnosis is not None
    assert date(2026, 6, 10) in res.diagnosis.conflict_dates
    assert res.diagnosis.needs_external_shift_import is True

    # Stage 2 produces a NEEDS_COORDINATION leave-adjustment candidate touching only 1 requested leave
    assert len(res.solutions) >= 1
    cand = res.solutions[0]
    assert cand.status == ScheduleStatus.NEEDS_COORDINATION
    assert cand.validation.passed is True
    assert cand.metrics.leave_adjustment_count == 1
    ci = cand.coordination_items[0]
    assert ci.type == CoordinationType.LEAVE_ADJUSTMENT
    assert ci.date == date(2026, 6, 10)
    # Must NEVER touch E04 or E05 (mandatory leaves!)
    assert ci.staff_id in ("E06", "E07")

    # Feedback Loop Test 1: User REJECTS the proposed nurse -> solver must propose the OTHER requested-leave nurse!
    rejected_staff = ci.staff_id
    other_staff = "E07" if rejected_staff == "E06" else "E06"
    req_rejected = req.model_copy(
        update={
            "coordination_feedbacks": [
                CoordinationFeedback(
                    coordination_id=ci.coordination_id,
                    type=CoordinationType.LEAVE_ADJUSTMENT,
                    staff_id=rejected_staff,
                    date=date(2026, 6, 10),
                    to_shift=ShiftType.EVENING,
                    decision=CoordinationDecision.REJECTED,
                )
            ]
        }
    )
    res_rej = solve_schedule(req_rejected)
    assert len(res_rej.solutions) >= 1
    ci2 = res_rej.solutions[0].coordination_items[0]
    assert ci2.staff_id == other_staff

    # Feedback Loop Test 2: User APPROVES the coordination -> strict Stage 1 now succeeds with ADOPTABLE!
    req_approved = req.model_copy(
        update={
            "coordination_feedbacks": [
                CoordinationFeedback(
                    coordination_id=ci.coordination_id,
                    type=CoordinationType.LEAVE_ADJUSTMENT,
                    staff_id=rejected_staff,
                    date=date(2026, 6, 10),
                    to_shift=ShiftType.EVENING,
                    decision=CoordinationDecision.APPROVED,
                )
            ]
        }
    )
    res_app = solve_schedule(req_approved)
    assert res_app.outcome in (SolverOutcomeStatus.OPTIMAL, SolverOutcomeStatus.FEASIBLE)
    assert res_app.solutions[0].status == ScheduleStatus.ADOPTABLE
    assert res_app.solutions[0].metrics.pending_coordination_count == 0


def test_scenario_5_cross_shift_support_with_chain_swap_and_rest_hours():
    req = scenario_5_cross_shift_with_chain_swap()
    res = solve_schedule(req)

    # Strict home-only is INFEASIBLE (4 mandatory leaves on June 8)
    assert res.outcome == SolverOutcomeStatus.INFEASIBLE
    assert res.diagnosis is not None
    assert res.diagnosis.needs_external_shift_import is False  # Day shift baseline already imported!

    # Stage 2 cross-shift solution borrows D01 (NOT D02, because D02 works Day on June 9 -> 8h rest < 11h!)
    # AND simultaneously chain-swaps D06 or D07 into Day shift on June 8 to keep Day shift at 5 staff!
    cross_sols = [s for s in res.solutions if s.metrics.cross_shift_support_count >= 1]
    assert len(cross_sols) >= 1
    sol = cross_sols[0]
    assert sol.validation.passed is True
    assert sol.status == ScheduleStatus.NEEDS_COORDINATION

    cross_items = [c for c in sol.coordination_items if c.type == CoordinationType.CROSS_SHIFT_SUPPORT]
    chain_items = [c for c in sol.coordination_items if c.type == CoordinationType.CHAIN_SWAP]
    assert len(cross_items) == 1
    assert cross_items[0].staff_id == "D01"
    assert cross_items[0].date == date(2026, 6, 8)
    assert len(chain_items) >= 1
    assert any(c.date == date(2026, 6, 8) and c.staff_id in ("D06", "D07", "D08") for c in chain_items)
    # Related items should be cross-linked!
    assert len(cross_items[0].related_items) >= 1


def test_external_shift_protected_even_without_explicit_external_demands():
    """Even if user imports Day shift baseline WITHOUT specifying Day shift demands,
    solver & validator must still protect Day shift from losing headcount or Leader!"""
    req = scenario_5_cross_shift_with_chain_swap()
    # Strip all DAY demands so only EVENING demands exist
    evening_only_demands = [dm for dm in req.demands if dm.shift == ShiftType.EVENING]
    req_no_ext_demands = req.model_copy(update={"demands": evening_only_demands})

    res = solve_schedule(req_no_ext_demands)
    cross_sols = [s for s in res.solutions if s.metrics.cross_shift_support_count >= 1]
    assert len(cross_sols) >= 1
    sol = cross_sols[0]
    assert sol.validation.passed is True
    # Day shift on June 8 MUST still have >= 5 staff and 1 leader (meaning a chain-swap backfill occurred!)
    day_june8 = [
        a for a in sol.assignments if a.date == date(2026, 6, 8) and a.state == CellState.WORK and a.shift == ShiftType.DAY
    ]
    assert len(day_june8) >= 5
    assert sum(1 for a in day_june8 if a.is_leader) == 1
    chain_items = [c for c in sol.coordination_items if c.type == CoordinationType.CHAIN_SWAP]
    assert len(chain_items) >= 1

