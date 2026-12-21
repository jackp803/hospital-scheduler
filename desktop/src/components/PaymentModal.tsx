import { useEffect, useRef, useState, type FormEvent } from "react";
import { Check, CheckCircle2, Copy, LockKeyholeOpen, QrCode, X } from "lucide-react";
import { api, ApiError } from "../api";
import type { CreateOrderResponse, OrderStatus } from "../types";

interface Props {
  projectId: string;
  onClose: () => void;
  onUnlocked: () => Promise<void>;
}

export function PaymentModal({ projectId, onClose, onUnlocked }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [checkout, setCheckout] = useState<CreateOrderResponse>();
  const [secondary, setSecondary] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [hint, setHint] = useState("");
  const [sending, setSending] = useState(false);
  const [copied, setCopied] = useState("");
  const [copyError, setCopyError] = useState("");
  const [offline, setOffline] = useState(false);
  const [error, setError] = useState("");
  const [paid, setPaid] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [reloadError, setReloadError] = useState(false);
  const order = checkout?.order;
  const open = order?.status === "PENDING" || order?.status === "SUBMITTED";
  const submitted = order?.status === "SUBMITTED";
  const both = Boolean(checkout?.twqr_qr_data_url && checkout.qr_image_data_url);
  const bank = Boolean(checkout?.twqr_qr_data_url && !(both && secondary));
  const qr = bank ? checkout?.twqr_qr_data_url : checkout?.qr_image_data_url;
  const bankLabel = `${checkout?.bank_code === "824" ? "LINE Bank" : checkout?.bank_name} (${checkout?.bank_code}) TWQR 掃碼轉帳`;
  const secondaryLabel = checkout?.secondary_qr_label.trim() || "街口／其他永久碼";
  const account = checkout?.bank_account.replace(/\D/g, "") ?? "";
  // The order URI reflects the actual QR, even if the owner has since changed the settings.
  const includesAmount = new URLSearchParams(checkout?.twqr_uri?.split("?")[1]).has("D1");
  // Avoid repeating the built-in bank instructions on the permanent QR or a manual-amount order.
  const customTitle = checkout?.payment_provider_label !== "LINE Bank (824) TWQR 掃碼轉帳（免申請・0 手續費・永不過期）"
    ? checkout?.payment_provider_label : "";
  const customNote = /^支援台灣各大行動銀行與台灣Pay 掃碼自動帶入帳號與 NT\$\d+，請於備註填入 4 碼編號$/.test(checkout?.payment_account_note ?? "")
    ? "" : checkout?.payment_account_note;

  useEffect(() => {
    const element = dialog.current!;
    element.showModal();
    return () => element.close();
  }, []);

  useEffect(() => {
    let cancelled = false;
    const start = window.setTimeout(async () => {
      try {
        const data = await api.createOrder(projectId);
        if (cancelled) return;
        setCheckout(data);
        setHint(data.order.payer_hint);
        setPaid(data.order.status === "PAID");
      } catch (err) {
        if (cancelled) return;
        // Another tab may have completed payment since this project was opened.
        if (err instanceof ApiError && err.status === 409) {
          const current = await api.getProject(projectId).catch(() => null);
          if (cancelled) return;
          if (current?.is_unlocked) return setPaid(true);
        }
        setError(err instanceof Error ? err.message : "無法載入付款資料");
      }
    }, 0);
    return () => { cancelled = true; window.clearTimeout(start); };
  }, [projectId, attempt]);

  function receive(result: OrderStatus) {
    setOffline(false);
    setCheckout(prev => prev && { ...prev, order: result.order });
    if (result.project_is_unlocked || result.order.status === "PAID") setPaid(true);
  }

  useEffect(() => {
    if (!order || !open || paid || sending) return;
    const id = order.order_id;
    let cancelled = false;
    let checking = false;
    const timer = window.setInterval(async () => {
      if (checking) return;
      checking = true;
      try {
        const result = await api.getOrder(id, projectId);
        if (!cancelled) receive(result);
      } catch {
        if (!cancelled) setOffline(true);
      } finally {
        checking = false;
      }
    }, 3000);
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [projectId, order?.order_id, open, paid, sending]);

  const reload = useRef(onUnlocked);
  reload.current = onUnlocked;
  async function refreshSchedule() {
    setReloadError(false);
    setRefreshing(true);
    try { await reload.current(); }
    catch { setReloadError(true); }
    finally { setRefreshing(false); }
  }
  useEffect(() => { if (paid) void refreshSchedule(); }, [paid]);

  useEffect(() => {
    if (!copied) return;
    const timer = window.setTimeout(() => setCopied(""), 2200);
    return () => window.clearTimeout(timer);
  }, [copied]);

  async function copy(label: string, value: string) {
    setCopied("");
    setCopyError("");
    try {
      await navigator.clipboard.writeText(value);
      setCopied(label);
    } catch {
      setCopyError(`無法使用剪貼簿，請長按或選取「${label}」的數字複製。`);
    }
  }

  function copyButton(label: string, value: string) {
    const done = copied === label;
    return <button type="button" className="btn btn-sm bank-copy" aria-live="polite"
      aria-label={done ? `已複製${label}` : `複製${label}`} onClick={() => copy(label, value)}>
      {done ? <><Check size={14} />已複製</> : <><Copy size={14} />複製</>}
    </button>;
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!order || sending || submitted) return;
    setError("");
    setSending(true);
    try {
      receive(await api.submitOrderProof(order.order_id, projectId, hint.trim()));
    } catch (err) {
      setError(err instanceof Error ? err.message : "送出失敗，請稍後再試。");
    } finally {
      setSending(false);
    }
  }

  function retry() {
    setError("");
    setCheckout(undefined);
    setSecondary(false);
    setCopied("");
    setCopyError("");
    setAttempt(value => value + 1);
  }

  return (
    <dialog ref={dialog} className="modal-box tea-dialog checkout-dialog" aria-labelledby="checkout-title"
      onCancel={onClose} onKeyDown={e => e.stopPropagation()}>
      <header className="tea-header">
        <div>
          <h2 id="checkout-title">{paid ? "已完成解鎖" : "解鎖整月完整排班與 Excel 匯出"}</h2>
          {!paid && <p>免註冊・本站 0 手續費・確認入帳後解鎖</p>}
        </div>
        {order && <strong className="tea-price">NT${order.amount_twd}</strong>}
        <button className="btn btn-ghost tea-close" aria-label="關閉付款視窗" onClick={onClose}><X size={19} /></button>
      </header>
      {paid ? (
        <section className="checkout-result" role="status">
          <CheckCircle2 size={48} strokeWidth={1.6} />
          <h3>付款已確認！已解鎖整月完整班表與 Excel 匯出</h3>
          {reloadError ? <>
            <p>班表載入失敗，請重新載入，無需再次付款。</p>
            <button className="btn btn-ok" onClick={refreshSchedule}>重新載入班表</button>
          </> : <button className="btn btn-ok" disabled={refreshing} onClick={onClose}>
            {refreshing ? "正在載入完整班表…" : "返回排班工作區"}
          </button>}
        </section>
      ) : !checkout || !order ? (
        <div className="tea-empty" role="status">
          {error ? <>{error}<button className="btn" onClick={retry}>重試</button></> : "正在取得專屬轉帳編號…"}
        </div>
      ) : !open ? (
        <div className="tea-empty" role="status">
          <strong>{order.status === "REJECTED" ? "本筆訂單未通過核對" : "本筆訂單已過期"}</strong>
          <span>{order.note || "若已轉帳，請保留交易明細並聯絡管理員，請勿重複付款。"}</span>
          <button className="btn" onClick={retry}>建立新訂單</button>
        </div>
      ) : !qr && !submitted ? (
        <div className="tea-empty" role="status">
          <QrCode size={42} strokeWidth={1.4} /><strong>收款方式準備中，請稍後再試。</strong>
          <span>管理員可至 <a href="/#admin" onClick={onClose}>/#admin</a> 填寫 LINE Bank（824）收款帳號。</span>
        </div>
      ) : <>
        {both && !submitted && <div className="payment-methods" role="group" aria-label="選擇轉帳方式">
          {[bankLabel, secondaryLabel].map((label, index) =>
            <button key={index} type="button" aria-pressed={secondary === (index === 1)}
              onClick={() => { setSecondary(index === 1); setCopied(""); setCopyError(""); }}>
              {label}
            </button>)}
        </div>}
        <div className={submitted ? "checkout-submitted" : "checkout-body"}>
          {!submitted && <section className="checkout-transfer" aria-label="收款碼與轉帳資料">
            <div className="checkout-scan">
              {(customTitle || !both) && <strong>{customTitle || (bank ? bankLabel : secondaryLabel)}</strong>}
              <div className="tea-qr"><img src={qr ?? undefined} alt={bank ? bankLabel : secondaryLabel} /></div>
              {bank && <span className="twqr-badge">永不過期・自動帶入帳號{includesAmount ? `與 NT$${order.amount_twd}` : "，請手填金額"}</span>}
              {customNote && <p>{customNote}</p>}
              <p>請核對收款人與金額，跨行費用依銀行顯示為準。</p>
            </div>
            {bank && <div className="bank-copy-grid" role="group" aria-label="手機手動轉帳快速複製">
              <div><div>銀行代碼<strong>{checkout.bank_code}</strong><span>{checkout.bank_name}</span></div>
                {copyButton("銀行代碼", checkout.bank_code)}</div>
              <div><div>收款帳號<strong>{account.match(/.{1,4}/g)?.join(" ")}</strong></div>
                {copyButton("收款帳號", account)}</div>
              <div><div>轉帳金額<strong>NT${order.amount_twd}</strong></div>
                {copyButton("轉帳金額", String(order.amount_twd))}</div>
            </div>}
          </section>}
          <section className="checkout-details">
            <div className="checkout-project">{order.project_name}</div>
            {submitted ? (
              <div className="banner banner-ok" role="status">
                <strong>已收到轉帳通知，請勿重複付款。</strong>
                <div>4 碼轉帳附言／備註：{order.memo_code}</div>
                {order.payer_hint && <div>核對資訊：{order.payer_hint}</div>}
                <div>確認入帳後會自動解鎖。您也可以稍後用專屬連結回來查看。</div>
              </div>
            ) : <>
              <div className="memo-card">
                <div>4 碼轉帳附言／備註<strong>{order.memo_code}</strong></div>
                {copyButton("4 碼轉帳附言／備註", order.memo_code)}
              </div>
              {copyError && <div className="tea-error" role="alert">{copyError}</div>}
              <ol className="checkout-steps">
                <li>{bank ? "打開支援 TWQR 個人轉帳的行動銀行、LINE Bank 或台灣Pay。" : `打開「${secondaryLabel}」對應的付款 App。`}</li>
                <li>{bank ? "掃碼或複製帳號轉入" : "掃碼轉入"} <b>NT${order.amount_twd}</b>，確認附言已填入 <b>{order.memo_code}</b>。若未帶入，請手動填寫。</li>
                <li>點「我已完成轉帳」，系統每 3 秒自動偵測，確認入帳後解鎖。</li>
              </ol>
              <form onSubmit={submit}>
                <label className="form-field">付款人資訊（選填，方便加速核對）
                  <input value={hint} maxLength={200} placeholder="選填：您的帳號後五碼或轉帳暱稱（加速核對）" onChange={e => setHint(e.target.value)} />
                </label>
                <button className="btn btn-caramel" disabled={sending}>
                  <LockKeyholeOpen size={16} />{sending ? "送出中…" : `我已完成轉帳 NT$${order.amount_twd}`}
                </button>
              </form>
            </>}
            {error && <div className="tea-error" role="alert">{error}</div>}
            <div className="checkout-status" role="status">
              {offline ? "暫時無法連線，每 3 秒自動重試" : "等待入帳確認中… 每 3 秒自動偵測"}
            </div>
          </section>
        </div>
      </>}
    </dialog>
  );
}
