"""Core Pydantic v2 data contract for the hospital 3-shift scheduling engine."""

from __future__ import annotations

from datetime import date as Date
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field, model_validator


class ShiftType(str, Enum):
    DAY = "DAY"          # 白班
    EVENING = "EVENING"  # 小夜
    NIGHT = "NIGHT"      # 大夜


class LeaveCategory(str, Enum):
    REGULAR_OFF = "REGULAR_OFF"            # 例假
    REST_DAY = "REST_DAY"                  # 休息日
    ANNUAL = "ANNUAL"                      # 特休
    NATIONAL_HOLIDAY = "NATIONAL_HOLIDAY"  # 國定假日
    LONG_LEAVE = "LONG_LEAVE"              # 長假／必休文件
    SICK = "SICK"                          # 病假
    PERSONAL = "PERSONAL"                  # 事假
    OTHER = "OTHER"                        # 其他假別


class LeaveLockLevel(str, Enum):
    MANDATORY = "MANDATORY"          # 必休：絕不排班，不列入一般調假協調
    REQUESTED = "REQUESTED"          # 一般畫假：預設保留，僅無解時可建議協調
    SCHEDULED_OFF = "SCHEDULED_OFF"  # 系統自動安排的排休


class LaborSystem(str, Enum):
    STANDARD = "STANDARD"  # 一般工時：每 7 日 1 例假 + 1 休息日
    FLEX_2W = "FLEX_2W"    # 二週彈性工時：每 7 日 >= 1 例假，每 14 日例假+休息日 >= 4
    FLEX_4W = "FLEX_4W"    # 四週彈性工時：每 14 日 >= 2 例假，每 28 日例假+休息日 >= 8


class CellState(str, Enum):
    UNASSIGNED = "UNASSIGNED"
    WORK = "WORK"
    OFF = "OFF"
    UNKNOWN = "UNKNOWN"  # 尚未取得的資料，絕不可誤算為休假


class ScheduleStatus(str, Enum):
    ADOPTABLE = "ADOPTABLE"                    # 可採用
    NEEDS_COORDINATION = "NEEDS_COORDINATION"  # 待協調
    INCOMPLETE = "INCOMPLETE"                  # 仍有缺口／未完成驗證


class SolverOutcomeStatus(str, Enum):
    OPTIMAL = "OPTIMAL"
    FEASIBLE = "FEASIBLE"
    INFEASIBLE = "INFEASIBLE"  # 數學上已證明無解
    UNKNOWN = "UNKNOWN"        # 超時或未完成求解，不可誤判為人力不足


class CoordinationType(str, Enum):
    LEAVE_ADJUSTMENT = "LEAVE_ADJUSTMENT"        # 本班畫假協調
    CROSS_SHIFT_SUPPORT = "CROSS_SHIFT_SUPPORT"  # 跨班支援借調
    CHAIN_SWAP = "CHAIN_SWAP"                    # 連動換班／補位


class CoordinationDecision(str, Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    CONDITIONAL = "CONDITIONAL"
    INVALIDATED = "INVALIDATED"


class ViolationSeverity(str, Enum):
    ERROR = "ERROR"      # 違反硬性規則，禁止確認為正式班表
    WARNING = "WARNING"  # 未完成驗證（如缺上期資料）或軟性提醒


class ShiftDefinition(BaseModel):
    shift: ShiftType
    name: str
    # Offset in minutes from 00:00 of the schedule date (e.g. DAY=480, EVENING=960, NIGHT=1440)
    start_offset_minutes: int = Field(..., ge=0, le=2880)
    duration_minutes: int = Field(480, gt=0, le=1440)

    @property
    def end_offset_minutes(self) -> int:
        return self.start_offset_minutes + self.duration_minutes


def default_shift_definitions() -> dict[ShiftType, ShiftDefinition]:
    return {
        ShiftType.DAY: ShiftDefinition(
            shift=ShiftType.DAY, name="白班", start_offset_minutes=8 * 60, duration_minutes=8 * 60
        ),
        ShiftType.EVENING: ShiftDefinition(
            shift=ShiftType.EVENING, name="小夜班", start_offset_minutes=16 * 60, duration_minutes=8 * 60
        ),
        ShiftType.NIGHT: ShiftDefinition(
            shift=ShiftType.NIGHT, name="大夜班", start_offset_minutes=24 * 60, duration_minutes=8 * 60
        ),
    }


class StaffMember(BaseModel):
    staff_id: str
    name: str
    home_shift: ShiftType
    support_shifts: list[ShiftType] = Field(default_factory=list)
    formal_leader_shifts: list[ShiftType] = Field(default_factory=list)
    backup_leader_shifts: list[ShiftType] = Field(default_factory=list)
    seniority_years: float = Field(0.0, ge=0.0)
    can_work_independently: bool = True
    can_mentor: bool = False
    is_junior: bool = False
    min_shifts_in_period: Optional[int] = Field(None, ge=0)
    max_shifts_in_period: Optional[int] = Field(None, ge=0)
    target_shifts_in_period: Optional[int] = Field(None, ge=0)
    prior_holiday_off_count: int = Field(0, ge=0)
    active: bool = True

    def can_work_shift(self, shift: ShiftType, allow_cross_shift: bool = False) -> bool:
        if shift == self.home_shift:
            return True
        return allow_cross_shift and shift in self.support_shifts

    def is_formal_leader_for(self, shift: ShiftType) -> bool:
        return shift in self.formal_leader_shifts

    def is_backup_leader_for(self, shift: ShiftType) -> bool:
        return shift in self.backup_leader_shifts

    def can_lead_shift(self, shift: ShiftType) -> bool:
        return self.is_formal_leader_for(shift) or self.is_backup_leader_for(shift)

    @model_validator(mode="after")
    def _check_shift_bounds(self) -> "StaffMember":
        if (
            self.min_shifts_in_period is not None
            and self.max_shifts_in_period is not None
            and self.min_shifts_in_period > self.max_shifts_in_period
        ):
            raise ValueError(
                f"Staff {self.staff_id}: min_shifts_in_period ({self.min_shifts_in_period}) "
                f"> max_shifts_in_period ({self.max_shifts_in_period})"
            )
        return self


class LeaveEntry(BaseModel):
    staff_id: str
    date: Date
    lock_level: LeaveLockLevel
    category: LeaveCategory = LeaveCategory.REST_DAY
    note: str = ""
    source: str = ""


class DailyShiftDemand(BaseModel):
    date: Date
    shift: ShiftType
    min_staff: int = Field(..., ge=0)
    max_staff: int = Field(..., ge=0)
    ideal_staff: Optional[int] = Field(None, ge=0)
    require_leader: bool = True
    leader_included_in_count: bool = True
    min_independent_staff: int = Field(0, ge=0)
    max_junior_staff: Optional[int] = Field(None, ge=0)
    # e.g. 0.5 means each mentor can support at most 2 juniors (mentors >= ceil(juniors * 0.5))
    min_mentors_per_junior: float = Field(0.0, ge=0.0)
    leader_can_mentor: bool = True

    @model_validator(mode="after")
    def _check_bounds(self) -> "DailyShiftDemand":
        if self.min_staff > self.max_staff:
            raise ValueError(
                f"Demand {self.date} {self.shift}: min_staff ({self.min_staff}) > max_staff ({self.max_staff})"
            )
        if self.ideal_staff is not None and not (self.min_staff <= self.ideal_staff <= self.max_staff):
            raise ValueError(
                f"Demand {self.date} {self.shift}: ideal_staff ({self.ideal_staff}) "
                f"must be within [{self.min_staff}, {self.max_staff}]"
            )
        return self


class ExistingAssignment(BaseModel):
    staff_id: str
    date: Date
    state: CellState
    shift: Optional[ShiftType] = None
    is_leader: bool = False
    leave_category: Optional[LeaveCategory] = None
    locked: bool = False
    assumed_rest: bool = False
    is_external_shift_baseline: bool = False

    @model_validator(mode="after")
    def _check_work_shift(self) -> "ExistingAssignment":
        if self.state == CellState.WORK and self.shift is None:
            raise ValueError(f"Assignment {self.staff_id} on {self.date}: state=WORK requires shift")
        if self.state != CellState.WORK and self.is_leader:
            raise ValueError(f"Assignment {self.staff_id} on {self.date}: non-WORK cannot be leader")
        return self


class ObjectiveWeights(BaseModel):
    backup_leader: int = 1000         # 非必要少用候補 Leader
    streak5_total: int = 350          # 完整連 5 段數
    streak5_concentration: int = 450  # 同人多次連 5 額外懲罰
    streak4_total: int = 80           # 完整連 4 段數
    streak4_concentration: int = 90   # 同人多次連 4 額外懲罰
    holiday_fairness_spread: int = 220  # 假日休假差距 (max - min)
    holiday_fairness_dev: int = 40      # 個別人員假日休假偏離平均
    workload_spread: int = 60         # 班數／工作量差距
    workload_target_dev: int = 35     # 偏離個人應排班數目標
    leader_load_spread: int = 45      # 正式 Leader 帶班次數差距
    ideal_staff_dev: int = 25         # 偏離每日理想人數
    change_from_baseline: int = 30    # 與基準班表改動量
    # Coordination penalties (only active in Stage 2 coordination search)
    leave_adjustment: int = 10000
    cross_shift_support: int = 8000
    chain_swap_change: int = 3000


class SchedulingRules(BaseModel):
    labor_system: LaborSystem = LaborSystem.FLEX_2W
    cycle_anchor_date: Date
    min_off_days_per_14d: int = Field(4, ge=0, le=14)
    enforce_statutory_leave_types: bool = False
    max_consecutive_work_days: int = Field(5, ge=1, le=14)
    min_rest_hours_between_shifts: float = Field(11.0, ge=0.0, le=48.0)
    allow_multiple_shifts_per_day: bool = False
    holidays: list[Date] = Field(default_factory=list)
    weights: ObjectiveWeights = Field(default_factory=ObjectiveWeights)


class CoordinationFeedback(BaseModel):
    coordination_id: str
    type: CoordinationType
    staff_id: str
    date: Date
    from_shift: Optional[ShiftType] = None
    to_shift: Optional[ShiftType] = None
    decision: CoordinationDecision
    condition_assignments: list[ExistingAssignment] = Field(default_factory=list)
    note: str = ""


class ScheduleRequest(BaseModel):
    period_start: Date
    period_end: Date
    target_shifts: list[ShiftType] = Field(default_factory=lambda: [ShiftType.EVENING])
    shift_definitions: dict[ShiftType, ShiftDefinition] = Field(default_factory=default_shift_definitions)
    staff: list[StaffMember]
    demands: list[DailyShiftDemand]
    leaves: list[LeaveEntry] = Field(default_factory=list)
    prior_history: list[ExistingAssignment] = Field(default_factory=list)
    existing_assignments: list[ExistingAssignment] = Field(default_factory=list)
    rules: SchedulingRules
    coordination_feedbacks: list[CoordinationFeedback] = Field(default_factory=list)
    max_solutions: int = Field(4, ge=1, le=10)
    time_limit_seconds: float = Field(10.0, gt=0.1, le=120.0)
    enable_coordination_search: bool = True

    @model_validator(mode="after")
    def _check_dates(self) -> "ScheduleRequest":
        if self.period_end < self.period_start:
            raise ValueError("period_end must be >= period_start")
        if not self.target_shifts:
            raise ValueError("target_shifts must not be empty")
        return self


class ScheduleAssignment(BaseModel):
    staff_id: str
    date: Date
    state: CellState
    shift: Optional[ShiftType] = None
    is_leader: bool = False
    is_backup_leader: bool = False
    leave_lock_level: Optional[LeaveLockLevel] = None
    leave_category: Optional[LeaveCategory] = None
    is_pending_coordination: bool = False
    coordination_id: Optional[str] = None
    locked: bool = False


class CoordinationItem(BaseModel):
    coordination_id: str
    type: CoordinationType
    reason: str
    to_shift: Optional[ShiftType] = None
    staff_id: str
    staff_name: str
    date: Date
    original_arrangement: str
    proposed_arrangement: str
    side_effects: list[str] = Field(default_factory=list)
    approvers: list[str] = Field(default_factory=list)
    decision: CoordinationDecision = CoordinationDecision.PENDING
    related_items: list[str] = Field(default_factory=list)


class Violation(BaseModel):
    code: str
    severity: ViolationSeverity
    message: str
    date: Optional[Date] = None
    shift: Optional[ShiftType] = None
    staff_id: Optional[str] = None


class StaffSummary(BaseModel):
    staff_id: str
    name: str
    home_shift: ShiftType
    total_work_days: int
    total_off_days: int
    formal_leader_count: int
    backup_leader_count: int
    max_consecutive_work: int
    streak4_count: int
    streak5_count: int
    holiday_off_count: int
    holiday_work_count: int
    effective_holiday_off_total: int  # 本期 + prior_holiday_off_count
    cross_shift_days: int
    adjusted_requested_leaves: int


class ValidationReport(BaseModel):
    passed: bool
    status: ScheduleStatus
    error_count: int
    warning_count: int
    violations: list[Violation] = Field(default_factory=list)
    incomplete_checks: list[str] = Field(default_factory=list)
    staff_summaries: list[StaffSummary] = Field(default_factory=list)


class CandidateMetrics(BaseModel):
    confirmed_gap_count: int
    pending_coordination_count: int
    cross_shift_support_count: int
    cross_shift_staff_count: int
    leave_adjustment_count: int
    backup_leader_count: int
    target_streak5_count: int = 0
    target_streak4_count: int = 0
    total_streak5_count: int
    max_streak5_per_staff: int
    total_streak4_count: int
    max_streak4_per_staff: int
    holiday_off_min: int
    holiday_off_max: int
    holiday_off_spread: int
    work_days_min: int
    work_days_max: int
    baseline_changes: int
    objective_score: int


class CandidateSolution(BaseModel):
    solution_id: str
    strategy_name: str
    strategy_description: str
    status: ScheduleStatus
    assignments: list[ScheduleAssignment]
    coordination_items: list[CoordinationItem] = Field(default_factory=list)
    metrics: CandidateMetrics
    validation: ValidationReport


class PreflightIssue(BaseModel):
    code: str
    severity: ViolationSeverity
    message: str
    date: Optional[Date] = None
    shift: Optional[ShiftType] = None
    staff_id: Optional[str] = None


class PreflightReport(BaseModel):
    ok: bool
    issues: list[PreflightIssue] = Field(default_factory=list)
    tight_dates: list[dict] = Field(default_factory=list)


class GapDiagnosis(BaseModel):
    summary: str
    reasons: list[str] = Field(default_factory=list)
    conflict_dates: list[Date] = Field(default_factory=list)
    needs_external_shift_import: bool = False


class SolveResponse(BaseModel):
    request_fingerprint: Optional[str] = None
    outcome: SolverOutcomeStatus
    preflight: PreflightReport
    solutions: list[CandidateSolution] = Field(default_factory=list)
    diagnosis: Optional[GapDiagnosis] = None
    solve_time_ms: int = 0
