from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from scheduler_engine.api import create_app
from scheduler_engine.models import (
    CellState, CoordinationFeedback, CoordinationType, DailyShiftDemand, ExistingAssignment,
    LaborSystem, LeaveCategory, LeaveEntry, ScheduleAssignment, ScheduleRequest,
    ScheduleStatus, SchedulingRules, ShiftType, StaffMember,
)
from scheduler_engine.scenarios import scenario_5_cross_shift_with_chain_swap
from scheduler_engine.solver import solve_schedule
from scheduler_engine.validator import validate_schedule

START = date(2026, 6, 1)
DAY = ShiftType.DAY


def simple(days=1):
    return ScheduleRequest(
        period_start=START, period_end=START + timedelta(days=days-1), target_shifts=[DAY],
        staff=[StaffMember(staff_id="A", name="A", home_shift=DAY)],
        demands=[DailyShiftDemand(date=START + timedelta(days=i), shift=DAY,
                                  min_staff=0, max_staff=0, require_leader=False) for i in range(days)],
        prior_history=[ExistingAssignment(staff_id="A", date=START-timedelta(days=i), state="OFF",
                                          leave_category="REST_DAY") for i in range(1, 6)],
        rules=SchedulingRules(cycle_anchor_date=START), max_solutions=1, time_limit_seconds=2,
    )


def cell(i=0, work=False, **kwargs):
    return ScheduleAssignment(staff_id="A", date=START+timedelta(days=i),
                              state="WORK" if work else "OFF", shift=DAY if work else None, **kwargs)


def codes(req, cells):
    return {v.code for v in validate_schedule(req, cells).violations}


@pytest.mark.parametrize("work", [True, False])
def test_duplicate_cell(work):
    assert "CONFLICTING_CELL_STATES" in codes(simple(), [cell(), cell(work=work)])


@pytest.mark.parametrize("level", ["MANDATORY", "REQUESTED"])
def test_leave_tampering(level):
    req = simple()
    req.leaves = [LeaveEntry(staff_id="A", date=START, lock_level=level, category="ANNUAL")]
    assert "LEAVE_CATEGORY_TAMPERED" in codes(req, [cell(leave_category="REGULAR_OFF")])


@pytest.mark.parametrize("system", list(LaborSystem))
def test_statutory_solver(system):
    req = simple(28)
    req.rules.enforce_statutory_leave_types = True
    req.rules.labor_system = system
    req.existing_assignments = [ExistingAssignment(staff_id="A", date=START, state="OFF",
                                                  leave_category="ANNUAL", locked=True)]
    req.leaves = [LeaveEntry(staff_id="A", date=START+timedelta(days=1), lock_level="MANDATORY",
                             category="REST_DAY")]
    sol = solve_schedule(req).solutions[0]
    assert sol.status == ScheduleStatus.ADOPTABLE
    cats = [a.leave_category for a in sol.assignments]
    assert cats[:2] == [LeaveCategory.ANNUAL, LeaveCategory.REST_DAY]
    assert cats.count(LeaveCategory.REGULAR_OFF) >= 4


def test_impossible_partial_window():
    req = simple(6)
    req.rules.enforce_statutory_leave_types = True
    req.rules.labor_system = LaborSystem.STANDARD
    req.leaves = [LeaveEntry(staff_id="A", date=START, lock_level="MANDATORY", category="ANNUAL")]
    for dm in req.demands[1:]:
        dm.min_staff = dm.max_staff = 1
    assert "STATUTORY_REG_REST_VIOLATED" in codes(req, [cell()] + [cell(i, True) for i in range(1, 6)])
    assert not solve_schedule(req).solutions


@pytest.mark.parametrize("four_weeks", [True, False])
def test_missing_history(four_weeks):
    req = simple()
    if four_weeks:
        req.rules.cycle_anchor_date = START - timedelta(days=18)
        req.rules.labor_system = LaborSystem.FLEX_4W
        req.rules.enforce_statutory_leave_types = True
    else:
        req.prior_history[0].state = CellState.UNASSIGNED
    assert "MISSING_PRIOR_HISTORY" in codes(req, [cell()])
    assert validate_schedule(req, [cell()]).incomplete_checks


def test_missing_shift_definition():
    req = simple()
    req.prior_history[0] = ExistingAssignment(staff_id="A", date=START-timedelta(days=1),
                                              state="WORK", shift="NIGHT")
    del req.shift_definitions[ShiftType.NIGHT]
    assert "MISSING_SHIFT_DEFINITION" in codes(req, [cell(work=True)])


def test_missing_demand():
    req = simple()
    req.demands.clear()
    assert "NO_DEMANDS_IN_PERIOD" in codes(req, [cell()])


@pytest.mark.parametrize("mandatory", [True, False])
def test_conditional_conflict(mandatory):
    req = simple()
    req.demands[0].max_staff = 1
    if mandatory:
        req.leaves = [LeaveEntry(staff_id="A", date=START, lock_level="MANDATORY")]
    else:
        req.existing_assignments = [ExistingAssignment(staff_id="A", date=START, state="OFF", locked=True)]
    req.coordination_feedbacks = [CoordinationFeedback(
        coordination_id="x", staff_id="B", date=START, decision="CONDITIONAL", type="LEAVE_ADJUSTMENT",
        condition_assignments=[ExistingAssignment(staff_id="A", date=START, state="WORK", shift=DAY)])]
    assert not validate_schedule(req, [cell(work=True)]).passed
    assert not solve_schedule(req).solutions


@pytest.mark.parametrize("implicit", [False, True])
def test_approved_chain(implicit):
    req = scenario_5_cross_shift_with_chain_swap()
    req.max_solutions = 1
    req.time_limit_seconds = 3
    if implicit:
        req.demands = [dm for dm in req.demands if dm.shift != DAY]
    first = solve_schedule(req).solutions[0]
    for kind in (CoordinationType.CROSS_SHIFT_SUPPORT, CoordinationType.CHAIN_SWAP):
        item = next(c for c in first.coordination_items if c.type == kind)
        assert item.staff_id in item.coordination_id and item.date.isoformat() in item.coordination_id
        req.coordination_feedbacks.append(CoordinationFeedback(
            coordination_id=item.coordination_id, staff_id=item.staff_id, date=item.date,
            type=kind, decision="APPROVED", to_shift=DAY if kind == CoordinationType.CHAIN_SWAP else ShiftType.EVENING))
        sol = solve_schedule(req).solutions[0]
        assert len(sol.assignments) == 224
        if kind == CoordinationType.CROSS_SHIFT_SUPPORT:
            assert "UNAPPROVED_CHAIN_SWAP" in codes(req, [a.model_copy(update={
                "is_pending_coordination": False, "coordination_id": None}) for a in sol.assignments])
    assert sol.status == ScheduleStatus.ADOPTABLE
    assert not sol.coordination_items
    assert sol.metrics.total_streak4_count == sum(sm.streak4_count for sm in sol.validation.staff_summaries)
    assert sol.metrics.total_streak5_count == sum(sm.streak5_count for sm in sol.validation.staff_summaries)
    actual = {(a.staff_id, a.date): a for a in sol.assignments}
    assert sol.metrics.baseline_changes == sum(
        (a.state, a.shift, a.is_leader) != (base.state, base.shift, base.is_leader)
        for base in req.existing_assignments if (a := actual[(base.staff_id, base.date)]))


def test_legacy_feedback_collision(tmp_path):
    client = TestClient(create_app(str(tmp_path/"test.db"), web_mode=False))
    project = client.post("/api/projects/create-monthly", json={
        "year_month": "2026-06", "staff_names": ["A", "B"]}).json()
    forged = client.post(f"/api/projects/{project['project_id']}/coordination/feedback", json={
        "auto_re_solve": False, "feedback": dict(
            coordination_id="COORD-LEAVE_ADJUSTMENT-E01-2026-06-01-EVENING", type="LEAVE_ADJUSTMENT",
            staff_id="E02", date=START.isoformat(), decision="APPROVED")})
    assert forged.status_code == 400
    for sid, decision in [("E01", "REJECTED"), ("E02", "CONDITIONAL"), ("E02", "APPROVED")]:
        result = client.post(f"/api/projects/{project['project_id']}/coordination/feedback", json={
            "auto_re_solve": False, "feedback": dict(coordination_id="001", type="LEAVE_ADJUSTMENT",
                staff_id=sid, date=START.isoformat(), decision=decision)}).json()
    assert [f["decision"] for f in result["project"]["request"]["coordination_feedbacks"]] == ["REJECTED", "APPROVED"]


@pytest.mark.parametrize("nursing", [True, False])
def test_monthly_toggles(tmp_path, nursing):
    client = TestClient(create_app(str(tmp_path/"test.db"), web_mode=False))
    req = client.post("/api/projects/create-monthly", json={
        "year_month": "2026-06", "staff_names": ["A", "B"], "min_staff": 1, "max_staff": 1,
        "preset_mode": "nursing" if nursing else "general", "enable_mentoring": nursing,
        "avoid_long_streaks": False, "fair_holidays": False, "enforce_statutory_leave_types": True,
        "enable_coordination_search": False}).json()["request"]
    assert req["rules"]["enforce_statutory_leave_types"] and not req["enable_coordination_search"]
    assert all(not w for name, w in req["rules"]["weights"].items() if name.startswith(("streak", "holiday")))
    for dm in req["demands"]:
        assert dm["require_leader"] == nursing
        assert dm["min_mentors_per_junior"] == (0.5 if nursing else 0)
        assert dm["max_junior_staff"] == (1 if nursing else None)
    if not nursing:
        model = ScheduleRequest.model_validate(req)
        model.max_solutions = 1
        assert solve_schedule(model).solutions[0].status == ScheduleStatus.ADOPTABLE


def test_admin_no_default(tmp_path, monkeypatch):
    monkeypatch.delenv("SCHEDULER_ADMIN_SECRET", raising=False)
    client = TestClient(create_app(str(tmp_path/"test.db"), web_mode=True))
    assert client.get("/api/admin/orders", headers={"X-Admin-Secret": "admin1234"}).status_code == 401



def test_optional_leaders_and_fractional_mentoring():
    req = simple()
    req.staff[0].formal_leader_shifts = [DAY]
    req.staff[0].can_mentor = True
    req.staff.append(StaffMember(staff_id="B", name="B", home_shift=DAY,
                                 formal_leader_shifts=[DAY], is_junior=True))
    dm = req.demands[0]
    dm.leader_included_in_count = False
    a = cell(work=True, is_leader=True)
    b = a.model_copy(update={"staff_id": "B"})
    assert "MULTIPLE_LEADERS" in codes(req, [a, b])
    dm.leader_included_in_count = True
    dm.min_staff = dm.max_staff = 2
    dm.min_mentors_per_junior = 1.001
    assert not solve_schedule(req).solutions


def test_untrusted_flags_and_multiple_shifts():
    req = simple()
    req.staff[0].formal_leader_shifts = [DAY]
    req.rules.allow_multiple_shifts_per_day = True
    assert "INVALID_BACKUP_LEADER" in codes(req, [cell(work=True, is_leader=True, is_backup_leader=True)])
    assert "UNTRACKED_COORDINATION" in codes(req, [cell(work=True, is_pending_coordination=True)])
    assert "MULTIPLE_SHIFTS_SAME_DAY" in codes(req, [cell(work=True), cell(work=True)])


def test_missing_or_duplicate_daily_demand():
    req = simple(2)
    req.demands[1] = req.demands[0]
    assert {"MISSING_DEMAND", "DUPLICATE_DEMAND"} <= codes(req, [cell(), cell(1)])


def test_server_recomputes_metrics_rejects_conflicts_and_marks_stale(tmp_path):
    client = TestClient(create_app(str(tmp_path/"test.db"), web_mode=False))
    req = simple()
    project = client.post("/api/projects", json={"name": "test", "request": req.model_dump(mode="json")}).json()
    path = "/api/projects/" + project["project_id"]
    sol = client.post(path+"/solve").json()["solutions"][0]
    sol["metrics"]["work_days_max"] = 999
    sol["metrics"]["objective_score"] = 999
    official = client.post(path+"/confirm", json={"solution": sol}).json()["official_schedule"]
    assert official["metrics"]["work_days_max"] == 0
    assert official["metrics"]["objective_score"] != 999
    sol["assignments"].append(cell(work=True).model_dump(mode="json"))
    for route in ("/confirm", "/export/excel"):
        assert client.post(path+route, json={"solution": sol}).status_code == 400
    req.demands[0].max_staff = 1
    updated = client.put(path, json={"request": req.model_dump(mode="json")}).json()
    assert updated["latest_solve_stale"]
    assert client.get(path).json()["latest_solve_stale"]


def test_prior_statutory_capacity_and_fixed_category():
    req = simple()
    req.rules.enforce_statutory_leave_types = True
    req.rules.labor_system = LaborSystem.STANDARD
    req.rules.cycle_anchor_date = START - timedelta(days=6)
    req.prior_history.append(ExistingAssignment(staff_id="A", date=START-timedelta(days=6),
                                                state="OFF", leave_category="ANNUAL"))
    for p in req.prior_history[:5]:
        p.leave_category = LeaveCategory.ANNUAL
    assert not solve_schedule(req).solutions
    req.prior_history[0].leave_category = LeaveCategory.REST_DAY
    sol = solve_schedule(req).solutions[0]
    assert sol.assignments[0].leave_category == LeaveCategory.REGULAR_OFF
    assert sol.status == ScheduleStatus.ADOPTABLE


def test_unknown_external_day_is_not_off():
    req = simple(2)
    req.staff.append(StaffMember(staff_id="E", name="E", home_shift="EVENING"))
    req.existing_assignments.append(ExistingAssignment(staff_id="E", date=START, state="OFF",
                                                       is_external_shift_baseline=True))
    sol = solve_schedule(req).solutions[0]
    assert any(a.staff_id == "E" and a.date > START and a.state == CellState.UNKNOWN for a in sol.assignments)
    assert sol.status == ScheduleStatus.INCOMPLETE


def test_holiday_fairness_normalizes_available_days():
    req = simple(4)
    req.rules.holidays = [dm.date for dm in req.demands]
    req.staff.append(StaffMember(staff_id="B", name="B", home_shift=DAY))
    req.leaves = [LeaveEntry(staff_id="A", date=dm.date, lock_level="MANDATORY", category="LONG_LEAVE")
                  for dm in req.demands[:3]]
    req.demands[-1].min_staff = req.demands[-1].max_staff = 1
    req.existing_assignments = [ExistingAssignment(staff_id="A", date=req.period_end,
                                                state="WORK", shift=DAY, locked=True)]
    sol = solve_schedule(req).solutions[0]
    assert (sol.metrics.holiday_off_min, sol.metrics.holiday_off_max) == (0, 4)


def test_missing_source_cannot_be_replaced_by_manual_off():
    req = simple(2)
    req.staff.append(StaffMember(staff_id="E", name="E", home_shift="EVENING"))
    req.existing_assignments.append(ExistingAssignment(staff_id="E", date=START, state="OFF",
                                                       is_external_shift_baseline=True))
    cells = [cell(), cell(1)] + [cell(i).model_copy(update={"staff_id": "E"}) for i in range(2)]
    assert "MISSING_EXTERNAL_BASELINE" in codes(req, cells)
