"""Structured Excel (.xlsx) exporter decoupled from the scheduling logic."""

from __future__ import annotations

import io
from datetime import date

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .models import (
    CandidateSolution,
    CellState,
    LeaveLockLevel,
    ScheduleRequest,
    ShiftType,
)
from .validator import daterange

SHIFT_ZH = {
    ShiftType.DAY: "白",
    ShiftType.EVENING: "小夜",
    ShiftType.NIGHT: "大夜",
}

WEEKDAY_ZH = ["一", "二", "三", "四", "五", "六", "日"]


def export_schedule_to_xlsx_bytes(
    project_name: str,
    request: ScheduleRequest,
    solution: CandidateSolution,
) -> bytes:
    """Export a candidate or official schedule to a 4-sheet Excel workbook."""
    wb = Workbook()
    wb.properties.creator = "排班軟體"
    wb.properties.title = project_name

    # Reusable styles
    header_fill = PatternFill("solid", fgColor="0F766E")
    header_font = Font(bold=True, color="FFFFFF", size=11)
    sub_fill = PatternFill("solid", fgColor="CCFBF1")
    holiday_fill = PatternFill("solid", fgColor="FEF3C7")
    leader_fill = PatternFill("solid", fgColor="DBEAFE")
    backup_fill = PatternFill("solid", fgColor="EDE9FE")
    mandatory_fill = PatternFill("solid", fgColor="FEE2E2")
    requested_fill = PatternFill("solid", fgColor="FFEDD5")
    pending_fill = PatternFill("solid", fgColor="FDE68A")
    thin = Side(style="thin", color="CBD5E1")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)

    # ---------------- Sheet 1: 班表總覽 ----------------
    ws = wb.active
    ws.title = "班表總覽"

    dates = daterange(request.period_start, request.period_end)
    holidays_set = set(request.rules.holidays)
    staff_by_id = {s.staff_id: s for s in request.staff if s.active}
    cell_map = {(a.staff_id, a.date): a for a in solution.assignments}

    # Include staff appearing in solution, ordered by home_shift then staff_id
    present_ids = {a.staff_id for a in solution.assignments}
    ordered_staff = [
        s for s in request.staff if s.active and s.staff_id in present_ids
    ]

    ws.cell(1, 1, f"{project_name} — {solution.strategy_name}（狀態：{solution.status.value}）").font = Font(
        bold=True, size=13, color="0F172A"
    )

    # Header rows (row 3: date, row 4: weekday)
    static_cols = ["編號", "姓名", "所屬班", "資格"]
    for c_idx, title in enumerate(static_cols, start=1):
        cell = ws.cell(3, c_idx, title)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = center
        cell.border = border
        ws.merge_cells(start_row=3, start_column=c_idx, end_row=4, end_column=c_idx)

    for d_idx, d in enumerate(dates):
        col = len(static_cols) + 1 + d_idx
        c1 = ws.cell(3, col, d.strftime("%m/%d"))
        c2 = ws.cell(4, col, f"({WEEKDAY_ZH[d.weekday()]})")
        is_hol = d in holidays_set
        for c in (c1, c2):
            c.fill = holiday_fill if is_hol else header_fill
            c.font = Font(bold=True, color="92400E" if is_hol else "FFFFFF", size=10)
            c.alignment = center
            c.border = border

    # Staff rows
    for r_offset, s in enumerate(ordered_staff):
        row = 5 + r_offset
        qual = []
        if s.formal_leader_shifts:
            qual.append("正式L")
        elif s.backup_leader_shifts:
            qual.append("候補L")
        if s.is_junior:
            qual.append("新人")
        elif s.can_mentor:
            qual.append("帶教")

        meta_vals = [s.staff_id, s.name, SHIFT_ZH.get(s.home_shift, s.home_shift.value), "/".join(qual) or "一般"]
        for c_idx, val in enumerate(meta_vals, start=1):
            c = ws.cell(row, c_idx, val)
            c.alignment = center
            c.border = border

        for d_idx, d in enumerate(dates):
            col = len(static_cols) + 1 + d_idx
            a = cell_map.get((s.staff_id, d))
            cell = ws.cell(row, col)
            cell.alignment = center
            cell.border = border
            if a is None or a.state == CellState.UNKNOWN:
                cell.value = "未知"
            elif a.state == CellState.WORK and a.shift is not None:
                sh_txt = SHIFT_ZH.get(a.shift, a.shift.value)
                prefix = ""
                if a.shift != s.home_shift:
                    prefix = f"支{sh_txt}"
                else:
                    prefix = sh_txt
                if a.is_leader:
                    cell.value = f"{prefix}(補L)" if a.is_backup_leader else f"{prefix}(L)"
                    cell.fill = backup_fill if a.is_backup_leader else leader_fill
                    cell.font = Font(bold=True, size=10)
                else:
                    cell.value = prefix
                if a.is_pending_coordination:
                    cell.value = f"*{cell.value}"
                    cell.fill = pending_fill
            else:
                if a.leave_lock_level == LeaveLockLevel.MANDATORY:
                    cell.value = "必休"
                    cell.fill = mandatory_fill
                elif a.leave_lock_level == LeaveLockLevel.REQUESTED:
                    cell.value = "畫假"
                    cell.fill = requested_fill
                else:
                    cell.value = "休"

    # Daily headcount summary row for each target shift
    summary_start = 5 + len(ordered_staff) + 1
    for sh_offset, sh in enumerate(request.target_shifts):
        row = summary_start + sh_offset
        lbl = ws.cell(row, 1, f"{SHIFT_ZH.get(sh, sh.value)}出勤人數")
        lbl.fill = sub_fill
        lbl.font = Font(bold=True)
        lbl.alignment = center
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=len(static_cols))
        for d_idx, d in enumerate(dates):
            col = len(static_cols) + 1 + d_idx
            cnt = sum(
                1
                for s in ordered_staff
                if (a := cell_map.get((s.staff_id, d))) is not None
                and a.state == CellState.WORK
                and a.shift == sh
            )
            c = ws.cell(row, col, cnt)
            c.fill = sub_fill
            c.font = Font(bold=True)
            c.alignment = center
            c.border = border

    ws.column_dimensions["A"].width = 10
    ws.column_dimensions["B"].width = 12
    ws.column_dimensions["C"].width = 9
    ws.column_dimensions["D"].width = 14
    for d_idx in range(len(dates)):
        ws.column_dimensions[get_column_letter(len(static_cols) + 1 + d_idx)].width = 9

    # ---------------- Sheet 2: 人員統計與公平性 ----------------
    ws2 = wb.create_sheet("人員統計與公平性")
    s2_headers = [
        "編號", "姓名", "所屬班", "總上班天數", "總休假天數",
        "正式Leader次數", "候補Leader次數", "最長連勤", "連四段數", "連五段數",
        "本期假日休假", "累計假日休假", "跨班支援天數", "畫假調整天數",
    ]
    for col, h in enumerate(s2_headers, start=1):
        c = ws2.cell(1, col, h)
        c.fill = header_fill
        c.font = header_font
        c.alignment = center
        c.border = border

    for r_idx, sm in enumerate(solution.validation.staff_summaries, start=2):
        vals = [
            sm.staff_id, sm.name, SHIFT_ZH.get(sm.home_shift, sm.home_shift.value),
            sm.total_work_days, sm.total_off_days, sm.formal_leader_count, sm.backup_leader_count,
            sm.max_consecutive_work, sm.streak4_count, sm.streak5_count,
            sm.holiday_off_count, sm.effective_holiday_off_total,
            sm.cross_shift_days, sm.adjusted_requested_leaves,
        ]
        for col, v in enumerate(vals, start=1):
            c = ws2.cell(r_idx, col, v)
            c.alignment = center
            c.border = border
    for col in range(1, len(s2_headers) + 1):
        ws2.column_dimensions[get_column_letter(col)].width = 14

    # ---------------- Sheet 3: 協調與異動紀錄 ----------------
    ws3 = wb.create_sheet("協調與異動紀錄")
    s3_headers = ["協調單號", "類型", "日期", "人員", "原安排", "建議安排", "原因", "連帶影響與原班保護", "狀態"]
    for col, h in enumerate(s3_headers, start=1):
        c = ws3.cell(1, col, h)
        c.fill = header_fill
        c.font = header_font
        c.alignment = center
        c.border = border

    for r_idx, ci in enumerate(solution.coordination_items, start=2):
        vals = [
            ci.coordination_id, ci.type.value, ci.date.isoformat(),
            f"{ci.staff_name} ({ci.staff_id})", ci.original_arrangement, ci.proposed_arrangement,
            ci.reason, "；".join(ci.side_effects), ci.decision.value,
        ]
        for col, v in enumerate(vals, start=1):
            c = ws3.cell(r_idx, col, v)
            c.alignment = Alignment(vertical="center", wrap_text=True)
            c.border = border
    for col, width in enumerate([18, 20, 12, 16, 18, 22, 24, 42, 12], start=1):
        ws3.column_dimensions[get_column_letter(col)].width = width

    # ---------------- Sheet 4: 規則驗證報告 ----------------
    ws4 = wb.create_sheet("規則驗證報告")
    ws4.cell(1, 1, "驗證通過").font = Font(bold=True)
    ws4.cell(1, 2, "是" if solution.validation.passed else "否")
    ws4.cell(2, 1, "班表狀態").font = Font(bold=True)
    ws4.cell(2, 2, solution.validation.status.value)
    ws4.cell(3, 1, "硬性錯誤數").font = Font(bold=True)
    ws4.cell(3, 2, solution.validation.error_count)
    ws4.cell(4, 1, "提醒／未完成驗證數").font = Font(bold=True)
    ws4.cell(4, 2, solution.validation.warning_count)

    v_headers = ["等級", "代碼", "日期", "班別", "人員", "說明"]
    for col, h in enumerate(v_headers, start=1):
        c = ws4.cell(6, col, h)
        c.fill = header_fill
        c.font = header_font
        c.alignment = center
        c.border = border
    for r_idx, v in enumerate(solution.validation.violations, start=7):
        vals = [
            v.severity.value, v.code, v.date.isoformat() if v.date else "",
            v.shift.value if v.shift else "", v.staff_id or "", v.message,
        ]
        for col, val in enumerate(vals, start=1):
            c = ws4.cell(r_idx, col, val)
            c.border = border
    for col, width in enumerate([12, 28, 12, 12, 12, 56], start=1):
        ws4.column_dimensions[get_column_letter(col)].width = width

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
