"""Local SQLite persistence layer for projects, candidate runs, official schedules, and audit logs."""

from __future__ import annotations

import json
import os
import secrets
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, Field, SerializeAsAny

from .models import CandidateSolution, ScheduleRequest, SolveResponse


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class ProjectRecord(BaseModel):
    project_id: str
    name: str
    description: str = ""
    created_at: str
    updated_at: str
    version_num: int = 1
    request: ScheduleRequest
    latest_solve: Optional[SerializeAsAny[SolveResponse]] = None
    official_schedule: Optional[CandidateSolution] = None
    access_token: str = ""
    is_unlocked: bool = True
    unlocked_at: Optional[str] = None
    preview_days: Optional[int] = None
    preview_cutoff_date: Optional[str] = None
    masked_days_count: int = 0


class ProjectListItem(BaseModel):
    project_id: str
    name: str
    description: str
    period_start: str
    period_end: str
    target_shifts: list[str]
    staff_count: int
    has_official: bool
    updated_at: str
    access_token: str = ""
    is_unlocked: bool = True


class PaymentOrderRecord(BaseModel):
    order_id: str
    project_id: str
    project_name: str
    memo_code: str
    amount_twd: int
    status: Literal["PENDING", "SUBMITTED", "PAID", "REJECTED", "EXPIRED"]
    payer_hint: str
    payment_method: str
    created_at: str
    submitted_at: Optional[str] = None
    paid_at: Optional[str] = None
    verified_by: Optional[str] = None
    note: str


class PaymentSettings(BaseModel):
    unlock_price_twd: int = Field(29, ge=1, le=2_147_483_647)
    preview_days: int = Field(7, ge=1, le=31)
    bank_code: str = "824"
    bank_name: str = "LINE Bank（連線銀行）"
    bank_account: str = ""
    include_amount_in_twqr: bool = True
    payment_provider_label: str = "LINE Bank (824) TWQR 掃碼轉帳（免申請・0 手續費・永不過期）"
    payment_account_note: str = "支援台灣各大行動銀行與台灣Pay 掃碼自動帶入帳號與 NT$29，請於備註填入 4 碼編號"
    secondary_qr_label: str = "街口／其他永久收款碼（選填・0 手續費）"
    qr_image_data_url: Optional[str] = Field(None, max_length=3_000_000)


_ORDER_SELECT = """
    SELECT o.*, p.name AS project_name
    FROM payment_orders AS o JOIN projects AS p USING (project_id)
"""
_OPEN_ORDER = "o.status IN ('PENDING', 'SUBMITTED')"


class AuditLogEntry(BaseModel):
    id: int
    project_id: str
    action: str
    detail: str
    created_at: str


class SchedulerDatabase:
    def __init__(self, db_path: Optional[str | Path] = None) -> None:
        resolved = db_path or os.environ.get("SCHEDULER_DB_PATH") or str(Path.cwd() / "scheduler.db")
        self.db_path = Path(resolved)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS projects (
                    project_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    version_num INTEGER NOT NULL DEFAULT 1,
                    request_json TEXT NOT NULL,
                    official_schedule_json TEXT
                );

                CREATE TABLE IF NOT EXISTS solve_runs (
                    run_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    response_json TEXT NOT NULL,
                    FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    detail TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS payment_orders (
                    order_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
                    memo_code TEXT NOT NULL,
                    amount_twd INTEGER NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('PENDING', 'SUBMITTED', 'PAID', 'REJECTED', 'EXPIRED')),
                    payer_hint TEXT NOT NULL DEFAULT '',
                    payment_method TEXT NOT NULL DEFAULT 'LINE_PAY',
                    created_at TEXT NOT NULL,
                    submitted_at TEXT,
                    paid_at TEXT,
                    verified_by TEXT,
                    note TEXT NOT NULL DEFAULT ''
                );

                CREATE UNIQUE INDEX IF NOT EXISTS payment_orders_open_memo
                    ON payment_orders (memo_code) WHERE status IN ('PENDING', 'SUBMITTED');
                CREATE INDEX IF NOT EXISTS payment_orders_by_project ON payment_orders (project_id);

                CREATE TABLE IF NOT EXISTS app_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            conn.execute("BEGIN IMMEDIATE")
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(projects)")}
            for name, definition in (
                ("access_token", "TEXT"),
                ("is_unlocked", "INTEGER NOT NULL DEFAULT 0"),
                ("unlocked_at", "TEXT"),
            ):
                if name not in columns:
                    conn.execute(f"ALTER TABLE projects ADD COLUMN {name} {definition}")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS projects_by_token ON projects (access_token)")
            for row in conn.execute("SELECT project_id FROM projects WHERE access_token IS NULL").fetchall():
                conn.execute(
                    "UPDATE projects SET access_token = ? WHERE project_id = ?",
                    (secrets.token_urlsafe(12), row["project_id"]),
                )

    def create_project(self, name: str, request: ScheduleRequest, description: str = "") -> ProjectRecord:
        pid = f"PRJ-{uuid.uuid4().hex[:8].upper()}"
        now = _utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO projects (
                    project_id, name, description, created_at, updated_at, version_num, request_json, access_token
                ) VALUES (?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (pid, name, description, now, now, request.model_dump_json(), secrets.token_urlsafe(12)),
            )
            conn.execute(
                "INSERT INTO audit_logs (project_id, action, detail, created_at) VALUES (?, ?, ?, ?)",
                (pid, "CREATE_PROJECT", f"建立排班專案：{name}", now),
            )
        return self.get_project(pid)  # type: ignore[return-value]

    def list_projects(self, allowed_tokens: Optional[set[str]] = None) -> list[ProjectListItem]:
        where = ""
        params: tuple = ()
        if allowed_tokens is not None:
            if not allowed_tokens:
                return []
            where = "WHERE access_token IN (SELECT value FROM json_each(?)) "
            params = (json.dumps(sorted(allowed_tokens)),)
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT project_id, name, description, updated_at, request_json, official_schedule_json, "
                f"access_token, is_unlocked FROM projects {where}ORDER BY updated_at DESC",
                params,
            ).fetchall()
        items: list[ProjectListItem] = []
        for r in rows:
            req_data = json.loads(r["request_json"])
            items.append(
                ProjectListItem(
                    project_id=r["project_id"],
                    name=r["name"],
                    description=r["description"],
                    period_start=req_data.get("period_start", ""),
                    period_end=req_data.get("period_end", ""),
                    target_shifts=req_data.get("target_shifts", []),
                    staff_count=len(req_data.get("staff", [])),
                    has_official=r["official_schedule_json"] is not None,
                    updated_at=r["updated_at"],
                    access_token=r["access_token"],
                    is_unlocked=bool(r["is_unlocked"]),
                )
            )
        return items

    def get_project(self, project_id: str) -> Optional[ProjectRecord]:
        return self._load_project("project_id", project_id)

    def get_project_by_token(self, access_token: str) -> Optional[ProjectRecord]:
        return self._load_project("access_token", access_token)

    def _load_project(self, key: Literal["project_id", "access_token"], value: str) -> Optional[ProjectRecord]:
        with self._connect() as conn:
            row = conn.execute(f"SELECT * FROM projects WHERE {key} = ?", (value,)).fetchone()
            if row is None:
                return None
            run_row = conn.execute(
                "SELECT response_json FROM solve_runs WHERE project_id = ? ORDER BY created_at DESC LIMIT 1",
                (row["project_id"],),
            ).fetchone()

        latest_solve = (
            SolveResponse.model_validate_json(run_row["response_json"]) if run_row is not None else None
        )
        official = (
            CandidateSolution.model_validate_json(row["official_schedule_json"])
            if row["official_schedule_json"] is not None
            else None
        )
        return ProjectRecord(
            project_id=row["project_id"],
            name=row["name"],
            description=row["description"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            version_num=row["version_num"],
            request=ScheduleRequest.model_validate_json(row["request_json"]),
            latest_solve=latest_solve,
            official_schedule=official,
            access_token=row["access_token"],
            is_unlocked=bool(row["is_unlocked"]),
            unlocked_at=row["unlocked_at"],
        )

    def update_project(
        self,
        project_id: str,
        request: ScheduleRequest,
        name: Optional[str] = None,
        description: Optional[str] = None,
        audit_detail: str = "更新專案資料與排班規則",
    ) -> Optional[ProjectRecord]:
        existing = self.get_project(project_id)
        if existing is None:
            return None
        now = _utc_now_iso()
        new_name = name if name is not None else existing.name
        new_desc = description if description is not None else existing.description
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE projects
                SET name = ?, description = ?, updated_at = ?, version_num = version_num + 1, request_json = ?
                WHERE project_id = ?
                """,
                (new_name, new_desc, now, request.model_dump_json(), project_id),
            )
            conn.execute(
                "INSERT INTO audit_logs (project_id, action, detail, created_at) VALUES (?, ?, ?, ?)",
                (project_id, "UPDATE_PROJECT", audit_detail, now),
            )
        return self.get_project(project_id)

    def delete_project(self, project_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM projects WHERE project_id = ?", (project_id,))
            return cur.rowcount > 0

    def save_solve_run(self, project_id: str, response: SolveResponse) -> str:
        run_id = f"RUN-{uuid.uuid4().hex[:8].upper()}"
        now = _utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO solve_runs (run_id, project_id, created_at, response_json) VALUES (?, ?, ?, ?)",
                (run_id, project_id, now, response.model_dump_json()),
            )
            conn.execute("UPDATE projects SET updated_at = ? WHERE project_id = ?", (now, project_id))
            conn.execute(
                "INSERT INTO audit_logs (project_id, action, detail, created_at) VALUES (?, ?, ?, ?)",
                (
                    project_id,
                    "SOLVE_RUN",
                    f"執行排班求解 ({response.outcome.value})，產出 {len(response.solutions)} 套候選方案",
                    now,
                ),
            )
        return run_id

    def save_official_schedule(self, project_id: str, solution: CandidateSolution) -> Optional[ProjectRecord]:
        now = _utc_now_iso()
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE projects
                SET official_schedule_json = ?, updated_at = ?, version_num = version_num + 1
                WHERE project_id = ?
                """,
                (solution.model_dump_json(), now, project_id),
            )
            if cur.rowcount == 0:
                return None
            conn.execute(
                "INSERT INTO audit_logs (project_id, action, detail, created_at) VALUES (?, ?, ?, ?)",
                (
                    project_id,
                    "CONFIRM_OFFICIAL",
                    f"確認正式班表版本：{solution.strategy_name} ({solution.solution_id})",
                    now,
                ),
            )
        return self.get_project(project_id)

    def get_audit_logs(self, project_id: str, limit: int = 50) -> list[AuditLogEntry]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, project_id, action, detail, created_at FROM audit_logs "
                "WHERE project_id = ? ORDER BY id DESC LIMIT ?",
                (project_id, limit),
            ).fetchall()
        return [AuditLogEntry(**dict(r)) for r in rows]

    @staticmethod
    def _unlock_project(conn: sqlite3.Connection, project_id: str, detail: str, now: str) -> None:
        updated = conn.execute(
            "UPDATE projects SET is_unlocked = 1, unlocked_at = ?, updated_at = ? "
            "WHERE project_id = ? AND is_unlocked = 0",
            (now, now, project_id),
        )
        if updated.rowcount:
            conn.execute(
                "INSERT INTO audit_logs (project_id, action, detail, created_at) VALUES (?, 'UNLOCK_PROJECT', ?, ?)",
                (project_id, detail, now),
            )
            conn.execute(
                "UPDATE payment_orders SET status = 'EXPIRED' "
                "WHERE project_id = ? AND status IN ('PENDING', 'SUBMITTED')",
                (project_id,),
            )

    def unlock_project(self, project_id: str, audit_detail: str) -> Optional[ProjectRecord]:
        with self._connect() as conn:
            self._unlock_project(conn, project_id, audit_detail, _utc_now_iso())
        return self.get_project(project_id)

    def create_or_get_open_order(
        self, project_id: str, amount_twd: int, payment_method: str = "LINE_PAY"
    ) -> PaymentOrderRecord:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            project = conn.execute("SELECT is_unlocked FROM projects WHERE project_id = ?", (project_id,)).fetchone()
            if project is None:
                raise LookupError(project_id)
            if project["is_unlocked"]:
                raise ValueError("Project is already unlocked")
            row = conn.execute(
                f"{_ORDER_SELECT} WHERE o.project_id = ? AND o.amount_twd = ? AND {_OPEN_ORDER}",
                (project_id, amount_twd),
            ).fetchone()
            if row is not None:
                return PaymentOrderRecord(**dict(row))
            codes = {str(code) for code in range(1000, 10000)}
            history = conn.execute("SELECT DISTINCT memo_code FROM payment_orders").fetchall()
            available = codes.difference(row["memo_code"] for row in history)
            if not available:
                used = conn.execute(f"SELECT memo_code FROM payment_orders AS o WHERE {_OPEN_ORDER}").fetchall()
                available = codes.difference(row["memo_code"] for row in used)
            if not available:
                raise ValueError("All payment memo codes are in use")
            order_id = f"ORD-{uuid.uuid4().hex.upper()}"
            conn.execute(
                "INSERT INTO payment_orders (order_id, project_id, memo_code, amount_twd, status, payment_method, "
                "created_at) VALUES (?, ?, ?, ?, 'PENDING', ?, ?)",
                (order_id, project_id, secrets.choice(sorted(available)), amount_twd, payment_method, _utc_now_iso()),
            )
            return PaymentOrderRecord(**dict(self._get_order_row(conn, order_id)))

    @staticmethod
    def _get_order_row(conn: sqlite3.Connection, order_id: str) -> Optional[sqlite3.Row]:
        return conn.execute(f"{_ORDER_SELECT} WHERE o.order_id = ?", (order_id,)).fetchone()

    def get_order(self, order_id: str) -> Optional[PaymentOrderRecord]:
        with self._connect() as conn:
            row = self._get_order_row(conn, order_id)
        return PaymentOrderRecord(**dict(row)) if row is not None else None

    def submit_order_proof(self, order_id: str, payer_hint: str) -> Optional[PaymentOrderRecord]:
        with self._connect() as conn:
            changed = conn.execute(
                "UPDATE payment_orders SET status = 'SUBMITTED', payer_hint = ?, submitted_at = ? "
                "WHERE order_id = ? AND status = 'PENDING'",
                (payer_hint, _utc_now_iso(), order_id),
            )
            if not changed.rowcount:
                return None
            return PaymentOrderRecord(**dict(self._get_order_row(conn, order_id)))

    def mark_order_paid(self, order_id: str, verified_by: str, note: str = "") -> Optional[PaymentOrderRecord]:
        now = _utc_now_iso()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = self._get_order_row(conn, order_id)
            if row is None or row["status"] not in ("PENDING", "SUBMITTED"):
                return None
            if verified_by == "AUTO_WEBHOOK" and note and conn.execute(
                "SELECT 1 FROM payment_orders WHERE verified_by = ? AND amount_twd = ? AND note = ? LIMIT 1",
                (verified_by, row["amount_twd"], note),
            ).fetchone():
                return None
            conn.execute(
                "UPDATE payment_orders SET status = 'PAID', paid_at = ?, verified_by = ?, note = ? WHERE order_id = ?",
                (now, verified_by, note, order_id),
            )
            self._unlock_project(conn, row["project_id"], f"{order_id} ({verified_by})", now)
            return PaymentOrderRecord(**dict(self._get_order_row(conn, order_id)))

    def mark_order_rejected(self, order_id: str, note: str = "") -> Optional[PaymentOrderRecord]:
        with self._connect() as conn:
            changed = conn.execute(
                "UPDATE payment_orders SET status = 'REJECTED', note = ? "
                "WHERE order_id = ? AND status IN ('PENDING', 'SUBMITTED')",
                (note, order_id),
            )
            if not changed.rowcount:
                return None
            return PaymentOrderRecord(**dict(self._get_order_row(conn, order_id)))

    def list_orders(self, status: Optional[str] = None, limit: int = 100) -> list[PaymentOrderRecord]:
        where, params = ("", ()) if status is None else ("WHERE o.status = ?", (status,))
        with self._connect() as conn:
            rows = conn.execute(f"{_ORDER_SELECT} {where} ORDER BY o.created_at DESC LIMIT ?", (*params, limit))
            return [PaymentOrderRecord(**dict(row)) for row in rows]

    def find_matching_open_order(
        self, amount_twd: Optional[int], memo_code: Optional[str], allow_amount_only_fallback: bool = False
    ) -> Optional[PaymentOrderRecord]:
        if amount_twd is None or (memo_code is None and not allow_amount_only_fallback):
            return None
        where, params = ("", ()) if memo_code is None else ("AND o.memo_code = ?", (memo_code,))
        with self._connect() as conn:
            rows = conn.execute(
                f"{_ORDER_SELECT} WHERE {_OPEN_ORDER} AND o.amount_twd = ? {where} LIMIT 2",
                (amount_twd, *params),
            ).fetchall()
        return PaymentOrderRecord(**dict(rows[0])) if len(rows) == 1 else None

    def get_payment_settings(self, default_price: int = 29, default_preview_days: int = 7) -> PaymentSettings:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM app_settings WHERE key = 'payment_settings'").fetchone()
        if row is not None:
            return PaymentSettings.model_validate_json(row["value"])
        settings = PaymentSettings(unlock_price_twd=default_price, preview_days=default_preview_days)
        settings.payment_account_note = settings.payment_account_note.replace("NT$29", f"NT${default_price}")
        return settings

    def save_payment_settings(self, settings: PaymentSettings) -> PaymentSettings:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO app_settings (key, value, updated_at) VALUES ('payment_settings', ?, ?) "
                "ON CONFLICT (key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                (settings.model_dump_json(), _utc_now_iso()),
            )
        return settings
