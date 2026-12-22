import { useEffect, useRef } from "react";
import { BookOpen, X } from "lucide-react";

interface Props {
  webMode: boolean;
  previewDays: number;
  price: number;
  bankName?: string;
  onClose: () => void;
}

const shortcuts = [
  ["1", "正式 Leader", "必休"],
  ["2", "候補 Leader", "畫假"],
  ["3", "帶教", "固定上班"],
  ["4", "新人", "固定 Leader"],
  ["0", "清除角色", "清除設定"],
];

export function UserGuideModal({ webMode, previewDays, price, bankName, onClose }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const element = dialog.current!;
    element.showModal();
    return () => element.close();
  }, []);

  return (
    <dialog ref={dialog} className="modal-box tea-dialog user-guide" aria-labelledby="guide-title"
      onCancel={event => { event.preventDefault(); onClose(); }}>
      <header className="tea-header">
        <h2 id="guide-title"><BookOpen size={20} /> 排班軟體使用說明</h2>
        <button className="btn btn-ghost tea-close" aria-label="關閉使用說明" onClick={onClose}><X size={19} /></button>
      </header>
      <ol className="guide-steps">
        <li>
          <h3>建立月份與選擇特製規則</h3>
          <p>點「＋ 新增月度排班」，貼上名單，選擇月份、班別與每日人數範圍。選「一般排班」或「護理排班」後，勾選需要的特製項目。</p>
        </li>
        <li>
          <h3>快速標記角色與休假</h3>
          <p>在「排班輸入格子」開啟「快速編輯」模式。把滑鼠移到人名或日期格上，按對應的數字鍵。</p>
          <table className="guide-keys" aria-label="快速編輯快捷鍵">
            <thead><tr><th scope="col">按鍵</th><th scope="col">對準人名</th><th scope="col">對準日期格</th></tr></thead>
            <tbody>{shortcuts.map(([key, role, cell]) => (
              <tr key={key}><th scope="row"><kbd>{key}</kbd></th><td>{role}</td><td>{cell}</td></tr>
            ))}</tbody>
          </table>
          <p>連畫長假時，在第一個空格按住滑鼠左鍵，沿同一列橫向拖曳。點日期標題可標記或取消國定假日。按 <kbd>Esc</kbd> 結束快速編輯。</p>
        </li>
        <li>
          <h3>一鍵自動排班與多方案比較</h3>
          <p>點「一鍵自動排班」。在「多方案比較」查看可行方案，對照候補帶班次數、連四／連五段數與假日休假差距，選好後點「開啟班表微調」。</p>
        </li>
        <li>
          <h3>互動微調與缺口協調</h3>
          <p>點格子改班或鎖定，可復原及重做。完整班表會即時驗證。若排不出來，先查看缺口日期，再到「協調追蹤與統計」處理調假建議。</p>
          <p>需要借調時，到「人員與匯入中心」匯入他班班表並重新排班。開啟缺口協調後，系統會檢查借調後的原班是否仍符合規則。</p>
        </li>
        <li>
          <h3>正式確認與匯出 Excel</h3>
          <p>確認驗證無錯誤、沒有待協調事項且狀態為「可採用」，點「確認為正式班表」，再點「匯出 Excel」儲存 .xlsx 檔。</p>
          {webMode && <aside className="guide-web">
            <strong>網頁版可免費試看前 {previewDays} 天與整月成績單</strong>
            <p>滿意後點「解鎖整月」，掃描 {bankName || "LINE Bank"} TWQR，依畫面指示轉帳 NT${price}，再點「我已完成轉帳」。確認入帳後會自動解鎖整月班表與 Excel 下載。</p>
            <p>請點「複製專屬連結」並妥善保存。任何持有連結的人都能查看及修改專案。</p>
          </aside>}
        </li>
      </ol>
    </dialog>
  );
}
