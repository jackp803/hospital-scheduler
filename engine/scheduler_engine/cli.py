"""CLI runner for inspecting mock hospital scenarios and solving JSON requests."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .models import ScheduleRequest
from .scenarios import ALL_SCENARIOS
from .solver import solve_schedule


def _print_summary(name: str, req: ScheduleRequest) -> None:
    res = solve_schedule(req)
    print(f"\n{'=' * 72}")
    print(f"情境：{name} | 區間：{req.period_start} ~ {req.period_end} | 耗時：{res.solve_time_ms} ms")
    print(f"求解結果：{res.outcome.value} | 預檢通過：{res.preflight.ok} | 候選方案數：{len(res.solutions)}")
    if res.diagnosis:
        print(f"缺口診斷：{res.diagnosis.summary}")
        for r in res.diagnosis.reasons[:5]:
            print(f"  - {r}")
    for sol in res.solutions:
        m = sol.metrics
        print(
            f"  [{sol.status.value}] {sol.strategy_name} | "
            f"候補Leader={m.backup_leader_count}, 連5={m.total_streak5_count}(單人上限{m.max_streak5_per_staff}), "
            f"連4={m.total_streak4_count}, 假日休差距={m.holiday_off_spread}({m.holiday_off_min}~{m.holiday_off_max}), "
            f"班數={m.work_days_min}~{m.work_days_max}, 待協調={m.pending_coordination_count} "
            f"(調假{m.leave_adjustment_count}/跨班{m.cross_shift_support_count})"
        )
        for ci in sol.coordination_items:
            print(f"      * [{ci.type.value}] {ci.date} {ci.staff_name}: {ci.original_arrangement} -> {ci.proposed_arrangement}")
            for se in ci.side_effects:
                print(f"        影響: {se}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Hospital 3-Shift Scheduler Engine CLI")
    parser.add_argument("--scenario", choices=["all", *ALL_SCENARIOS.keys()], default="all")
    parser.add_argument("--input-json", type=Path, help="Solve a custom ScheduleRequest JSON file")
    args = parser.parse_args(argv)

    if args.input_json:
        req = ScheduleRequest.model_validate_json(args.input_json.read_text(encoding="utf-8"))
        _print_summary(args.input_json.name, req)
        return 0

    if args.scenario == "all":
        for name, fn in ALL_SCENARIOS.items():
            _print_summary(name, fn())
    else:
        _print_summary(args.scenario, ALL_SCENARIOS[args.scenario]())
    return 0


if __name__ == "__main__":
    sys.exit(main())
