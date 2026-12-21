"""Reconcile bank notification emails using the standard library IMAP client."""

from __future__ import annotations

import html
import imaplib
import os
import re
import ssl
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.errors import HeaderParseError
from email.header import decode_header
from email.message import Message
from email.parser import BytesParser
from threading import TIMEOUT_MAX, Event, Lock, Thread, current_thread

from .db import SchedulerDatabase
from .paywall import parse_payment_notification


@dataclass(frozen=True)
class ImapWatcherConfig:
    host: str = ""
    port: int = 993
    username: str = ""
    password: str = field(default="", repr=False)
    folder: str = "INBOX"
    sender_filter: str = ""
    poll_seconds: int = 15
    allow_amount_only_fallback: bool = False

    @property
    def enabled(self) -> bool:
        return bool(self.host and self.username and self.password)

    @classmethod
    def from_env(cls) -> ImapWatcherConfig:
        def read_int(key: str, default: int) -> int:
            try:
                return int(os.getenv(key, str(default)))
            except ValueError:
                return default

        port = read_int("SCHEDULER_IMAP_PORT", 993)
        amount_fallback = os.getenv("SCHEDULER_IMAP_AMOUNT_FALLBACK", "").strip().lower()
        return cls(
            host=os.getenv("SCHEDULER_IMAP_HOST", "").strip(),
            port=port if 1 <= port <= 65535 else 993,
            username=os.getenv("SCHEDULER_IMAP_USER", "").strip(),
            password=os.getenv("SCHEDULER_IMAP_PASSWORD", ""),
            folder=os.getenv("SCHEDULER_IMAP_FOLDER", "").strip() or "INBOX",
            sender_filter=os.getenv("SCHEDULER_IMAP_SENDER_FILTER", "").strip(),
            poll_seconds=max(5, read_int("SCHEDULER_IMAP_POLL_SECONDS", 15)),
            allow_amount_only_fallback=amount_fallback in {"1", "true", "yes", "on"},
        )


def _decode_bytes(content: bytes, charset: str | None) -> str:
    for encoding in (charset, "utf-8", "big5"):
        if encoding:
            try:
                return content.decode(encoding)
            except (LookupError, UnicodeError):
                continue
    return content.decode("utf-8", errors="replace")


def _decode_header(header: str) -> str:
    try:
        chunks = decode_header(header)
    except HeaderParseError:
        return str(header)
    return "".join(
        _decode_bytes(value, charset) if isinstance(value, bytes) else value
        for value, charset in chunks
    )


def _body_parts(message: Message) -> Iterator[Message]:
    if message.get_content_disposition() == "attachment" or message.get_filename():
        return
    if message.get_content_maintype() == "multipart" and message.is_multipart():
        for part in message.get_payload():
            yield from _body_parts(part)
    elif message.get_content_type() in {"text/plain", "text/html"}:
        yield message


def extract_email_text(raw_bytes: bytes) -> tuple[str, str, str]:
    message = BytesParser().parsebytes(raw_bytes)
    plain_parts = []
    html_parts = []
    for part in _body_parts(message):
        content = _decode_bytes(part.get_payload(decode=True) or b"", part.get_content_charset())
        if part.get_content_type() == "text/plain":
            plain_parts.append(content)
        else:
            content = re.sub(r"<(?:script|style)\b[^>]*>.*?</(?:script|style)\s*>", " ", content, flags=re.I | re.S)
            html_parts.append(html.unescape(re.sub(r"<[^>]+>", " ", content)))
    body = "\n".join(plain_parts)
    if not body.strip():
        body = "\n".join(html_parts)
    return _decode_header(message.get("From", "")), _decode_header(message.get("Subject", "")), body


def _ok(response: tuple[str, list]) -> list:
    result, data = response
    if result != "OK":
        raise imaplib.IMAP4.error("IMAP command failed")
    return data


class ImapPaymentWatcher:
    def __init__(self, db: SchedulerDatabase, config: ImapWatcherConfig) -> None:
        self.db = db
        self.config = config
        self._status_lock = Lock()
        self._check_lock = Lock()
        self._stop_event = Event()
        self._thread: Thread | None = None
        self._last_check_at: str | None = None
        self._last_error: str | None = None
        self._matched_count = 0
        self._last_matched_order_id: str | None = None

    def status(self) -> dict:
        with self._status_lock:
            return {
                "enabled": self.config.enabled,
                "running": bool(self._thread and self._thread.is_alive()),
                "host": self.config.host,
                "folder": self.config.folder,
                "sender_filter": self.config.sender_filter,
                "poll_seconds": self.config.poll_seconds,
                "last_check_at": self._last_check_at,
                "last_error": self._last_error,
                "matched_count": self._matched_count,
                "last_matched_order_id": self._last_matched_order_id,
            }

    def check_once(self, force: bool = False) -> dict:
        if not self.config.enabled:
            return {"checked": False, "reason": "IMAP 未設定"}

        # Serialize checks so the background loop and admin requests cannot process the same mail concurrently.
        if not self._check_lock.acquire(blocking=force):
            return {"checked": False, "reason": "IMAP 檢查進行中"}
        try:
            return self._check_mailbox(force)
        finally:
            self._check_lock.release()

    def _check_mailbox(self, force: bool) -> dict:
        config = self.config
        client = None
        matched_count = 0
        last_matched_order_id = None
        last_error = None
        checked_at = datetime.now(timezone.utc).isoformat()
        stage = "查詢未結訂單"
        try:
            if not force:
                if self._stop_event.is_set():
                    return {"checked": False, "reason": "IMAP 已停止"}
                if not (self.db.list_orders(status="PENDING", limit=1) or self.db.list_orders(status="SUBMITTED", limit=1)):
                    return {"checked": False, "skipped_no_open_orders": True}

            stage = "建立 TLS 連線"
            client = imaplib.IMAP4_SSL(config.host, config.port, timeout=15, ssl_context=ssl.create_default_context())
            stage = "登入"
            _ok(client.login(config.username, config.password))
            stage = "開啟郵件資料夾"
            folder = config.folder.replace("\\", "\\\\").replace('"', '\\"')
            _ok(client.select(f'"{folder}"', readonly=False))
            stage = "搜尋未讀郵件"
            search_data = _ok(client.search(None, "UNSEEN"))
            message_ids = (search_data[0] or b"").split() if search_data else []

            sender_filter = config.sender_filter.casefold()
            for message_id in reversed(message_ids[-30:]):
                if not force and self._stop_event.is_set():
                    break
                stage = "讀取郵件"
                parts = _ok(client.fetch(message_id, "(BODY.PEEK[])"))
                if not force and self._stop_event.is_set():
                    break
                raw_email = next((part[1] for part in parts if isinstance(part, tuple)), None)
                if not raw_email:
                    continue
                stage = "解析郵件"
                sender, subject, body = extract_email_text(raw_email)
                if sender_filter and sender_filter not in f"{sender} {subject}".casefold():
                    continue
                amount, memo = parse_payment_notification(f"{subject}\n{body}")
                stage = "核對付款"
                order = self.db.find_matching_open_order(
                    amount, memo, allow_amount_only_fallback=config.allow_amount_only_fallback
                )
                if order is None:
                    continue
                paid = self.db.mark_order_paid(order.order_id, verified_by="EMAIL_IMAP", note=f"Email自動對帳: {subject[:120]}")
                if paid is not None:
                    matched_count += 1
                    last_matched_order_id = paid.order_id
                    stage = "標記郵件為已讀"
                    _ok(client.store(message_id, "+FLAGS", "\\Seen"))
        except Exception:
            # Server and parser errors can contain credentials or original mail content.
            last_error = f"IMAP 檢查失敗（{stage}）"
        finally:
            if client is not None:
                with suppress(imaplib.IMAP4.error, OSError):
                    client.logout()

        with self._status_lock:
            self._last_check_at = checked_at
            self._last_error = last_error
            self._matched_count += matched_count
            if last_matched_order_id is not None:
                self._last_matched_order_id = last_matched_order_id
        return {"checked": last_error is None, "matched_count": matched_count, "error": last_error}

    def _run(self) -> None:
        while not self._stop_event.is_set():
            self.check_once()
            self._stop_event.wait(min(self.config.poll_seconds, TIMEOUT_MAX))

    def start(self) -> None:
        with self._status_lock:
            if not self.config.enabled or (self._thread and self._thread.is_alive()):
                return
            self._stop_event.clear()
            self._thread = Thread(target=self._run, name="imap-payment-watcher", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        with self._status_lock:
            self._stop_event.set()
            thread = self._thread
        if thread is not None and thread is not current_thread():
            thread.join(timeout=16)
