"""End-to-end API, SQLite persistence, import inspection, and Excel export tests."""

import io
from collections import defaultdict
from datetime import date

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from scheduler_engine.api import create_app


def test_full_api_lifecycle_with_coordination_confirm_and_excel(tmp_path):
    db_file = tmp_path / "test_scheduler.db"
    app = create_app(db_path=str(db_file))
    client = TestClient(app)

    # 1. Health & scenarios
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"

    scenarios = client.get("/api/scenarios").json()
    assert len(scenarios) == 5

    # 2. Create project from Scenario 4 (infeasible leave coordination)
    prj = client.post("/api/projects/from-scenario/4_infeasible_leave_coord").json()
    pid = prj["project_id"]
    assert len(client.get("/api/projects").json()) == 1

    # 3. Import preview catches unknown staff error
    bad_preview = client.post(
        f"/api/projects/{pid}/import/preview",
        json={
            "leaves": [
                {
                    "staff_id": "UNKNOWN_99",
                    "date": "2026-06-10",
                    "lock_level": "MANDATORY",
                    "category": "LONG_LEAVE",
                }
            ]
        },
    ).json()
    assert bad_preview["can_commit"] is False
    assert bad_preview["error_count"] == 1

    # 4. Solve -> returns INFEASIBLE + 1 NEEDS_COORDINATION solution
    solve_res = client.post(f"/api/projects/{pid}/solve").json()
    assert solve_res["outcome"] == "INFEASIBLE"
    assert len(solve_res["solutions"]) == 1
    cand = solve_res["solutions"][0]
    assert cand["status"] == "NEEDS_COORDINATION"
    ci = cand["coordination_items"][0]

    # 5. Attempting to confirm a NEEDS_COORDINATION schedule MUST be rejected (HTTP 400)!
    bad_confirm = client.post(f"/api/projects/{pid}/confirm", json={"solution": cand})
    assert bad_confirm.status_code == 400

    # 6. Submit APPROVED coordination feedback with auto_re_solve -> becomes ADOPTABLE!
    fb_res = client.post(
        f"/api/projects/{pid}/coordination/feedback",
        json={
            "auto_re_solve": True,
            "feedback": {
                "coordination_id": ci["coordination_id"],
                "type": ci["type"],
                "staff_id": ci["staff_id"],
                "date": ci["date"],
                "to_shift": "EVENING",
                "decision": "APPROVED",
            },
        },
    ).json()
    new_sol = fb_res["solve"]["solutions"][0]
    assert new_sol["status"] == "ADOPTABLE"

    # 7. Real-time validation endpoint works
    val = client.post(
        f"/api/projects/{pid}/validate",
        json={"assignments": new_sol["assignments"], "coordination_items": []},
    ).json()
    assert val["passed"] is True
    assert val["status"] == "ADOPTABLE"

    # 8. Confirm as official schedule now succeeds!
    confirmed = client.post(f"/api/projects/{pid}/confirm", json={"solution": new_sol})
    assert confirmed.status_code == 200
    assert confirmed.json()["official_schedule"]["status"] == "ADOPTABLE"

    # 9. Export to Excel (.xlsx) and verify 4 valid sheets
    exp = client.post(f"/api/projects/{pid}/export/excel", json={"solution": new_sol})
    assert exp.status_code == 200
    wb = load_workbook(io.BytesIO(exp.content))
    assert wb.sheetnames == ["班表總覽", "人員統計與公平性", "協調與異動紀錄", "規則驗證報告"]
    assert wb["班表總覽"].max_row > 8

    # 10. Audit log recorded all key events
    logs = client.get(f"/api/projects/{pid}/audit-logs").json()
    actions = {l["action"] for l in logs}
    assert {"CREATE_PROJECT", "SOLVE_RUN", "UPDATE_PROJECT", "CONFIRM_OFFICIAL"}.issubset(actions)


def test_create_monthly_project_and_solve_full_month(tmp_path):
    client = TestClient(create_app(db_path=str(tmp_path / "monthly.db")))
    names = [f"Staff {i}" for i in range(1, 11)]
    created = client.post(
        "/api/projects/create-monthly",
        json={
            "year_month": "2026-06",
            "name": "  ",
            "staff_names": [" ", *(f" {name} " for name in names)],
            "min_staff": 5,
            "max_staff": 7,
            "ideal_staff": 6,
        },
    )
    assert created.status_code == 200, created.text
    project = created.json()
    assert project["name"] == "2026年06月 小夜排班"
    path = f"/api/projects/{project['project_id']}"
    request = client.get(path).json()["request"]
    days = [date(2026, 6, i) for i in range(1, 31)]
    day_strings = [day.isoformat() for day in days]
    assert request["period_start"] == day_strings[0]
    assert request["period_end"] == day_strings[-1]
    assert request["target_shifts"] == ["EVENING"]
    assert [demand["date"] for demand in request["demands"]] == day_strings
    for demand in request["demands"]:
        assert demand["shift"] == "EVENING"
        assert (demand["min_staff"], demand["max_staff"], demand["ideal_staff"]) == (5, 7, 6)
        assert demand["require_leader"] and demand["leader_included_in_count"]
    assert request["rules"]["holidays"] == [day.isoformat() for day in days if day.weekday() >= 5]
    assert request["rules"]["cycle_anchor_date"] == day_strings[0]

    staff = request["staff"]
    staff_ids = [f"E{i:02d}" for i in range(1, 11)]
    assert [member["staff_id"] for member in staff] == staff_ids
    assert [member["name"] for member in staff] == names
    assert all(member["home_shift"] == "EVENING" for member in staff)
    assert all(member["active"] and member["can_work_independently"] for member in staff)
    assert len(request["prior_history"]) == 50
    assert {(cell["staff_id"], cell["date"]) for cell in request["prior_history"]} == {
        (staff_id, f"2026-05-{day}") for staff_id in staff_ids for day in range(27, 32)
    }
    assert all(cell["state"] == "OFF" and cell["leave_category"] == "REST_DAY" for cell in request["prior_history"])

    for member in staff[:3]:
        member["formal_leader_shifts"] = ["EVENING"]
    staff[3]["backup_leader_shifts"] = ["EVENING"]
    request["leaves"] = [
        {"staff_id": staff_ids[index], "date": day_strings[day], "lock_level": lock_level}
        for index, day, lock_level in [
            (0, 0, "MANDATORY"), (4, 14, "MANDATORY"),
            (1, 3, "REQUESTED"), (5, 17, "REQUESTED"), (6, 29, "REQUESTED"),
        ]
    ]
    updated = client.put(path, json={"request": request})
    assert updated.status_code == 200, updated.text

    solved = client.post(f"{path}/solve")
    assert solved.status_code == 200, solved.text
    result = solved.json()
    assert result["outcome"] in ("OPTIMAL", "FEASIBLE"), result["diagnosis"]
    solution = result["solutions"][0]
    assert solution["status"] == "ADOPTABLE", solution["validation"]
    assert solution["validation"]["violations"] == []
    assert solution["validation"]["incomplete_checks"] == []

    by_date = defaultdict(list)
    for assignment in solution["assignments"]:
        by_date[assignment["date"]].append(assignment)
    assert set(by_date) == set(day_strings)
    for assignments in by_date.values():
        assert sorted(cell["staff_id"] for cell in assignments) == staff_ids
        workers = [cell for cell in assignments if cell["state"] == "WORK"]
        assert 5 <= len(workers) <= 7
        assert sum(cell["is_leader"] for cell in workers) == 1
        assert all(cell["shift"] == "EVENING" for cell in workers)


@pytest.mark.parametrize(
    ("year_month", "last_day", "assume_prior_rest"),
    [("2026-02", 28, False), ("2028-02", 29, True), ("2026-07", 31, False)],
)
def test_create_monthly_project_calendar_and_cycles(tmp_path, year_month, last_day, assume_prior_rest):
    client = TestClient(create_app(db_path=str(tmp_path / "monthly.db")))
    response = client.post(
        "/api/projects/create-monthly",
        json={
            "year_month": year_month,
            "name": "Custom roster",
            "description": "Manual schedule",
            "staff_names": ["Alex", "Alex"],
            "target_shifts": ["NIGHT", "DAY", "NIGHT"],
            "min_staff": 1,
            "max_staff": 3,
            "cycle_anchor_date": f"{year_month}-02",
            "auto_assume_prior_rest": assume_prior_rest,
        },
    )
    assert response.status_code == 200, response.text
    project = response.json()
    assert project["name"] == "Custom roster"
    assert project["description"] == "Manual schedule"
    request = project["request"]
    assert request["period_start"] == f"{year_month}-01"
    assert request["period_end"] == f"{year_month}-{last_day}"
    assert request["rules"]["cycle_anchor_date"] == f"{year_month}-02"
    assert request["target_shifts"] == ["NIGHT", "DAY"]
    assert [member["staff_id"] for member in request["staff"]] == ["N01", "N02"]
    assert len(request["demands"]) == 2 * last_day
    assert {(demand["date"], demand["shift"]) for demand in request["demands"]} == {
        (f"{year_month}-{day:02d}", shift) for day in range(1, last_day + 1) for shift in ("NIGHT", "DAY")
    }
    assert all(demand["ideal_staff"] == 3 for demand in request["demands"])
    if assume_prior_rest:
        assert len(request["prior_history"]) == 26
        assert {cell["date"] for cell in request["prior_history"]} == {f"2028-01-{day}" for day in range(19, 32)}
    else:
        assert request["prior_history"] == []


@pytest.mark.parametrize(
    ("overrides", "status_code"),
    [
        ({"year_month": "2026-6"}, 422),
        ({"year_month": "2026-06-01"}, 422),
        ({"year_month": "2026-13"}, 422),
        ({"year_month": "0000-06"}, 400),
        ({"staff_names": ["", "  "]}, 400),
        ({"target_shifts": []}, 422),
        ({"min_staff": 8}, 422),
        ({"ideal_staff": 8}, 422),
    ],
)
def test_create_monthly_project_rejects_invalid_input(tmp_path, overrides, status_code):
    client = TestClient(create_app(db_path=str(tmp_path / "monthly.db")))
    response = client.post(
        "/api/projects/create-monthly",
        json={"year_month": "2026-06", "staff_names": ["Alex"], **overrides},
    )
    assert response.status_code == status_code, response.text
    assert client.get("/api/projects").json() == []
