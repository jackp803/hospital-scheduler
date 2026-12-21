export type ShiftType = "DAY" | "EVENING" | "NIGHT";
export type LeaveCategory =
  | "REGULAR_OFF"
  | "REST_DAY"
  | "ANNUAL"
  | "NATIONAL_HOLIDAY"
  | "LONG_LEAVE"
  | "SICK"
  | "PERSONAL"
  | "OTHER";
export type LeaveLockLevel = "MANDATORY" | "REQUESTED" | "SCHEDULED_OFF";
export type LaborSystem = "STANDARD" | "FLEX_2W" | "FLEX_4W";
export type CellState = "UNASSIGNED" | "WORK" | "OFF" | "UNKNOWN";
export type ScheduleStatus = "ADOPTABLE" | "NEEDS_COORDINATION" | "INCOMPLETE";
export type SolverOutcomeStatus = "OPTIMAL" | "FEASIBLE" | "INFEASIBLE" | "UNKNOWN";
export type CoordinationType = "LEAVE_ADJUSTMENT" | "CROSS_SHIFT_SUPPORT" | "CHAIN_SWAP";
export type CoordinationDecision = "PENDING" | "APPROVED" | "REJECTED" | "CONDITIONAL" | "INVALIDATED";

export interface StaffMember {
  staff_id: string;
  name: string;
  home_shift: ShiftType;
  support_shifts: ShiftType[];
  formal_leader_shifts: ShiftType[];
  backup_leader_shifts: ShiftType[];
  seniority_years: number;
  can_work_independently: boolean;
  can_mentor: boolean;
  is_junior: boolean;
  min_shifts_in_period?: number | null;
  max_shifts_in_period?: number | null;
  target_shifts_in_period?: number | null;
  prior_holiday_off_count: number;
  active: boolean;
}

export interface LeaveEntry {
  staff_id: string;
  date: string;
  lock_level: LeaveLockLevel;
  category: LeaveCategory;
  note?: string;
  source?: string;
}

export interface DailyShiftDemand {
  date: string;
  shift: ShiftType;
  min_staff: number;
  max_staff: number;
  ideal_staff?: number | null;
  require_leader: boolean;
  leader_included_in_count: boolean;
  min_independent_staff: number;
  max_junior_staff?: number | null;
  min_mentors_per_junior: number;
  leader_can_mentor: boolean;
}

export interface ExistingAssignment {
  staff_id: string;
  date: string;
  state: CellState;
  shift?: ShiftType | null;
  is_leader: boolean;
  leave_category?: LeaveCategory | null;
  locked: boolean;
  is_external_shift_baseline: boolean;
}

export interface ObjectiveWeights {
  backup_leader: number;
  streak5_total: number;
  streak5_concentration: number;
  streak4_total: number;
  streak4_concentration: number;
  holiday_fairness_spread: number;
  holiday_fairness_dev: number;
  workload_spread: number;
  workload_target_dev: number;
  leader_load_spread: number;
  ideal_staff_dev: number;
  change_from_baseline: number;
  leave_adjustment: number;
  cross_shift_support: number;
  chain_swap_change: number;
}

export interface SchedulingRules {
  labor_system: LaborSystem;
  cycle_anchor_date: string;
  min_off_days_per_14d: number;
  enforce_statutory_leave_types: boolean;
  max_consecutive_work_days: number;
  min_rest_hours_between_shifts: number;
  allow_multiple_shifts_per_day: boolean;
  holidays: string[];
  weights: ObjectiveWeights;
}

export interface CoordinationFeedback {
  coordination_id: string;
  type: CoordinationType;
  staff_id: string;
  date: string;
  from_shift?: ShiftType | null;
  to_shift?: ShiftType | null;
  decision: CoordinationDecision;
  condition_assignments?: ExistingAssignment[];
  note?: string;
}

export interface ScheduleRequest {
  period_start: string;
  period_end: string;
  target_shifts: ShiftType[];
  staff: StaffMember[];
  demands: DailyShiftDemand[];
  leaves: LeaveEntry[];
  prior_history: ExistingAssignment[];
  existing_assignments: ExistingAssignment[];
  rules: SchedulingRules;
  coordination_feedbacks: CoordinationFeedback[];
  max_solutions: number;
  time_limit_seconds: number;
  enable_coordination_search: boolean;
}

export interface ScheduleAssignment {
  staff_id: string;
  date: string;
  state: CellState;
  shift?: ShiftType | null;
  is_leader: boolean;
  is_backup_leader: boolean;
  leave_lock_level?: LeaveLockLevel | null;
  leave_category?: LeaveCategory | null;
  is_pending_coordination: boolean;
  coordination_id?: string | null;
  locked: boolean;
}

export interface CoordinationItem {
  coordination_id: string;
  type: CoordinationType;
  reason: string;
  staff_id: string;
  staff_name: string;
  date: string;
  original_arrangement: string;
  proposed_arrangement: string;
  side_effects: string[];
  approvers: string[];
  decision: CoordinationDecision;
  related_items: string[];
}

export interface Violation {
  code: string;
  severity: "ERROR" | "WARNING";
  message: string;
  date?: string | null;
  shift?: ShiftType | null;
  staff_id?: string | null;
}

export interface StaffSummary {
  staff_id: string;
  name: string;
  home_shift: ShiftType;
  total_work_days: number;
  total_off_days: number;
  formal_leader_count: number;
  backup_leader_count: number;
  max_consecutive_work: number;
  streak4_count: number;
  streak5_count: number;
  holiday_off_count: number;
  holiday_work_count: number;
  effective_holiday_off_total: number;
  cross_shift_days: number;
  adjusted_requested_leaves: number;
}

export interface ValidationReport {
  passed: boolean;
  status: ScheduleStatus;
  error_count: number;
  warning_count: number;
  violations: Violation[];
  incomplete_checks: string[];
  staff_summaries: StaffSummary[];
}

export interface CandidateMetrics {
  confirmed_gap_count: number;
  pending_coordination_count: number;
  cross_shift_support_count: number;
  cross_shift_staff_count: number;
  leave_adjustment_count: number;
  backup_leader_count: number;
  total_streak5_count: number;
  max_streak5_per_staff: number;
  total_streak4_count: number;
  max_streak4_per_staff: number;
  holiday_off_min: number;
  holiday_off_max: number;
  holiday_off_spread: number;
  work_days_min: number;
  work_days_max: number;
  baseline_changes: number;
  objective_score: number;
}

export interface CandidateSolution {
  solution_id: string;
  strategy_name: string;
  strategy_description: string;
  status: ScheduleStatus;
  assignments: ScheduleAssignment[];
  coordination_items: CoordinationItem[];
  metrics: CandidateMetrics;
  validation: ValidationReport;
}

export interface PreflightIssue {
  code: string;
  severity: "ERROR" | "WARNING";
  message: string;
  date?: string | null;
  shift?: ShiftType | null;
  staff_id?: string | null;
}

export interface PreflightReport {
  ok: boolean;
  issues: PreflightIssue[];
  tight_dates: Array<Record<string, unknown>>;
}

export interface GapDiagnosis {
  summary: string;
  reasons: string[];
  conflict_dates: string[];
  needs_external_shift_import: boolean;
}

interface PreviewInfo {
  preview_days?: number | null;
  preview_cutoff_date?: string | null;
  masked_days_count?: number;
  is_unlocked?: boolean;
}

export interface SolveResponse extends PreviewInfo {
  outcome: SolverOutcomeStatus;
  preflight: PreflightReport;
  solutions: CandidateSolution[];
  diagnosis?: GapDiagnosis | null;
  solve_time_ms: number;
}

export interface ProjectListItem {
  access_token: string;
  is_unlocked: boolean;
  project_id: string;
  name: string;
  description: string;
  period_start: string;
  period_end: string;
  target_shifts: ShiftType[];
  staff_count: number;
  has_official: boolean;
  updated_at: string;
}

export interface ProjectRecord extends PreviewInfo {
  access_token: string;
  is_unlocked: boolean;
  unlocked_at?: string | null;
  masked_days_count: number;
  project_id: string;
  name: string;
  description: string;
  created_at: string;
  updated_at: string;
  version_num: number;
  request: ScheduleRequest;
  latest_solve?: SolveResponse | null;
  official_schedule?: CandidateSolution | null;
}

export interface PaymentSettings {
  unlock_price_twd: number;
  preview_days: number;
  bank_code: string;
  bank_name: string;
  bank_account: string;
  include_amount_in_twqr: boolean;
  secondary_qr_label: string;
  payment_provider_label: string;
  payment_account_note: string;
  qr_image_data_url: string | null;
}

export interface AppConfig extends Omit<PaymentSettings, "bank_account"> {
  web_mode: boolean;
  has_payment_qr: boolean;
  has_bank_twqr: boolean;
  has_secondary_qr: boolean;
}

export interface PaymentOrderRecord {
  order_id: string;
  project_id: string;
  project_name: string;
  memo_code: string;
  amount_twd: number;
  status: "PENDING" | "SUBMITTED" | "PAID" | "REJECTED" | "EXPIRED";
  payer_hint: string;
  payment_method: string;
  created_at: string;
  submitted_at: string | null;
  paid_at: string | null;
  verified_by: string | null;
  note: string;
}

export interface CreateOrderResponse extends Omit<PaymentSettings, "unlock_price_twd" | "preview_days" | "include_amount_in_twqr"> {
  order: PaymentOrderRecord;
  twqr_uri: string | null;
  twqr_qr_data_url: string | null;
}

export interface OrderStatus {
  order: PaymentOrderRecord;
  project_is_unlocked: boolean;
}

export interface WebhookTestResult {
  parsed_amount: number | null;
  parsed_memo: string | null;
  matched: boolean;
  order_id: string | null;
  project_id: string | null;
  unlocked: boolean;
  message: string;
}

export interface ScenarioMeta {
  key: string;
  title: string;
  description: string;
}

export interface ImportCheckMessage {
  severity: "ERROR" | "WARNING" | "INFO";
  code: string;
  message: string;
  source: string;
}

export interface ImportPreviewResult {
  can_commit: boolean;
  error_count: number;
  warning_count: number;
  messages: ImportCheckMessage[];
  summary: Record<string, number>;
}

export const SHIFT_LABEL: Record<ShiftType, string> = {
  DAY: "白班",
  EVENING: "小夜",
  NIGHT: "大夜",
};

export const STATUS_LABEL: Record<ScheduleStatus, string> = {
  ADOPTABLE: "可採用",
  NEEDS_COORDINATION: "待協調",
  INCOMPLETE: "仍有缺口／未完成",
};

export const COORD_TYPE_LABEL: Record<CoordinationType, string> = {
  LEAVE_ADJUSTMENT: "本班畫假協調",
  CROSS_SHIFT_SUPPORT: "跨班支援借調",
  CHAIN_SWAP: "原班連動補位",
};

declare global {
  interface Window {
    desktopApi?: {
      getApiBaseUrl: () => Promise<string>;
      saveBinaryFile: (defaultName: string, base64Data: string) => Promise<{ saved: boolean; filePath?: string }>;
      platform: string;
    };
  }
}
