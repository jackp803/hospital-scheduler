"""Redact locked schedules, generate TWQR codes, and parse TWD transfer notifications."""

from __future__ import annotations

import base64
import io
import re
import unicodedata
from datetime import date, timedelta
from typing import Optional
from urllib.parse import urlencode

import segno

from .models import CandidateSolution, CellState, ScheduleAssignment, SolveResponse


def preview_cutoff(period_start: date, preview_days: int) -> date:
    offset = min(max(1, preview_days) - 1, (date.max - period_start).days)
    return period_start + timedelta(days=offset)


_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _visible_message(message: str, cutoff: date) -> bool:
    return all(value <= cutoff.isoformat() for value in _ISO_DATE.findall(message))


def mask_candidate_solution(
    solution: CandidateSolution, period_start: date, preview_days: int
) -> tuple[CandidateSolution, date, int]:
    cutoff = preview_cutoff(period_start, preview_days)
    masked_dates = {cell.date for cell in solution.assignments if cell.date > cutoff}
    assignments = [
        cell if cell.date <= cutoff else ScheduleAssignment(staff_id=cell.staff_id, date=cell.date, state=CellState.UNKNOWN)
        for cell in solution.assignments
    ]
    coordination = [item for item in solution.coordination_items if item.date <= cutoff]
    visible_ids = {item.coordination_id for item in coordination}
    coordination = [
        item.model_copy(update={"related_items": [key for key in item.related_items if key in visible_ids]})
        for item in coordination
    ]
    violations = [
        item if _visible_message(item.message, cutoff) else item.model_copy(update={"message": "驗證細節於解鎖後顯示。"})
        for item in solution.validation.violations
        if item.date is None or item.date <= cutoff
    ]
    report = solution.validation.model_copy(update={
        "violations": violations,
        "incomplete_checks": [
            message for message in solution.validation.incomplete_checks if _visible_message(message, cutoff)
        ],
    })
    return solution.model_copy(update={
        "assignments": assignments, "coordination_items": coordination, "validation": report,
    }), cutoff, len(masked_dates)


def mask_solve_response(
    response: SolveResponse, period_start: date, preview_days: int
) -> tuple[SolveResponse, date, int]:
    cutoff = preview_cutoff(period_start, preview_days)
    solutions = [mask_candidate_solution(solution, period_start, preview_days)[0] for solution in response.solutions]
    masked_dates = {
        cell.date for solution in response.solutions for cell in solution.assignments if cell.date > cutoff
    }
    preflight = response.preflight.model_copy(update={
        "issues": [
            issue for issue in response.preflight.issues
            if (issue.date is None or issue.date <= cutoff) and _visible_message(issue.message, cutoff)
        ],
        "tight_dates": [row for row in response.preflight.tight_dates if row["date"] <= cutoff.isoformat()],
    })
    diagnosis = response.diagnosis
    if diagnosis is not None:
        diagnosis = diagnosis.model_copy(update={
            "reasons": [reason for reason in diagnosis.reasons if _visible_message(reason, cutoff)],
            "conflict_dates": [day for day in diagnosis.conflict_dates if day <= cutoff],
        })
    return response.model_copy(update={
        "solutions": solutions, "preflight": preflight, "diagnosis": diagnosis,
    }), cutoff, len(masked_dates)


def normalize_bank_account(account: str) -> str:
    return re.sub(r"[^0-9]", "", account)


def build_twqr_uri(
    bank_code: str, bank_account: str, amount_twd: int, memo_code: str = "", include_amount: bool = True
) -> str:
    params = {}
    if include_amount and amount_twd > 0:
        params["D1"] = str(amount_twd * 100)
    params["D5"] = bank_code.strip()
    params["D6"] = normalize_bank_account(bank_account).zfill(16)
    if memo := memo_code.strip():
        params["D9"] = memo
    params["D10"] = "901"
    return "TWQRP://%E5%80%8B%E4%BA%BA%E8%BD%89%E5%B8%B3/158/02/V1?" + urlencode(params)


def generate_twqr_svg_data_url(twqr_uri: str) -> str:
    qr = segno.make(twqr_uri, error="m")
    with io.BytesIO() as output:
        qr.save(output, kind="svg", dark="#3A2F28", light="#FFFDF9", scale=5, border=2)
        encoded = base64.b64encode(output.getvalue()).decode("ascii")
    return "data:image/svg+xml;base64," + encoded


_INTEGER_TWD = r"(?P<amount>[0-9]{1,3}(?:,[0-9]{3}(?![0-9]))+|[0-9]+)(?:\.00?)?(?![0-9]|\.[0-9])"
_CURRENCY = r"(?:NT\s*\$|\$|新臺幣|新台幣|TWD)"
_AMOUNT_PATTERNS = [
    re.compile(rf"(?:金額|收到|轉帳|轉入|入帳)\s*:?\s*(?:{_CURRENCY}\s*)?{_INTEGER_TWD}", re.IGNORECASE),
    re.compile(rf"{_CURRENCY}\s*{_INTEGER_TWD}", re.IGNORECASE),
    re.compile(rf"(?<![0-9,.+-]){_INTEGER_TWD}\s*元"),
]
_MEMO_LABEL = r"(?:備註|附言|代碼|編號|單號|memo|code)"
_LABELED_MEMO = re.compile(rf"{_MEMO_LABEL}\s*[:#=]?\s*[\[(【「]?\s*([1-9][0-9]{{3}})(?![0-9a-z])", re.I)
_STANDALONE_MEMO = re.compile(r"\b[1-9][0-9]{3}\b")
_NON_MEMO_FIELDS = re.compile(
    r"(?:帳號|帳戶|卡號)(?:末|尾|後)?[四五45]?(?:碼|位)?\s*:?\s*[0-9]+"
    r"|\b[0-9]{4}[-/][0-9]{1,2}[-/][0-9]{1,2}\b"
)


def parse_payment_notification(raw_text: str) -> tuple[Optional[int], Optional[str]]:
    text = unicodedata.normalize("NFKC", raw_text)
    amount = None
    for pattern in _AMOUNT_PATTERNS:
        match = pattern.search(text)
        if match is not None:
            digits = match["amount"].replace(",", "").lstrip("0")
            if 0 < len(digits) <= 10 and int(digits) <= 2_147_483_647:
                amount = int(digits)
            text = text[:match.start()] + " " + text[match.end():]
            break
    labeled = set(_LABELED_MEMO.findall(text))
    if labeled:
        return amount, next(iter(labeled)) if len(labeled) == 1 else None
    year = date.today().year
    fallback_text = _NON_MEMO_FIELDS.sub(" ", text)
    possible = set(_STANDALONE_MEMO.findall(fallback_text)) - {str(value) for value in range(year - 1, year + 2)}
    return amount, next(iter(possible)) if len(possible) == 1 else None
