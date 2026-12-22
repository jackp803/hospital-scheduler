import base64
import imaplib
import io
import json
import sqlite3
from email.header import Header
from email.message import EmailMessage
from threading import Event
from unittest.mock import Mock, call
from xml.etree import ElementTree

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from scheduler_engine.api import create_app
from scheduler_engine.db import SchedulerDatabase
from scheduler_engine.email_watcher import ImapPaymentWatcher, ImapWatcherConfig, extract_email_text
from scheduler_engine.paywall import build_twqr_uri, parse_payment_notification


ADMIN = {"X-Admin-Secret": "owner-secret"}
WEBHOOK = {"X-Webhook-Secret": "notification-secret"}
TWQR_PREFIX = "TWQRP://%E5%80%8B%E4%BA%BA%E8%BD%89%E5%B8%B3/158/02/V1?"


@pytest.fixture
def web(tmp_path):
    return TestClient(create_app(
        str(tmp_path / "web.db"), web_mode=True, admin_secret=ADMIN["X-Admin-Secret"],
        webhook_secret=WEBHOOK["X-Webhook-Secret"],
    ))


def create_month(client):
    response = client.post("/api/projects/create-monthly", json={
        "year_month": "2026-06", "staff_names": ["Alex", "Bea", "Chris", "Dana"],
        "min_staff": 1, "max_staff": 2, "ideal_staff": 2,
    })
    assert response.status_code == 200, response.text
    project = response.json()
    return project, f"/api/projects/{project['project_id']}", {"X-Access-Token": project["access_token"]}


@pytest.fixture
def solved(web):
    project, path, headers = create_month(web)
    request = project["request"]
    for member in request["staff"]:
        member["formal_leader_shifts"] = ["EVENING"]
    request.update(max_solutions=1, time_limit_seconds=2)
    assert web.put(path, headers=headers, json={"request": request}).status_code == 200
    response = web.post(f"{path}/solve", headers=headers)
    assert response.status_code == 200, response.text
    return project, path, headers, response.json()


def test_desktop_is_unrestricted(tmp_path, monkeypatch):
    monkeypatch.setenv("SCHEDULER_WEB_MODE", "0")
    client = TestClient(create_app(str(tmp_path / "desktop.db")))
    project, path, _ = create_month(client)
    assert client.get("/api/config").json()["web_mode"] is False
    assert project["is_unlocked"] is True
    assert client.get(path).json()["is_unlocked"] is True
    assert client.get("/api/projects").json()[0]["is_unlocked"] is True
    assert client.delete(path).status_code == 200


def test_tenant_isolation(web):
    first, path, headers = create_month(web)
    _, other_path, other_headers = create_month(web)
    assert web.get("/api/projects").json() == []
    listed = web.get("/api/projects", headers={"X-Project-Tokens": first["access_token"]}).json()
    assert [item["project_id"] for item in listed] == [first["project_id"]]
    assert web.get(f"/api/projects/by-token/{first['access_token']}").json() == first
    assert web.get(path, params={"token": first["access_token"]}).json() == first
    for endpoint in (other_path, f"{other_path}/audit-logs"):
        assert web.get(endpoint, headers=headers).status_code == 403
    assert web.delete(other_path, headers=headers).status_code == 403
    assert web.post(f"{other_path}/solve", headers=headers).status_code == 403
    assert web.post(f"{other_path}/import/commit", headers=headers, json={}).status_code == 403
    order = web.post(f"{other_path}/orders", headers=other_headers).json()["order"]
    assert web.get(f"/api/orders/{order['order_id']}", headers=headers).status_code == 403


def assert_masked(response):
    assert response["is_unlocked"] is False
    assert response["preview_cutoff_date"] == "2026-06-07"
    assert response["masked_days_count"] == 23
    solution = response["solutions"][0]
    assert all(not s["validation"]["staff_summaries"] for s in response["solutions"])
    assert len({cell["date"] for cell in solution["assignments"]}) == 30
    for cell in solution["assignments"]:
        if cell["date"] <= "2026-06-07":
            assert cell["state"] in {"WORK", "OFF"}
        else:
            assert cell == {
                "staff_id": cell["staff_id"], "date": cell["date"], "state": "UNKNOWN", "shift": None,
                "is_leader": False, "is_backup_leader": False, "leave_lock_level": None,
                "leave_category": None, "is_pending_coordination": False, "coordination_id": None,
                "locked": False,
            }
    assert solution["metrics"]["work_days_max"] > 7


def test_server_masks_all_project_responses(web, solved):
    project, path, headers, response = solved
    assert_masked(response)
    loaded = web.get(path, headers=headers).json()
    assert loaded["latest_solve"] == response
    assert web.get(f"/api/projects/by-token/{project['access_token']}").json() == loaded
    assert web.put(path, headers=headers, json={"request": loaded["request"]}).json()["latest_solve"] == response
    assert web.post(f"{path}/import/commit", headers=headers, json={}).json()["latest_solve"] == response
    feedback = web.post(f"{path}/coordination/feedback", headers=headers, json={
        "auto_re_solve": False,
        "feedback": {
            "coordination_id": "test", "type": "LEAVE_ADJUSTMENT", "staff_id": "E01",
            "date": "2026-06-03", "decision": "REJECTED",
        },
    }).json()
    assert feedback["project"]["latest_solve"] == response
    for endpoint in ("confirm", "export/excel"):
        assert web.post(
            f"{path}/{endpoint}", headers=headers, json={"solution": response["solutions"][0]},
        ).status_code == 402
        assert web.post(f"{path}/{endpoint}", headers=headers, json={}).status_code == 402
    feedback_response = web.post(f"{path}/coordination/feedback", headers=headers, json={
        "feedback": feedback["project"]["request"]["coordination_feedbacks"][0],
    }).json()
    assert_masked(feedback_response["solve"])
    assert feedback_response["project"]["latest_solve"] == feedback_response["solve"]
    request = loaded["request"]
    request["period_start"] = "2026-06-20"
    moved = web.put(path, headers=headers, json={"request": request}).json()
    assert_masked(moved["latest_solve"])


def test_webhook_unlock_and_export(web, solved):
    _, path, headers, response = solved
    order = web.post(f"{path}/orders", headers=headers).json()["order"]
    assert order["amount_twd"] == 29 and 1000 <= int(order["memo_code"]) <= 9999
    assert web.post(f"{path}/orders", headers=headers).json()["order"] == order
    order_path = f"/api/orders/{order['order_id']}"
    assert web.post(f"{order_path}/submit-proof", headers=headers, json={
        "payer_hint": "Wang",
    }).json()["order"]["status"] == "SUBMITTED"
    hook = "/api/payments/webhook/auto-match"
    payload = {"raw_text": f"您已收到 王小明 透過 LINE Pay 轉帳 NT$29，備註：{order['memo_code']}"}
    assert web.post(hook, json=payload).status_code == 401
    assert not web.post(hook, headers=WEBHOOK, json={**payload, "amount_twd": 30}).json()["matched"]
    assert web.post(hook, headers=WEBHOOK, json=payload).json()["unlocked"] is True
    assert not web.post(hook, headers=WEBHOOK, json=payload).json()["matched"]
    paid = web.get(order_path, headers=headers).json()
    assert paid["order"]["status"] == "PAID" and paid["project_is_unlocked"]
    project = web.get(path, headers=headers).json()
    assert project["is_unlocked"] and project["masked_days_count"] == 0
    solution = project["latest_solve"]["solutions"][0]
    assert solution["metrics"] == response["solutions"][0]["metrics"]
    assert len({cell["date"] for cell in solution["assignments"]}) == 30
    assert all(cell["state"] in {"WORK", "OFF"} for cell in solution["assignments"])
    exported = web.post(f"{path}/export/excel", headers=headers, json={"solution": solution})
    assert exported.status_code == 200
    assert len(load_workbook(io.BytesIO(exported.content)).sheetnames) == 4


def test_admin_payment_settings_and_approval(web):
    settings_path = "/api/admin/payment-settings"
    assert web.get(settings_path).status_code == 401
    assert web.get("/api/admin/orders").status_code == 401
    settings = web.get(settings_path, headers=ADMIN).json()
    settings.update(unlock_price_twd=35, preview_days=5, qr_image_data_url="data:image/png;base64,YWJj")
    assert web.put(settings_path, headers=ADMIN, json=settings).json() == settings
    config = web.get("/api/config").json()
    assert config["has_payment_qr"] and config["preview_days"] == 5
    assert config["has_secondary_qr"] and not config["has_bank_twqr"]
    _, path, headers = create_month(web)
    assert web.get(path, headers=headers).json()["preview_cutoff_date"] == "2026-06-05"
    checkout = web.post(f"{path}/orders", headers=headers).json()
    assert checkout["qr_image_data_url"] == settings["qr_image_data_url"]
    assert checkout["twqr_uri"] is None and checkout["twqr_qr_data_url"] is None
    order = checkout["order"]
    assert order["amount_twd"] == 35
    order_path = f"/api/orders/{order['order_id']}"
    assert web.post(f"{order_path}/submit-proof", headers=headers, json={}).status_code == 200
    assert web.get("/api/admin/orders?status=SUBMITTED", headers=ADMIN).json()[0]["order_id"] == order["order_id"]
    endpoint = f"/api/admin/orders/{order['order_id']}/approve"
    assert web.post(endpoint).status_code == 401
    assert web.post(endpoint, headers=ADMIN).status_code == 200
    assert web.get(path, headers=headers).json()["is_unlocked"]
    reject = f"/api/admin/orders/{order['order_id']}/reject"
    assert web.post(reject, headers=ADMIN).status_code == 409


def test_build_twqr_uri():
    assert build_twqr_uri("824", "1110-0012-3456", 29, "7392") == (
        TWQR_PREFIX + "D1=2900&D5=824&D6=0000111000123456&D9=7392&D10=901"
    )
    assert build_twqr_uri(" 824 ", "1110 -0012-3456", 29, " a&b ", include_amount=False) == (
        TWQR_PREFIX + "D5=824&D6=0000111000123456&D9=a%26b&D10=901"
    )
    assert build_twqr_uri("824", "111000123456", 0) == (
        TWQR_PREFIX + "D5=824&D6=0000111000123456&D10=901"
    )


def assert_svg_data_url(data_url):
    prefix, encoded = data_url.split(",", 1)
    assert prefix == "data:image/svg+xml;base64"
    svg = ElementTree.fromstring(base64.b64decode(encoded, validate=True))
    assert svg.tag == "{http://www.w3.org/2000/svg}svg"
    assert svg.get("width") == svg.get("height")
    paths = svg.findall(".//{http://www.w3.org/2000/svg}path")
    assert any(path.get("stroke") == "#3a2f28" and path.get("d") for path in paths)
    assert any(path.get("fill") == "#fffdf9" for path in paths)


def test_order_twqr_and_line_bank_notification(web):
    settings_path = "/api/admin/payment-settings"
    settings = web.put(settings_path, headers=ADMIN, json={"bank_account": "1110-0012 3456"})
    assert settings.status_code == 200, settings.text
    assert settings.json()["bank_account"] == "111000123456"
    assert web.get(settings_path, headers=ADMIN).json()["bank_account"] == "111000123456"

    config = web.get("/api/config").json()
    assert config["bank_code"] == "824" and config["bank_name"] == "LINE Bank（連線銀行）"
    assert config["has_bank_twqr"] and config["has_payment_qr"] and not config["has_secondary_qr"]
    assert "bank_account" not in config

    _, path, headers = create_month(web)
    assert web.post(f"{path}/orders").status_code == 403
    response = web.post(f"{path}/orders", headers=headers)
    assert response.status_code == 200, response.text
    checkout = response.json()
    order = checkout["order"]
    memo = order["memo_code"]
    assert checkout["bank_code"] == "824" and checkout["bank_account"] == "111000123456"
    assert checkout["twqr_uri"] == TWQR_PREFIX + f"D1=2900&D5=824&D6=0000111000123456&D9={memo}&D10=901"
    assert_svg_data_url(checkout["twqr_qr_data_url"])
    assert web.post(f"{path}/orders", headers=headers).json() == checkout

    assert web.put(settings_path, headers=ADMIN, json={
        **settings.json(), "unlock_price_twd": 35,
    }).status_code == 200
    new_checkout = web.post(f"{path}/orders", headers=headers).json()
    assert new_checkout["order"]["order_id"] != order["order_id"]
    assert new_checkout["twqr_uri"].startswith(TWQR_PREFIX + "D1=3500&")
    result = web.post("/api/payments/webhook/auto-match", headers=WEBHOOK, json={
        "raw_text": f"【LINE Bank】您的主帳戶已收到轉帳 TWD 29，附言：{memo}",
    }).json()
    assert result["matched"] and result["unlocked"] and result["order_id"] == order["order_id"]
    assert web.get(path, headers=headers).json()["is_unlocked"]


@pytest.mark.parametrize("settings", [
    {"bank_code": "82"}, {"bank_code": "82a"}, {"bank_code": "８２４"},
    {"bank_account": "123-4567"}, {"bank_account": "12345678901234567"},
    {"bank_account": "1110X00123456"}, {"bank_account": "１１１０００１２３４５６"},
])
def test_invalid_twqr_settings(web, settings):
    assert web.put("/api/admin/payment-settings", headers=ADMIN, json=settings).status_code == 422


def test_admin_twqr_preview(web):
    endpoint = "/api/admin/twqr-preview"
    assert web.get(endpoint).status_code == 401
    assert web.get(endpoint, headers=ADMIN).status_code == 422
    response = web.get(endpoint, headers=ADMIN, params={
        "bank_code": " 824 ", "bank_account": "1110-0012-3456",
        "amount_twd": 31, "memo_code": "4821",
    })
    assert response.status_code == 200, response.text
    assert response.json()["twqr_uri"] == TWQR_PREFIX + "D1=3100&D5=824&D6=0000111000123456&D9=4821&D10=901"
    assert_svg_data_url(response.json()["twqr_qr_data_url"])
    assert web.put("/api/admin/payment-settings", headers=ADMIN, json={
        "bank_account": "1110-0012-3456", "include_amount_in_twqr": False,
    }).status_code == 200
    saved = web.get(endpoint, headers=ADMIN).json()
    assert saved["twqr_uri"] == TWQR_PREFIX + "D5=824&D6=0000111000123456&D9=1234&D10=901"
    assert_svg_data_url(saved["twqr_qr_data_url"])
    override = web.get(endpoint, headers=ADMIN, params={"include_amount": True}).json()
    assert override["twqr_uri"] == TWQR_PREFIX + "D1=2900&D5=824&D6=0000111000123456&D9=1234&D10=901"


def test_legacy_payment_settings_json(tmp_path):
    path = tmp_path / "legacy.db"
    db = SchedulerDatabase(path)
    legacy = {
        "unlock_price_twd": 35, "preview_days": 5, "payment_provider_label": "Legacy QR",
        "payment_account_note": "Legacy note", "qr_image_data_url": "data:image/png;base64,YWJj",
    }
    with sqlite3.connect(path) as conn:
        conn.execute(
            "INSERT INTO app_settings (key, value, updated_at) VALUES ('payment_settings', ?, '')",
            (json.dumps(legacy),),
        )
    settings = db.get_payment_settings()
    assert settings.model_dump(include=set(legacy)) == legacy
    assert settings.bank_code == "824" and settings.bank_account == ""
    assert db.get_payment_settings() == db.save_payment_settings(settings)


@pytest.mark.parametrize(("text", "expected"), [
    ("【LINE Bank】您的主帳戶已收到轉帳 TWD 29，附言：7392", (29, "7392")),
    ("LINE Bank 入帳通知：轉入金額 NT$29，備註 7392", (29, "7392")),
    ("收到跨行轉入新台幣29元，附言：4821", (29, "4821")),
    ("收到29元 備註7392", (29, "7392")),
    ("轉入金額 29 元 帳號後五碼 12345 備註: 4821", (29, "4821")),
    ("入帳金額：ＮＴ＄１，２９０．００，備註：７３９２", (1290, "7392")),
    ("收到29元 備註：7392謝謝", (29, "7392")),
    ("收到 NT$29，帳號後四碼 1234", (29, None)),
    ("收到 NT$29.50，備註7392", (None, "7392")),
    ("收到 NT$29，7392", (29, "7392")),
    ("餘額 NT$1,000，本次轉帳 NT$29，備註7392", (29, "7392")),
])
def test_parse_payment_notification(text, expected):
    assert parse_payment_notification(text) == expected


def test_static_spa(tmp_path):
    static = tmp_path / "dist"
    assets = static / "assets"
    assets.mkdir(parents=True)
    (static / "index.html").write_text("<title>Scheduler</title>", encoding="utf-8")
    (assets / "main.js").write_text("const ready = true", encoding="utf-8")
    (tmp_path / "outside.txt").write_text("private", encoding="utf-8")
    client = TestClient(create_app(str(tmp_path / "static.db"), static_dir=str(static), web_mode=False))
    assert client.get("/").text == client.get("/projects/shared").text == "<title>Scheduler</title>"
    assert client.get("/assets/main.js").text == "const ready = true"
    assert client.get("/api/does-not-exist").status_code == 404
    assert client.get("/%2e%2e/outside.txt").status_code == 404


def test_backfill_tokens_for_existing_database(tmp_path):
    path = tmp_path / "legacy.db"
    client = TestClient(create_app(str(path), web_mode=False))
    original, route, _ = create_month(client)
    with sqlite3.connect(path) as conn:
        conn.execute("DROP INDEX projects_by_token")
        for column in ("access_token", "is_unlocked", "unlocked_at"):
            conn.execute(f"ALTER TABLE projects DROP COLUMN {column}")
    db = SchedulerDatabase(path)
    project = db.get_project(original["project_id"])
    assert project is not None and project.access_token and not project.is_unlocked
    reopened = TestClient(create_app(str(path), web_mode=True, admin_secret="secret"))
    assert reopened.get(route).status_code == 403
    assert reopened.get(f"/api/projects/by-token/{project.access_token}").status_code == 200


def test_auto_match_refuses_ambiguous_amount_and_dry_run_never_unlocks(web):
    _, first, headers = create_month(web)
    _, second, second_headers = create_month(web)
    first_order = web.post(f"{first}/orders", headers=headers).json()["order"]
    second_order = web.post(f"{second}/orders", headers=second_headers).json()["order"]
    assert first_order["memo_code"] != second_order["memo_code"]
    hook = "/api/payments/webhook/auto-match"
    fallback = {"amount_twd": 29, "allow_amount_only_fallback": True}
    assert not web.post(hook, headers=WEBHOOK, json=fallback).json()["matched"]
    explicit = {**fallback, "memo_code": first_order["memo_code"]}
    dry_run = web.post("/api/admin/test-webhook", headers=ADMIN, json=explicit).json()
    assert dry_run["matched"] and not dry_run["unlocked"]
    reject = f"/api/admin/orders/{first_order['order_id']}/reject"
    assert web.post(reject, headers=ADMIN, json={"note": "Wrong amount"}).json()["order"]["status"] == "REJECTED"
    assert not web.post(hook, headers=WEBHOOK, json=explicit).json()["matched"]
    assert web.post(hook, headers=WEBHOOK, json=fallback).json()["order_id"] == second_order["order_id"]
    assert not web.get(first, headers=headers).json()["is_unlocked"]
    assert web.get(second, headers=second_headers).json()["is_unlocked"]


def test_extract_email_text_decodes_big5_headers_and_prefers_plain_text():
    message = EmailMessage()
    message["From"] = Header("連線銀行", "big5").encode() + " <bank@example.com>"
    message["Subject"] = Header("入帳通知", "big5").encode()
    message.set_content("轉入金額 TWD 29，附言：1234", charset="big5")
    message.add_alternative("<p>另一個版本</p>", subtype="html")
    message.add_attachment("不應讀取的附件", filename="attachment.txt")
    sender, subject, body = extract_email_text(message.as_bytes())
    assert (sender, subject) == ("連線銀行 <bank@example.com>", "入帳通知")
    assert body.strip() == "轉入金額 TWD 29，附言：1234"


@pytest.fixture
def imap_config(monkeypatch):
    for name, value in {
        "HOST": "imap.gmail.com", "PORT": "993", "USER": "reconcile@example.com",
        "PASSWORD": "test-app-password", "FOLDER": "Bank Alerts", "SENDER_FILTER": "LiNe BaNk",
        "POLL_SECONDS": "1", "AMOUNT_FALLBACK": "false",
    }.items():
        monkeypatch.setenv(f"SCHEDULER_IMAP_{name}", value)
    return ImapWatcherConfig.from_env()


def test_imap_skips_no_open_orders_and_sanitizes_errors(tmp_path, imap_config, monkeypatch):
    connection = Mock()
    connection.login.side_effect = imaplib.IMAP4.error(imap_config.password)
    connect = Mock(return_value=connection)
    monkeypatch.setattr(imaplib, "IMAP4_SSL", connect)
    watcher = ImapPaymentWatcher(SchedulerDatabase(tmp_path / "imap.db"), imap_config)
    assert watcher.status()["poll_seconds"] == 5
    assert watcher.check_once() == {"checked": False, "skipped_no_open_orders": True}
    connect.assert_not_called()
    result = watcher.check_once(force=True)
    assert result["checked"] is False
    status = watcher.status()
    assert "登入" in status["last_error"]
    assert status["last_check_at"]
    assert imap_config.password not in str((result, status))
    connection.logout.assert_called_once()


def test_imap_admin_check_unlocks_only_the_matching_email(tmp_path, imap_config, monkeypatch):
    initial_poll = Event()
    check_once = ImapPaymentWatcher.check_once

    def observe_check(watcher, force=False):
        result = check_once(watcher, force=force)
        if not force:
            initial_poll.set()
        return result

    monkeypatch.setattr(ImapPaymentWatcher, "check_once", observe_check)
    imap = Mock()
    imap.login.return_value = imap.select.return_value = imap.store.return_value = ("OK", [b""])
    imap.search.return_value = ("OK", [b"1 2 3"])
    connect = Mock(return_value=imap)
    monkeypatch.setattr(imaplib, "IMAP4_SSL", connect)
    app = create_app(str(tmp_path / "imap.db"), web_mode=True, admin_secret=ADMIN["X-Admin-Secret"])
    status_path = "/api/admin/imap-status"
    check_path = "/api/admin/imap-check-now"

    with TestClient(app) as client:
        assert initial_poll.wait(timeout=2)
        initial = client.get(status_path, headers=ADMIN)
        assert initial.status_code == 200
        assert initial.json()["enabled"] and initial.json()["running"]
        assert initial.json()["matched_count"] == 0
        assert "password" not in initial.json() and imap_config.password not in initial.text
        assert client.get(status_path).status_code == 401
        assert client.post(check_path, headers=WEBHOOK).status_code == 401
        connect.assert_not_called()

        _, project_path, headers = create_month(client)
        order = client.post(f"{project_path}/orders", headers=headers).json()["order"]
        messages = {}
        for number, subject, memo in (
            (b"1", "其他通知", order["memo_code"]),
            (b"2", "【LINE Bank】入帳通知", order["memo_code"]),
            (b"3", "【LINE Bank】入帳通知", "1111" if order["memo_code"] != "1111" else "2222"),
        ):
            message = EmailMessage()
            message["From"] = "alerts@example.com"
            message["Subject"] = subject
            message.set_content(f"<p>轉入金額&nbsp;TWD 29，<b>附言：{memo}</b></p>", subtype="html")
            messages[number] = message.as_bytes()
        imap.fetch.side_effect = lambda number, _: ("OK", [(b"BODY[]", messages[number]), b")"])

        response = client.post(check_path, headers=ADMIN)
        assert response.status_code == 200
        result = response.json()
        assert result["checked"] and result["matched_count"] == 1
        status = result["status"]
        assert status == client.get(status_path, headers=ADMIN).json()
        assert status["last_matched_order_id"] == order["order_id"]
        assert status["matched_count"] == 1 and status["last_error"] is None
        assert "password" not in status and imap_config.password not in response.text
        assert client.get(project_path, headers=headers).json()["is_unlocked"]
        paid = client.get(f"/api/orders/{order['order_id']}", headers=headers).json()["order"]
        assert paid["verified_by"] == "EMAIL_IMAP"
        assert paid["note"] == "Email自動對帳: 【LINE Bank】入帳通知"
        imap.select.assert_called_once_with('"Bank Alerts"', readonly=False)
        imap.search.assert_called_once_with(None, "UNSEEN")
        imap.fetch.assert_has_calls([call(number, "(BODY.PEEK[])") for number in (b"3", b"2", b"1")])
        imap.store.assert_called_once_with(b"2", "+FLAGS", "\\Seen")

    assert not TestClient(app).get(status_path, headers=ADMIN).json()["running"]
