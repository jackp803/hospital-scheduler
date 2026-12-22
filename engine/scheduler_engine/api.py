"""Local FastAPI server for the Electron desktop app (and future 3-shift LAN collaboration)."""

from __future__ import annotations

import base64
import binascii
import calendar
import hashlib
import hmac
import json
import logging
import os
import re
from contextlib import asynccontextmanager
from datetime import date, timedelta
from pathlib import Path
from typing import Literal, Optional
from urllib.parse import quote
from urllib.request import Request as URLRequest, urlopen

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, model_validator

from .db import AuditLogEntry, PaymentOrderRecord, PaymentSettings, ProjectListItem, ProjectRecord, SchedulerDatabase
from .email_watcher import ImapPaymentWatcher, ImapWatcherConfig
from .exporter import export_schedule_to_xlsx_bytes
from .importer import ImportPayload, ImportPreviewResult, commit_import, preview_import
from .models import (
    CandidateSolution,
    CellState,
    CoordinationFeedback,
    CoordinationItem,
    CoordinationType,
    DailyShiftDemand,
    ExistingAssignment,
    LaborSystem,
    LeaveCategory,
    ScheduleAssignment,
    ScheduleRequest,
    ScheduleStatus,
    SchedulingRules,
    ShiftType,
    SolveResponse,
    StaffMember,
    ValidationReport,
)
from .paywall import (
    build_twqr_uri,
    generate_twqr_svg_data_url,
    mask_candidate_solution,
    mask_solve_response,
    normalize_bank_account,
    parse_payment_notification,
    preview_cutoff,
)
from .scenarios import ALL_SCENARIOS
from .solver import candidate_metrics, solve_schedule
from .validator import daterange, get_aligned_windows, validate_schedule

SCENARIO_META = {
    "1_normal_month": {
        "title": "情境 1：正常 28 天小夜班（9 人、長假＋端午節）",
        "description": "4 週完整小夜班範例，含 3 名正式 Leader、2 名候補 Leader、2 名新人與 5 天必休長假。",
    },
    "2_tight_backup_leader": {
        "title": "情境 2：正式 Leader 吃緊（全期最小化候補帶班）",
        "description": "6/5 兩位正式組長同時必休，驗證系統全期精準只派 1 次候補組長。",
    },
    "3_cross_month_boundary": {
        "title": "情境 3：跨月銜接（上月連勤＋固定兩週週期）",
        "description": "銜接上月底 5 連班與跨月固定兩週週期，並展示候補 Leader vs 低疲勞連班取捨。",
    },
    "4_infeasible_leave_coord": {
        "title": "情境 4：本班缺口診斷與畫假協調回饋",
        "description": "6/10 僅 4 人可排且未匯入他班，觸發 MUS 缺口診斷與一般畫假協調建議。",
    },
    "5_cross_shift_chain_swap": {
        "title": "情境 5：按需匯入白班＋跨班支援與連動補位（原班保護）",
        "description": "6/8 小夜四人必休，匯入白班基準表後自動尋找符合 11 小時休息與白班連動補位的合規支援。",
    },
}


class CreateProjectBody(BaseModel):
    name: str
    description: str = ""
    request: ScheduleRequest


class CreateMonthlyProjectBody(BaseModel):
    name: Optional[str] = None
    description: str = ""
    year_month: str = Field(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")
    target_shifts: list[ShiftType] = Field(default_factory=lambda: [ShiftType.EVENING], min_length=1)
    staff_names: list[str]
    min_staff: int = Field(5, ge=1)
    max_staff: int = Field(7, ge=1)
    ideal_staff: Optional[int] = Field(None, ge=1)
    labor_system: LaborSystem = LaborSystem.FLEX_2W
    cycle_anchor_date: Optional[date] = None
    min_off_days_per_14d: int = Field(4, ge=0, le=14)
    max_consecutive_work_days: int = Field(5, ge=1, le=14)
    min_rest_hours_between_shifts: float = Field(11.0, ge=0.0, le=48.0)
    auto_assume_prior_rest: bool = True
    preset_mode: Literal["nursing", "general"] = "nursing"
    require_leader: Optional[bool] = None
    avoid_long_streaks: bool = True
    fair_holidays: bool = True
    enable_mentoring: Optional[bool] = None
    enforce_statutory_leave_types: bool = False
    enable_coordination_search: bool = True

    @model_validator(mode="after")
    def _check_staffing_bounds(self) -> CreateMonthlyProjectBody:
        if self.min_staff > self.max_staff:
            raise ValueError("min_staff must be <= max_staff")
        if self.ideal_staff is not None and not self.min_staff <= self.ideal_staff <= self.max_staff:
            raise ValueError("ideal_staff must be within [min_staff, max_staff]")
        return self


class UpdateProjectBody(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    request: ScheduleRequest
    audit_detail: str = "更新專案設定與人員資料"


class ValidateBody(BaseModel):
    assignments: list[ScheduleAssignment]
    coordination_items: list[CoordinationItem] = Field(default_factory=list)


class ConfirmBody(BaseModel):
    solution: CandidateSolution


class FeedbackBody(BaseModel):
    feedback: CoordinationFeedback
    auto_re_solve: bool = True


class ExportBody(BaseModel):
    solution: CandidateSolution


class PublicProject(ProjectRecord):
    latest_solve_stale: bool = False


def _fingerprint(request: ScheduleRequest) -> str:
    return hashlib.sha256(request.model_dump_json().encode()).hexdigest()


def _solve(request: ScheduleRequest) -> SolveResponse:
    result = solve_schedule(request)
    result.request_fingerprint = _fingerprint(request)
    return result


def _verified_solution(rec: ProjectRecord, solution: CandidateSolution, report: ValidationReport) -> CandidateSolution:
    # Objective values are only available for unmodified, server-generated schedules.
    score = 0
    if rec.latest_solve and rec.latest_solve.request_fingerprint == _fingerprint(rec.request):
        for original in rec.latest_solve.solutions:
            if original.solution_id == solution.solution_id and original.assignments == solution.assignments:
                score = original.metrics.objective_score
                break
    metrics = candidate_metrics(rec.request, solution.assignments, solution.coordination_items, report, score)
    return solution.model_copy(update={"validation": report, "status": report.status, "metrics": metrics})


class WebSolveResponse(SolveResponse):
    is_unlocked: bool
    preview_days: Optional[int] = None
    preview_cutoff_date: Optional[str] = None
    masked_days_count: int = 0


class SubmitProofBody(BaseModel):
    payer_hint: str = Field("", max_length=200)


class PaymentNoteBody(BaseModel):
    note: str = Field("", max_length=1000)


class PaymentNotificationBody(BaseModel):
    raw_text: str = Field("", max_length=10_000)
    amount_twd: Optional[int] = Field(None, ge=1, le=2_147_483_647)
    memo_code: Optional[str] = Field(None, pattern=r"^[1-9][0-9]{3}$")
    allow_amount_only_fallback: bool = False


_logger = logging.getLogger(__name__)


def _secret_matches(supplied: Optional[str], expected: Optional[str]) -> bool:
    return bool(supplied and expected and hmac.compare_digest(supplied.encode(), expected.encode()))


def _validate_bank_details(bank_code: str, bank_account: str) -> tuple[str, str]:
    code = bank_code.strip()
    if code and not re.fullmatch(r"[0-9]{3}", code):
        raise HTTPException(status_code=422, detail="銀行代碼必須為 3 碼半形數字。")
    raw_account = bank_account.strip()
    account = re.sub(r"[\s-]", "", raw_account)
    if raw_account and not re.fullmatch(r"[0-9]{8,16}", account):
        raise HTTPException(status_code=422, detail="銀行帳號必須為 8 至 16 碼半形數字。")
    return code, account


def _env_int(name: str, default: int, maximum: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
        if 1 <= value <= maximum:
            return value
    except ValueError:
        pass
    _logger.warning("Invalid %s; using %d", name, default)
    return default


def _notify_telegram(order: PaymentOrderRecord) -> None:
    token = os.getenv("SCHEDULER_TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("SCHEDULER_TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        return
    try:
        request = URLRequest(
            f"https://api.telegram.org/bot{quote(token, safe=':')}/sendMessage",
            data=json.dumps({
                "chat_id": chat_id,
                "text": (
                    f"收到付款回報 {order.order_id}\n專案：{order.project_name}\n"
                    f"金額：NT${order.amount_twd}　備註碼：{order.memo_code}\n付款人提示：{order.payer_hint}"
                ),
            }).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urlopen(request, timeout=4):
            pass
    except Exception:
        _logger.warning("Telegram notification failed for order %s", order.order_id)


def create_app(
    db_path: Optional[str] = None,
    web_mode: Optional[bool] = None,
    admin_secret: Optional[str] = None,
    webhook_secret: Optional[str] = None,
    static_dir: Optional[str] = None,
) -> FastAPI:
    db = SchedulerDatabase(db_path=db_path)
    if web_mode is None:
        web_mode = os.getenv("SCHEDULER_WEB_MODE", "").strip().lower() in {"1", "true", "yes"}
    if admin_secret is None:
        admin_secret = os.getenv("SCHEDULER_ADMIN_SECRET")
        if admin_secret is None and web_mode:
            _logger.warning("SCHEDULER_ADMIN_SECRET is unset; web administration disabled")
    if webhook_secret is None:
        webhook_secret = os.getenv("SCHEDULER_WEBHOOK_SECRET", "")
    if static_dir is None:
        static_dir = os.getenv("SCHEDULER_STATIC_DIR")
    default_price = _env_int("SCHEDULER_UNLOCK_PRICE_TWD", 29, 2_147_483_647)
    default_preview_days = _env_int("SCHEDULER_PREVIEW_DAYS", 7, 31)
    imap_config = ImapWatcherConfig.from_env()
    watcher = ImapPaymentWatcher(db, imap_config)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if web_mode and imap_config.enabled:
            watcher.start()
            try:
                yield
            finally:
                await run_in_threadpool(watcher.stop)
        else:
            yield

    app = FastAPI(
        title="排班軟體 API",
        version="0.2.0",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    if web_mode:
        @app.middleware("http")
        async def protect_private_responses(request: Request, call_next):
            response = await call_next(request)
            if request.url.path.startswith("/api/"):
                response.headers["Cache-Control"] = "no-store"
            response.headers["Referrer-Policy"] = "no-referrer"
            return response

    def payment_settings() -> PaymentSettings:
        return db.get_payment_settings(default_price, default_preview_days)

    def _check_project_access(rec: ProjectRecord, request_headers, token_query: Optional[str]) -> None:
        if not web_mode or _secret_matches(request_headers.get("X-Admin-Secret"), admin_secret):
            return
        if any(_secret_matches(token, rec.access_token) for token in (
            request_headers.get("X-Access-Token"), token_query,
        )):
            return
        raise HTTPException(status_code=403, detail="需要有效的專案存取權杖。")

    def require_project(project_id: str, request: Request) -> ProjectRecord:
        rec = db.get_project(project_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="找不到指定排班專案")
        _check_project_access(rec, request.headers, request.query_params.get("token"))
        return rec

    def require_unlocked(rec: ProjectRecord = Depends(require_project)) -> ProjectRecord:
        if web_mode and not rec.is_unlocked:
            price = payment_settings().unlock_price_twd
            raise HTTPException(
                status_code=402, detail=f"請先完成 NT${price} 付款解鎖，即可下載整月 Excel 班表與確認正式版。",
            )

        return rec

    def public_solve(rec: ProjectRecord, response: SolveResponse, days: Optional[int] = None) -> WebSolveResponse:
        if not web_mode or rec.is_unlocked:
            return WebSolveResponse(**response.model_dump(), is_unlocked=True)
        if days is None:
            days = payment_settings().preview_days
        # A project edit may move the period forward while its previous solve remains in storage.
        start = min(
            (cell.date for solution in response.solutions for cell in solution.assignments),
            default=rec.request.period_start,
        )
        masked, cutoff, count = mask_solve_response(response, min(start, rec.request.period_start), days)
        return WebSolveResponse(
            **masked.model_dump(), is_unlocked=False, preview_days=days,
            preview_cutoff_date=cutoff.isoformat(), masked_days_count=count,
        )

    def public_project(rec: ProjectRecord) -> PublicProject:
        rec = PublicProject(
            **dict(rec),
            latest_solve_stale=bool(rec.latest_solve and rec.latest_solve.request_fingerprint != _fingerprint(rec.request)),
        )
        if not web_mode or rec.is_unlocked:
            solve = public_solve(rec, rec.latest_solve) if rec.latest_solve is not None else None
            return rec.model_copy(update={"latest_solve": solve, "is_unlocked": True})
        days = payment_settings().preview_days
        cutoff = preview_cutoff(rec.request.period_start, days).isoformat()
        count = 0
        solve = None
        if rec.latest_solve is not None:
            solve = public_solve(rec, rec.latest_solve, days)
            cutoff, count = solve.preview_cutoff_date, solve.masked_days_count
        official = rec.official_schedule
        if official is not None:
            start = min((cell.date for cell in official.assignments), default=rec.request.period_start)
            official, official_cutoff, official_count = mask_candidate_solution(
                official, min(start, rec.request.period_start), days,
            )
            if solve is None:
                cutoff = official_cutoff.isoformat()
            count = max(count, official_count)
        return rec.model_copy(update={
            "latest_solve": solve, "official_schedule": official, "preview_days": days,
            "preview_cutoff_date": cutoff, "masked_days_count": count,
        })

    @app.get("/api/config")
    def get_config() -> dict:
        settings = payment_settings()
        has_bank_twqr = bool(settings.bank_code.strip() and normalize_bank_account(settings.bank_account))
        has_secondary_qr = bool(settings.qr_image_data_url)
        return {
            "web_mode": web_mode,
            "has_bank_twqr": has_bank_twqr,
            "has_secondary_qr": has_secondary_qr,
            "has_payment_qr": has_bank_twqr or has_secondary_qr,
            **settings.model_dump(exclude={"bank_account"}),
        }

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "version": "0.2.0"}

    @app.get("/api/scenarios")
    def list_scenarios() -> list[dict[str, str]]:
        return [
            {"key": k, "title": SCENARIO_META[k]["title"], "description": SCENARIO_META[k]["description"]}
            for k in ALL_SCENARIOS
        ]

    @app.post("/api/projects/from-scenario/{scenario_key}", response_model=PublicProject)
    def create_from_scenario(scenario_key: str) -> ProjectRecord:
        if scenario_key not in ALL_SCENARIOS:
            raise HTTPException(status_code=404, detail=f"找不到情境：{scenario_key}")
        req = ALL_SCENARIOS[scenario_key]()
        meta = SCENARIO_META[scenario_key]
        return public_project(db.create_project(name=meta["title"], request=req, description=meta["description"]))

    @app.get("/api/projects", response_model=list[ProjectListItem])
    def list_projects(request: Request) -> list[ProjectListItem]:
        if not web_mode:
            return [item.model_copy(update={"is_unlocked": True}) for item in db.list_projects()]
        text = request.headers.get("X-Project-Tokens") or request.query_params.get("tokens", "")
        return db.list_projects({token.strip() for token in text.split(",") if token.strip()})

    @app.post("/api/projects", response_model=PublicProject)
    def create_project(body: CreateProjectBody) -> ProjectRecord:
        return public_project(db.create_project(name=body.name, request=body.request, description=body.description))

    @app.post("/api/projects/create-monthly", response_model=PublicProject)
    def create_monthly_project(body: CreateMonthlyProjectBody) -> ProjectRecord:
        staff_names = [name for name in map(str.strip, body.staff_names) if name]
        if not staff_names:
            raise HTTPException(status_code=400, detail="staff_names must contain at least one non-empty name")

        year, month = map(int, body.year_month.split("-"))
        try:
            period_start = date(year, month, 1)
            period_end = date(year, month, calendar.monthrange(year, month)[1])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="year_month must be a valid calendar month") from exc

        period_dates = daterange(period_start, period_end)
        anchor = body.cycle_anchor_date or period_start
        target_shifts = list(dict.fromkeys(body.target_shifts))
        primary_shift = target_shifts[0]
        staff = [
            StaffMember(staff_id=f"{primary_shift.value[0]}{index:02d}", name=name, home_shift=primary_shift)
            for index, name in enumerate(staff_names, start=1)
        ]
        ideal_staff = body.ideal_staff
        if ideal_staff is None:
            ideal_staff = min(max(body.min_staff, 6), body.max_staff)
        demands = [
            DailyShiftDemand(
                date=day, shift=shift, min_staff=body.min_staff, max_staff=body.max_staff, ideal_staff=ideal_staff,
                require_leader=body.require_leader if body.require_leader is not None else body.preset_mode == "nursing",
                min_mentors_per_junior=0.5 if body.enable_mentoring else 0,
                max_junior_staff=max(1, body.min_staff // 2) if body.enable_mentoring else None,
            )
            for day in period_dates
            for shift in target_shifts
        ]
        rules = SchedulingRules(
            labor_system=body.labor_system,
            enforce_statutory_leave_types=body.enforce_statutory_leave_types,
            cycle_anchor_date=anchor,
            min_off_days_per_14d=body.min_off_days_per_14d,
            max_consecutive_work_days=body.max_consecutive_work_days,
            min_rest_hours_between_shifts=body.min_rest_hours_between_shifts,
            holidays=[day for day in period_dates if day.weekday() in (5, 6)],
        )
        if not body.avoid_long_streaks:
            rules.weights.streak5_total = rules.weights.streak5_concentration = 0
            rules.weights.streak4_total = rules.weights.streak4_concentration = 0
        if not body.fair_holidays:
            rules.weights.holiday_fairness_spread = rules.weights.holiday_fairness_dev = 0
        prior_history = []
        if body.auto_assume_prior_rest:
            try:
                earliest_needed = min(
                    period_start - timedelta(days=rules.max_consecutive_work_days),
                    get_aligned_windows(period_start, period_end, anchor, 14)[0][0],
                )
            except OverflowError as exc:
                raise HTTPException(status_code=400, detail="year_month is out of range for prior history") from exc
            prior_dates = daterange(earliest_needed, period_start - timedelta(days=1))
            prior_history = [
                ExistingAssignment(
                    staff_id=member.staff_id, date=day, state=CellState.OFF, assumed_rest=True,
                    leave_category=LeaveCategory.REST_DAY
                )
                for member in staff
                for day in prior_dates
            ]

        request = ScheduleRequest(
            period_start=period_start,
            period_end=period_end,
            target_shifts=target_shifts,
            staff=staff,
            demands=demands,
            prior_history=prior_history,
            rules=rules,
            enable_coordination_search=body.enable_coordination_search,
        )
        shift_name = request.shift_definitions[primary_shift].name.removesuffix("班")
        name = (body.name or "").strip() or f"{year:04d}年{month:02d}月 {shift_name}排班"
        return public_project(db.create_project(name=name, request=request, description=body.description))

    @app.get("/api/projects/by-token/{access_token}", response_model=PublicProject)
    def get_project_by_token(access_token: str) -> ProjectRecord:
        rec = db.get_project_by_token(access_token)
        if rec is None:
            raise HTTPException(status_code=404, detail="找不到指定排班專案")
        return public_project(rec)

    @app.get("/api/projects/{project_id}", response_model=PublicProject)
    def get_project(rec: ProjectRecord = Depends(require_project)) -> ProjectRecord:
        return public_project(rec)

    @app.put("/api/projects/{project_id}", response_model=PublicProject)
    def update_project(body: UpdateProjectBody, project: ProjectRecord = Depends(require_project)) -> ProjectRecord:
        rec = db.update_project(
            project_id=project.project_id,
            request=body.request,
            name=body.name,
            description=body.description,
            audit_detail=body.audit_detail,
        )
        if rec is None:
            raise HTTPException(status_code=404, detail="找不到指定排班專案")
        return public_project(rec)

    @app.delete("/api/projects/{project_id}")
    def delete_project(rec: ProjectRecord = Depends(require_project)) -> dict[str, bool]:
        if not db.delete_project(rec.project_id):
            raise HTTPException(status_code=404, detail="找不到指定排班專案")
        return {"deleted": True}

    @app.get("/api/projects/{project_id}/audit-logs", response_model=list[AuditLogEntry])
    def get_audit_logs(rec: ProjectRecord = Depends(require_project)) -> list[AuditLogEntry]:
        return db.get_audit_logs(rec.project_id)

    @app.post("/api/projects/{project_id}/import/preview", response_model=ImportPreviewResult)
    def import_preview(payload: ImportPayload, rec: ProjectRecord = Depends(require_project)) -> ImportPreviewResult:
        return preview_import(rec.request, payload)

    @app.post("/api/projects/{project_id}/import/commit", response_model=PublicProject)
    def import_commit(payload: ImportPayload, rec: ProjectRecord = Depends(require_project)) -> ProjectRecord:
        check = preview_import(rec.request, payload)
        if not check.can_commit:
            raise HTTPException(
                status_code=400,
                detail=f"匯入檢核發現 {check.error_count} 筆嚴重錯誤，請先修正後再匯入。",
            )
        merged = commit_import(rec.request, payload)
        updated = db.update_project(
            project_id=rec.project_id,
            request=merged,
            audit_detail="匯入資料（人員／休假／既有或他班班表）",
        )
        assert updated is not None
        return public_project(updated)

    @app.post("/api/projects/{project_id}/solve", response_model=WebSolveResponse)
    def run_solve(rec: ProjectRecord = Depends(require_project)) -> WebSolveResponse:
        resp = _solve(rec.request)
        db.save_solve_run(rec.project_id, resp)
        return public_solve(rec, resp)

    @app.post("/api/projects/{project_id}/validate", response_model=ValidationReport)
    def run_validate(body: ValidateBody, rec: ProjectRecord = Depends(require_project)) -> ValidationReport:
        return validate_schedule(rec.request, body.assignments, body.coordination_items)

    @app.post("/api/projects/{project_id}/coordination/feedback")
    def submit_coordination_feedback(body: FeedbackBody, rec: ProjectRecord = Depends(require_project)) -> dict:
        fb = body.feedback
        # Modern IDs bind the proposal to its destination. Legacy sequence IDs
        # are still accepted and disambiguated by the logical target below.
        if any(fb.coordination_id.startswith(f"COORD-{kind.value}-") for kind in CoordinationType):
            destinations = [sh for sh in ShiftType if fb.coordination_id ==
                            f"COORD-{fb.type.value}-{fb.staff_id}-{fb.date.isoformat()}-{sh.value}"]
            if not destinations or fb.to_shift not in (None, destinations[0]):
                raise HTTPException(status_code=400, detail="協調單編號與人員、日期、類別或班別不符。")
            if fb.type != CoordinationType.LEAVE_ADJUSTMENT:
                fb = fb.model_copy(update={"to_shift": destinations[0]})
        # Older clients may reuse a sequence number for unrelated actions.
        fbs = [
            x for x in rec.request.coordination_feedbacks
            if (x.coordination_id, x.staff_id, x.date, x.type)
            != (fb.coordination_id, fb.staff_id, fb.date, fb.type)
        ]
        fbs.append(fb)
        updated_req = rec.request.model_copy(update={"coordination_feedbacks": fbs})
        updated_rec = db.update_project(
            project_id=rec.project_id,
            request=updated_req,
            audit_detail=f"協調結果回填：{fb.staff_id} {fb.date} -> {fb.decision.value}",
        )
        assert updated_rec is not None
        if not body.auto_re_solve:
            return {"project": public_project(updated_rec), "solve": None}
        solve_res = _solve(updated_rec.request)
        db.save_solve_run(rec.project_id, solve_res)
        project = db.get_project(rec.project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="找不到指定排班專案")
        return {"project": public_project(project), "solve": public_solve(updated_rec, solve_res)}

    @app.post("/api/projects/{project_id}/confirm", response_model=PublicProject)
    def confirm_official(body: ConfirmBody, rec: ProjectRecord = Depends(require_unlocked)) -> ProjectRecord:
        # Independent server-side re-validation before allowing official confirmation!
        report = validate_schedule(rec.request, body.solution.assignments, body.solution.coordination_items)
        if not report.passed or report.status != ScheduleStatus.ADOPTABLE:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"班表尚未符合正式確認標準（狀態：{report.status.value}，"
                    f"硬性錯誤：{report.error_count}，未完成驗證：{len(report.incomplete_checks)}）。"
                    "請先修正所有違規並完成待協調事項。"
                ),
            )
        verified_solution = _verified_solution(rec, body.solution, report)
        saved = db.save_official_schedule(rec.project_id, verified_solution)
        assert saved is not None
        return public_project(saved)

    @app.post("/api/projects/{project_id}/export/excel")
    def export_excel(body: ExportBody, rec: ProjectRecord = Depends(require_unlocked)) -> Response:
        report = validate_schedule(rec.request, body.solution.assignments, body.solution.coordination_items)
        if not report.passed:
            raise HTTPException(status_code=400, detail="班表有硬性錯誤，請先修正再匯出。")
        verified = _verified_solution(rec, body.solution, report)
        xlsx_bytes = export_schedule_to_xlsx_bytes(rec.name, rec.request, verified)
        filename = quote(f"{rec.name}_{body.solution.solution_id}.xlsx")
        return Response(
            content=xlsx_bytes,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
        )

    @app.post("/api/projects/{project_id}/orders")
    def create_order(rec: ProjectRecord = Depends(require_project)) -> dict:
        settings = payment_settings()
        try:
            order = db.create_or_get_open_order(rec.project_id, settings.unlock_price_twd)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="找不到指定排班專案") from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        account = normalize_bank_account(settings.bank_account)
        twqr_uri = None
        if settings.bank_code.strip() and account:
            twqr_uri = build_twqr_uri(
                settings.bank_code, account, order.amount_twd, order.memo_code, settings.include_amount_in_twqr,
            )
        return {
            "order": order,
            "twqr_uri": twqr_uri,
            "twqr_qr_data_url": generate_twqr_svg_data_url(twqr_uri) if twqr_uri else None,
            "bank_code": settings.bank_code,
            "bank_name": settings.bank_name,
            "bank_account": account,
            "secondary_qr_label": settings.secondary_qr_label,
            "qr_image_data_url": settings.qr_image_data_url,
            "payment_provider_label": settings.payment_provider_label,
            "payment_account_note": settings.payment_account_note,
        }

    def existing_order(order_id: str) -> PaymentOrderRecord:
        order = db.get_order(order_id)
        if order is None:
            raise HTTPException(status_code=404, detail="找不到指定付款訂單")
        return order

    def customer_order(order_id: str, request: Request) -> tuple[PaymentOrderRecord, ProjectRecord]:
        order = existing_order(order_id)
        return order, require_project(order.project_id, request)

    @app.get("/api/orders/{order_id}")
    def get_order(details: tuple[PaymentOrderRecord, ProjectRecord] = Depends(customer_order)) -> dict:
        order, project = details
        return {"order": order, "project_is_unlocked": not web_mode or project.is_unlocked}

    @app.post("/api/orders/{order_id}/submit-proof")
    def submit_order_proof(
        body: SubmitProofBody,
        background_tasks: BackgroundTasks,
        details: tuple[PaymentOrderRecord, ProjectRecord] = Depends(customer_order),
    ) -> dict:
        order, project = details
        submitted = db.submit_order_proof(order.order_id, body.payer_hint)
        if submitted is not None:
            background_tasks.add_task(_notify_telegram, submitted)
        else:
            submitted = existing_order(order.order_id)
            if submitted.status not in ("SUBMITTED", "PAID"):
                raise HTTPException(status_code=409, detail="這筆付款訂單已結束。")
        return {
            "order": submitted,
            "project_is_unlocked": not web_mode or project.is_unlocked or submitted.status == "PAID",
        }

    def require_admin(request: Request) -> None:
        if not _secret_matches(request.headers.get("X-Admin-Secret"), admin_secret):
            raise HTTPException(status_code=401, detail="Invalid admin secret")

    @app.get("/api/admin/imap-status", dependencies=[Depends(require_admin)])
    def admin_imap_status() -> dict:
        return watcher.status()

    @app.post("/api/admin/imap-check-now", dependencies=[Depends(require_admin)])
    def admin_imap_check_now() -> dict:
        result = watcher.check_once(force=True)
        return {**result, "status": watcher.status()}

    def notification_order(body: PaymentNotificationBody) -> tuple[Optional[int], Optional[str], Optional[PaymentOrderRecord]]:
        parsed_amount, parsed_memo = parse_payment_notification(body.raw_text)
        amount = body.amount_twd if body.amount_twd is not None else parsed_amount
        memo = body.memo_code if body.memo_code is not None else parsed_memo
        order = db.find_matching_open_order(amount, memo, body.allow_amount_only_fallback)
        return amount, memo, order

    @app.post("/api/payments/webhook/auto-match")
    def auto_match(body: PaymentNotificationBody, request: Request) -> dict:
        supplied = request.headers.get("X-Webhook-Secret")
        if not (_secret_matches(supplied, webhook_secret) or _secret_matches(supplied, admin_secret)):
            raise HTTPException(status_code=401, detail="Invalid webhook secret")
        amount, memo, order = notification_order(body)
        paid = db.mark_order_paid(order.order_id, "AUTO_WEBHOOK", body.raw_text[:200]) if order else None
        result = {"matched": paid is not None, "unlocked": paid is not None, "parsed_amount": amount, "parsed_memo": memo}
        if paid is None:
            return {**result, "message": "找不到可自動確認的付款訂單。"}
        return {**result, "order_id": paid.order_id, "project_id": paid.project_id, "message": "付款已確認，專案已解鎖。"}

    @app.get("/api/admin/orders", dependencies=[Depends(require_admin)])
    def admin_list_orders(status: Optional[str] = None) -> list[PaymentOrderRecord]:
        return db.list_orders(status=status)

    @app.post("/api/admin/orders/{order_id}/approve", dependencies=[Depends(require_admin)])
    def admin_approve(order_id: str, body: Optional[PaymentNoteBody] = None) -> dict:
        existing_order(order_id)
        order = db.mark_order_paid(order_id, "ADMIN", body.note if body else "")
        if order is None:
            order = existing_order(order_id)
            if order.status != "PAID":
                raise HTTPException(status_code=409, detail="這筆付款訂單無法核准。")
        return {"order": order, "project_is_unlocked": True}

    @app.post("/api/admin/orders/{order_id}/reject", dependencies=[Depends(require_admin)])
    def admin_reject(order_id: str, body: Optional[PaymentNoteBody] = None) -> dict:
        existing_order(order_id)
        order = db.mark_order_rejected(order_id, body.note if body else "")
        if order is None:
            order = existing_order(order_id)
            if order.status != "REJECTED":
                raise HTTPException(status_code=409, detail="這筆付款訂單無法拒絕。")
        return {"order": order}

    @app.get("/api/admin/payment-settings", dependencies=[Depends(require_admin)])
    def admin_payment_settings() -> PaymentSettings:
        return payment_settings()

    @app.put("/api/admin/payment-settings", dependencies=[Depends(require_admin)])
    def admin_update_payment_settings(settings: PaymentSettings) -> PaymentSettings:
        settings.bank_code, settings.bank_account = _validate_bank_details(settings.bank_code, settings.bank_account)
        image = settings.qr_image_data_url
        if image is not None:
            prefix, _, encoded = image.partition(",")
            try:
                valid = prefix in {
                    "data:image/png;base64", "data:image/jpeg;base64", "data:image/webp;base64",
                    "data:image/gif;base64",
                } and bool(base64.b64decode(encoded, validate=True))
            except (ValueError, binascii.Error):
                valid = False
            if not valid:
                raise HTTPException(status_code=422, detail="QR Code 必須是 Base64 編碼的點陣圖片。")
        return db.save_payment_settings(settings)

    @app.get("/api/admin/twqr-preview", dependencies=[Depends(require_admin)])
    def admin_twqr_preview(
        bank_code: Optional[str] = None,
        bank_account: Optional[str] = None,
        amount_twd: Optional[int] = Query(None, ge=0, le=2_147_483_647),
        memo_code: str = Query("1234", max_length=20),
        include_amount: Optional[bool] = None,
    ) -> dict[str, str]:
        settings = payment_settings()
        code, account = _validate_bank_details(
            settings.bank_code if bank_code is None else bank_code,
            settings.bank_account if bank_account is None else bank_account,
        )
        if not code or not account:
            raise HTTPException(status_code=422, detail="TWQR 預覽需要銀行代碼與銀行帳號。")
        twqr_uri = build_twqr_uri(
            code, account,
            settings.unlock_price_twd if amount_twd is None else amount_twd,
            memo_code,
            settings.include_amount_in_twqr if include_amount is None else include_amount,
        )
        return {"twqr_uri": twqr_uri, "twqr_qr_data_url": generate_twqr_svg_data_url(twqr_uri)}

    @app.post("/api/admin/test-webhook", dependencies=[Depends(require_admin)])
    def admin_test_webhook(body: PaymentNotificationBody) -> dict:
        amount, memo, order = notification_order(body)
        return {
            "parsed_amount": amount, "parsed_memo": memo, "matched": order is not None,
            "order_id": order.order_id if order else None,
            "project_id": order.project_id if order else None,
            "unlocked": False,
            "message": "測試完成，訂單狀態未變更。",
        }

    if static_dir:
        root = Path(static_dir).resolve()
        index = (root / "index.html").resolve()
        if index.is_relative_to(root) and index.is_file():
            assets = (root / "assets").resolve()
            if assets.is_relative_to(root) and assets.is_dir():
                app.mount("/assets", StaticFiles(directory=assets), name="assets")

            @app.get("/{full_path:path}", include_in_schema=False)
            def serve_spa(full_path: str) -> FileResponse:
                if full_path.partition("/")[0].lower() == "api" or "\\" in full_path or ":" in full_path:
                    raise HTTPException(status_code=404)
                try:
                    requested = (root / full_path).resolve()
                except (OSError, ValueError, RuntimeError) as exc:
                    raise HTTPException(status_code=404) from exc
                if not requested.is_relative_to(root):
                    raise HTTPException(status_code=404)
                return FileResponse(requested if requested.is_file() else index)

    return app
