# 醫院三班共用排班系統 — 資料契約與規則規格（Data Contract v0.1）

本文件定義系統核心引擎（`engine/scheduler_engine`）所使用的標準資料結構與規則語意。
原始院內文件（名單、長假必休、一般畫假、其他班班表）經 AI 轉換後，皆應對應到此標準 JSON 契約，再進入匯入前檢核與排班引擎。

## 1. 核心設計原則
- **三班共用底層**：人員使用唯一 `staff_id`，`home_shift` 表示固定所屬班別，`support_shifts` 表示具備支援能力（不代表已同意當次跨班）。
- **分階段匯入**：可僅匯入單一目標班別（如 `target_shifts = ["EVENING"]`）開始排班；其他班已排好的班表透過 `existing_assignments`（標記 `is_external_shift_baseline = true`）按需補入。
- **「未知」與「休假」嚴格分離**：未提供的上期或外班資料以 `UNKNOWN` 表示，系統會於驗證報告中標示未完成檢查項目，絕不誤算為休假。
- **已確認 vs 待協調**：未獲同意的跨班支援或畫假調整僅會出現在 `NEEDS_COORDINATION` 狀態的候選方案中，不可誤算為已到位人力。

## 2. 排班規則摘要
### 硬性規則（Hard Constraints）
1. **人數範圍**：每日每目標班出勤人數須落在 `[min_staff, max_staff]`（`leader_included_in_count` 預設為 `true`）。
2. **當班 Leader**：每班必指定 1 位具備該班正式或候補 Leader 資格的出勤人員。
3. **必休與鎖定**：`MANDATORY` 必休（如長假）與 `locked = true` 班次絕對保留；第一輪同時完整保留所有 `REQUESTED` 一般畫假與固定班別歸屬。
4. **兩週至少休 4 天（固定週期）**：依 `rules.cycle_anchor_date` 對齊的每 14 天固定區間（跨月跨年延續，銜接 `prior_history`）總休假 `>= min_off_days_per_14d`（預設 4 天），不要求連休。若啟用 `enforce_statutory_leave_types`，同步依 `labor_system`（一般／二週彈性／四週彈性）檢查《勞基法》第 36 條例假與休息日。
5. **最多連上 5 天**：任意連續 6 天（含上期尾端銜接）出勤天數 `<= 5`，嚴禁連 6。
6. **班間休息與單日單班**：預設一天最多 1 班；相鄰兩班結束至開始之間隔須 `>= min_rest_hours_between_shifts`（預設 11 小時）。
7. **經驗與帶教底線**：滿足每班 `min_independent_staff`、`max_junior_staff` 與 `min_mentors_per_junior`。
8. **跨班借調連帶合規**：從已匯入的其他班借人時，原班仍須維持人數、Leader 與經驗門檻，否則須同時提出連動補位。

### 軟性目標（Soft Constraints）
1. **減少候補 Leader 帶班次數**（全期整體最小化；候補以一般身分出勤不懲罰）。
2. **減少高壓連班**：最小化完整「連 5」與「連 4」段數（連 5 權重 >> 連 4，一段連 5 不重複算連 4），並懲罰單人集中多次連 4／連 5。
3. **假日休假平均**：依 `rules.holidays` 日曆縮小每人假日休假數差距（含 `prior_holiday_off_count` 跨期累計與長假比例校正）。
4. **工作量與帶班均衡**：班數貼近 `target_shifts_in_period`、Leader 帶班次數均勻、出勤人數貼近 `ideal_staff`。
5. **最小改動量**：重排時減少與基準班表的差異。

## 3. 主要資料模型
對應實作於 [`engine/scheduler_engine/models.py`](../engine/scheduler_engine/models.py)：
- `StaffMember`：人員主檔、所屬班別、可支援班別、正式／候補 Leader 資格、年資與獨立／帶教屬性、應排班數。
- `LeaveEntry`：必休（`MANDATORY`）與可協調畫假（`REQUESTED`），含詳細法定假別 `LeaveCategory` 與來源追蹤。
- `DailyShiftDemand`：每日各班最低／最高／理想人數與經驗搭配門檻。
- `ExistingAssignment`：上期尾端班表（`prior_history`）、已鎖定班次或按需匯入的他班班表。
- `SchedulingRules`：工時制度、固定週期起算日、連勤上限、班間休息、假日日曆、目標權重。
- `CoordinationFeedback`：協調結果回饋（同意／拒絕／有條件同意）。
- `SolveResponse`：包含預檢報告、求解狀態、3～5 套候選方案（含比較指標、協調卡片、獨立驗證報告）及無解時的缺口診斷。
