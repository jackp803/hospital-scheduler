import { useEffect, useRef, useState, type FormEvent } from "react";
import { CheckCircle2, KeyRound, LogOut, QrCode, RefreshCw, X } from "lucide-react";
import { adminApi, ApiError } from "../api";
import type { AppConfig, PaymentOrderRecord, PaymentSettings, WebhookTestResult } from "../types";

const sessionKey = "hospital_scheduler_admin_v1";
const exampleNotification = "【LINE Bank】您的主帳戶已收到轉帳 TWD 29，附言：1234";
const statusLabel = { PENDING: "待轉帳", SUBMITTED: "待核對", PAID: "已收款", REJECTED: "已拒絕", EXPIRED: "已過期" };

interface Props {
  onClose: () => void;
  onSettingsSaved: (settings: Omit<AppConfig, "web_mode">) => void;
  onApproved: (projectId: string) => void;
}

function getSession() {
  try { return sessionStorage.getItem(sessionKey) ?? ""; }
  catch { return ""; }
}

export function AdminPanelModal({ onClose, onSettingsSaved, onApproved }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [password, setPassword] = useState(getSession);
  const [secret, setSecret] = useState("");
  const [tab, setTab] = useState<"orders" | "settings">("orders");
  const [pendingOnly, setPendingOnly] = useState(true);
  const [auto, setAuto] = useState(true);
  const [orders, setOrders] = useState<PaymentOrderRecord[]>([]);
  const [settings, setSettings] = useState<PaymentSettings>();
  const [preview, setPreview] = useState("");
  const [previewError, setPreviewError] = useState("");
  const previewBox = useRef<HTMLElement>(null);
  const [raw, setRaw] = useState(exampleNotification);
  const [result, setResult] = useState<WebhookTestResult>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [refresh, setRefresh] = useState(0);
  const client = adminApi(secret);

  function logout() {
    try { sessionStorage.removeItem(sessionKey); } catch { /* Storage disabled. */ }
    setSecret("");
    setPassword("");
    setOrders([]);
    setSettings(undefined);
    setPreview("");
    setPreviewError("");
    setRaw(exampleNotification);
    setResult(undefined);
    setPendingOnly(true);
    setTab("orders");
    setNotice("");
    setError("");
  }

  function failure(err: unknown) {
    if (err instanceof ApiError && [401, 403].includes(err.status)) {
      logout();
      return setError("管理員密碼無效，請重新登入。");
    }
    setError(err instanceof Error ? err.message : "連線失敗，請稍後重試。");
  }

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError("");
    setNotice("");
    try { await action(); }
    catch (err) { failure(err); }
    finally { setBusy(false); }
  }

  function login(event?: FormEvent) {
    event?.preventDefault();
    const value = password.trim();
    if (!value) return;
    void run(async () => {
      const list = await adminApi(value).listOrders("SUBMITTED");
      if (!dialog.current?.open) return;
      try { sessionStorage.setItem(sessionKey, value); } catch { /* Session stays in memory. */ }
      setSecret(value);
      setPassword("");
      setOrders(list);
    });
  }

  useEffect(() => {
    const element = dialog.current!;
    element.showModal();
    const start = window.setTimeout(() => { if (password) login(); }, 0);
    return () => { window.clearTimeout(start); element.close(); };
  }, []);

  useEffect(() => {
    if (!secret || tab !== "orders" || busy) return;
    let cancelled = false;
    let fetching = false;
    async function load() {
      if (fetching) return;
      fetching = true;
      try {
        const list = await adminApi(secret).listOrders(pendingOnly ? "SUBMITTED" : undefined);
        if (!cancelled) { setOrders(list); setError(""); }
      } catch (err) {
        if (!cancelled) failure(err);
      } finally { fetching = false; }
    }
    void load();
    const timer = auto ? window.setInterval(load, 10000) : undefined;
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [secret, tab, busy, pendingOnly, auto, refresh]);

  function showSettings() {
    setNotice("");
    setError("");
    setTab("settings");
    if (!settings) void run(async () => setSettings(await client.getPaymentSettings()));
  }

  function decide(order: PaymentOrderRecord, approve: boolean) {
    void run(async () => {
      const { order: updated } = approve
        ? await client.approveOrder(order.order_id)
        : await client.rejectOrder(order.order_id);
      setOrders(list => list.map(item => item.order_id === updated.order_id ? updated : item)
        .filter(item => !pendingOnly || item.status === "SUBMITTED"));
      if (approve) onApproved(updated.project_id);
      setNotice(`備註 ${updated.memo_code} · ${approve ? "已確認收款並解鎖" : "已拒絕此訂單"}`);
    });
  }

  function change(patch: Partial<PaymentSettings>) {
    setNotice("");
    setError("");
    if ("bank_code" in patch || "bank_account" in patch || "unlock_price_twd" in patch || "include_amount_in_twqr" in patch) {
      setPreview("");
      setPreviewError("");
    }
    setSettings(current => current && { ...current, ...patch });
  }

  function changePrice(price: number) {
    // Keep the engine's default instructions in sync without rewriting custom notes.
    const note = settings?.payment_account_note;
    const standard = /^(請掃描 QR Code 轉帳 NT\$\d+，並在轉帳備註填入 4 碼驗證編號|支援台灣各大行動銀行與台灣Pay 掃碼自動帶入帳號與 NT\$\d+，請於備註填入 4 碼編號)$/;
    change({
      unlock_price_twd: price,
      ...(price && note && standard.test(note) ? { payment_account_note: note.replace(/\d+/, String(price)) } : {}),
    });
  }

  function readImage(file: File) {
    void run(async () => {
      if (!["image/png", "image/jpeg", "image/webp"].includes(file.type)) throw new Error("請選擇 PNG、JPEG 或 WebP 圖片。");
      if (4 * Math.ceil(file.size / 3) + `data:${file.type};base64,`.length > 3_000_000) {
        throw new Error("圖片過大，請壓縮至 2.2 MB 以下。");
      }
      const data = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result));
        reader.onerror = () => reject(new Error("無法讀取圖片，請重新選擇。"));
        reader.readAsDataURL(file);
      });
      const image = new Image();
      image.src = data;
      try { await image.decode(); }
      catch { throw new Error("圖片無法顯示，請選擇有效的收款碼圖片。"); }
      change({ qr_image_data_url: data });
    });
  }

  async function previewTwqr(draft?: PaymentSettings) {
    setPreview("");
    setPreviewError("");
    try {
      // Saved previews use server defaults to keep account numbers out of the URL.
      const data = await client.previewTwqr(draft && {
        bank_code: draft.bank_code, bank_account: draft.bank_account,
        amount_twd: draft.unlock_price_twd, memo_code: "1234", include_amount: draft.include_amount_in_twqr,
      });
      setPreview(data.twqr_qr_data_url);
    } catch (err) {
      if (err instanceof ApiError && [401, 403].includes(err.status)) throw err;
      setPreviewError(err instanceof Error ? err.message : "無法產生預覽，請稍後再試。");
    }
    requestAnimationFrame(() => previewBox.current?.scrollIntoView({ block: "nearest" }));
  }

  function save(event: FormEvent) {
    event.preventDefault();
    if (!settings) return;
    void run(async () => {
      const updated = await client.updatePaymentSettings(settings);
      setSettings(updated);
      const { bank_account, ...publicSettings } = updated;
      const hasBank = Boolean(updated.bank_code && bank_account);
      const hasSecondary = Boolean(updated.qr_image_data_url);
      onSettingsSaved({ ...publicSettings, has_bank_twqr: hasBank, has_secondary_qr: hasSecondary, has_payment_qr: hasBank || hasSecondary });
      setNotice("已儲存收款設定");
      if (bank_account && updated.bank_code) await previewTwqr();
    });
  }

  return (
    <dialog className={`modal-box tea-dialog admin-dialog${secret ? "" : " admin-login"}`} onKeyDown={e => e.stopPropagation()}
      ref={dialog} aria-labelledby="admin-title" onCancel={onClose}>
      <header className="tea-header">
        <h2 id="admin-title"><KeyRound size={19} /> 收款管理後台</h2>
        {secret && <button className="btn btn-ghost btn-sm" disabled={busy} onClick={logout}><LogOut size={14} /> 登出</button>}
        <button className="btn btn-ghost tea-close" aria-label="關閉管理後台" onClick={onClose}><X size={19} /></button>
      </header>
      {secret && <nav className="admin-tabs" aria-label="後台功能">
        <button aria-pressed={tab === "orders"} disabled={busy} onClick={() => { setTab("orders"); setNotice(""); setError(""); }}>待確認收款訂單</button>
        <button aria-pressed={tab === "settings"} disabled={busy} onClick={showSettings}>收款設定</button>
      </nav>}
      <div className="admin-body">
        {error && <div className="banner banner-err" role="alert">{error}</div>}
        {notice && <div className="banner banner-ok" role="status">{notice}</div>}
        {!secret ? (
          <form onSubmit={login}>
            <label className="form-field">管理員密碼
              <input type="password" autoComplete="current-password" required value={password}
                placeholder="請輸入管理員密碼" onChange={e => setPassword(e.target.value)} />
            </label>
            <button className="btn btn-primary" disabled={busy || !password.trim()}>{busy ? "驗證中…" : "登入管理後台"}</button>
          </form>
        ) : tab === "orders" ? <>
          <div className="order-controls">
            <button className="badge" disabled={busy} aria-pressed={pendingOnly} onClick={() => setPendingOnly(true)}>待核對</button>
            <button className="badge" disabled={busy} aria-pressed={!pendingOnly} onClick={() => setPendingOnly(false)}>全部</button>
            <label><input type="checkbox" checked={auto} onChange={e => setAuto(e.target.checked)} /> 每 10 秒自動更新</label>
            <button className="btn btn-sm" disabled={busy} onClick={() => setRefresh(value => value + 1)}><RefreshCw size={13} /> 更新</button>
          </div>
          {!orders.length && !error && <div className="tea-empty"><CheckCircle2 size={30} />{pendingOnly ? "目前沒有待核對的訂單" : "目前尚無訂單"}</div>}
          {orders.filter(order => !pendingOnly || order.status === "SUBMITTED").map(order => {
            const active = order.status === "SUBMITTED" || order.status === "PENDING";
            const time = order.paid_at || order.submitted_at || order.created_at;
            return <article className="order-card" key={order.order_id}>
              <div className="order-heading">
                <strong>{order.project_name}</strong>
                <span className={`badge ${order.status === "PAID" ? "badge-ok" : active ? "badge-warn" : ""}`}>{statusLabel[order.status]}</span>
                <b>NT${order.amount_twd}</b>
              </div>
              <div className="order-meta">{order.order_id} · <time dateTime={time}>{new Date(time).toLocaleString("zh-TW")}</time></div>
              <div className="order-details">
                <span>備註 <b>{order.memo_code}</b></span>
                <span>付款人　{order.payer_hint || "未填寫"}</span>
                {active && <div className="order-actions">
                  <button className="btn btn-sm btn-ghost remove-item" disabled={busy} onClick={() => decide(order, false)}>拒絕</button>
                  <button className="btn btn-sm btn-ok" disabled={busy} onClick={() => decide(order, true)}>
                    <CheckCircle2 size={15} /> 確認收款並解鎖
                  </button>
                </div>}
              </div>
            </article>;
          })}
        </> : !settings ? <div className="tea-empty">
          {busy ? "正在讀取設定…" : <button className="btn" onClick={showSettings}>重新讀取設定</button>}
        </div> : <>
          <form onSubmit={save}>
            <fieldset className="settings-fields" disabled={busy}>
              <section className="twqr-settings">
                <h3><QrCode size={19} /> LINE Bank (824) TWQR 自動產碼</h3>
                <p>主力・免申請・0 手續費・永不過期</p>
                <div className="bank-fields">
                  <label className="form-field">銀行代碼
                    <input inputMode="numeric" pattern="[0-9]{3}" required={!!settings.bank_account}
                      title="請輸入 3 碼銀行代碼" placeholder="824" value={settings.bank_code}
                      onChange={e => change({ bank_code: e.target.value.trim() })} />
                  </label>
                  <label className="form-field">銀行名稱
                    <input placeholder="LINE Bank（連線銀行）" value={settings.bank_name}
                      onChange={e => change({ bank_name: e.target.value })} />
                  </label>
                </div>
                <label className="form-field">收款銀行帳號（8–16 碼，留空停用 TWQR）
                  <input inputMode="numeric" autoComplete="off" pattern="[0-9]{8,16}" title="請輸入 8 至 16 碼銀行帳號"
                    placeholder="例：111000123456" value={settings.bank_account}
                    onChange={e => change({ bank_account: e.target.value.replace(/[\s-]/g, "") })} />
                </label>
                <label className="twqr-check">
                  <input type="checkbox" checked={settings.include_amount_in_twqr}
                    onChange={e => change({ include_amount_in_twqr: e.target.checked })} />
                  QR 自動帶入金額（D1={settings.unlock_price_twd * 100}，NT${settings.unlock_price_twd}）
                </label>
                <button type="button" className="btn btn-ok" disabled={!/^[0-9]{3}$/.test(settings.bank_code)
                  || !/^[0-9]{8,16}$/.test(settings.bank_account) || !Number.isInteger(settings.unlock_price_twd)
                  || settings.unlock_price_twd < 1 || settings.unlock_price_twd > 2147483647}
                  onClick={() => run(() => previewTwqr(settings))}><QrCode size={16} />產生測試 TWQR 預覽</button>
                {(preview || previewError) && <figure className="twqr-preview" ref={previewBox} aria-live="polite">
                  {previewError ? <div role="alert" className="tea-error">{previewError}</div> : <>
                    <div className="tea-qr"><img src={preview} alt="測試 TWQR，附言 1234" /></div>
                    <figcaption>
                      <strong>測試附言 1234 · {settings.include_amount_in_twqr ? `NT$${settings.unlock_price_twd}` : "手填金額"}</strong>
                      可用自己的 LINE Bank／網銀 App 立即掃碼測試帶入帳號{settings.include_amount_in_twqr && "與金額"}，核對後請取消交易。
                    </figcaption>
                  </>}
                </figure>}
              </section>
              <div className="grid-2">
                <label className="form-field">解鎖金額 (NT$)
                  <input type="number" required min={1} max={2147483647} value={settings.unlock_price_twd || ""}
                    onChange={e => changePrice(Number(e.target.value))} />
                </label>
                <label className="form-field">免費預覽天數 (天)
                  <input type="number" required min={1} max={31} value={settings.preview_days || ""}
                    onChange={e => change({ preview_days: Number(e.target.value) })} />
                </label>
              </div>
              <details className="secondary-qr">
                <summary>第二收款碼（選填：如街口永久個人收款碼）{settings.qr_image_data_url && <span className="badge badge-ok">已上傳</span>}</summary>
                <label className="form-field">第二收款碼名稱
                  <input placeholder="街口／其他永久碼" value={settings.secondary_qr_label}
                    onChange={e => change({ secondary_qr_label: e.target.value })} />
                </label>
                <div className="admin-qr">
                  <div className="tea-qr">{settings.qr_image_data_url ?
                    <img src={settings.qr_image_data_url} alt="第二收款碼預覽" /> : <QrCode size={36} />}</div>
                  <div>
                    <label className="form-field">上傳永久收款碼（PNG、JPEG 或 WebP）
                      <input type="file" accept="image/png,image/jpeg,image/webp" onChange={e => {
                        const file = e.target.files?.[0];
                        e.target.value = "";
                        if (file) readImage(file);
                      }} />
                    </label>
                    {settings.qr_image_data_url && <button type="button" className="btn btn-sm remove-item"
                      onClick={() => change({ qr_image_data_url: null })}>移除收款碼</button>}
                  </div>
                </div>
              </details>
              <label className="form-field">收款方式標題
                <input required value={settings.payment_provider_label} onChange={e => change({ payment_provider_label: e.target.value })} />
              </label>
              <label className="form-field">付款說明文字
                <textarea rows={2} value={settings.payment_account_note} onChange={e => change({ payment_account_note: e.target.value })} />
              </label>
              <button className="btn btn-primary">儲存收款設定</button>
            </fieldset>
          </form>
          <section className="webhook-test">
            <h3>自動對帳解析測試器</h3>
            <label className="form-field">貼上 LINE Bank 入帳通知，測試不會更動訂單或解鎖班表。
              <textarea value={raw} rows={2} maxLength={10000} onChange={e => { setRaw(e.target.value); setResult(undefined); }}
                disabled={busy} placeholder={exampleNotification} />
            </label>
            <button className="btn" disabled={busy || !raw.trim()} onClick={() => run(async () => {
              setResult(undefined);
              setResult(await client.testWebhook(raw.trim()));
            })}>測試解析</button>
            {result && <div role="status" className={`banner ${result.matched ? "banner-ok" : "banner-warn"}`}>
              金額 {result.parsed_amount == null ? "未辨識" : `NT$${result.parsed_amount}`} · 備註 {result.parsed_memo ?? "未辨識"} ·
              {result.matched ? ` 已符合訂單 ${result.order_id}` : " 未符合待收款訂單"}。{result.message}
            </div>}
          </section>
        </>}
      </div>
    </dialog>
  );
}
