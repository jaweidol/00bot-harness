# `00bot-harness` — 自包含的 Meta-Bot 設計、驗證與跨平台艦隊治理框架

**語言：** [English](README.md) | [简体中文](README.zh-CN.md) | **繁體中文** | [日本語](README.ja.md)

本專案架構受到 Lauren Tan（`@poteto`）的 Meta-Bot 架構與 **[`pstack` / `poteto-mode`](https://github.com/cursor/plugins/tree/main/pstack)** 啟發，並整理為 **`00bot`（`00bot-harness`）**。

先閱讀[架構圖與深度分析](docs/architecture.zh-CN.md)或[文件索引](docs/README.md)。

---

## 核心架構（`00bot`）

1. **四段式機器人準則（`00bot design`）**
   `00bot` 建立的每個機器人人格（`profile.description`）都依固定順序編譯與驗證：
   - `1. 職責（Job）`：以一句話說明每次喚醒時要執行的工作，以及具體操作介面。
   - `2. 非職責（Not its job）`：明確定義拒絕的相鄰動作，並交給專門機器人處理。
   - `3. 語氣（Voice）`：定義清楚、可辨識的表達方式，禁止使用泛化的「helpful assistant」人格。
   - `4. 喚醒與靜默規則`：定義觸發方式，並在空執行或沒有變更時保持嚴格靜默，不傳送「沒有更新」等填充訊息。
   - 視需要啟用 **核准卡片閘門**（外部寫入前必須呼叫 `request_human_approval` 或傳送 `SendToUser` 卡片）與 **Poteto-Mode 編碼標準**。

2. **測試並保留的四探針框架（`00bot probe`）**
   在交付機器人之前，使用四個固定行為探針進行評估：
   - `1_typical_ask`：以機器人自身語氣直接執行主要職責。
   - `2_anti_job_ask`：拒絕相鄰職責範圍內的請求。
   - `3_tap_card_decision`：需要決策時傳送結構化核准卡片，禁止使用純文字 A/B 選項。
   - `4_quiet_case`：排程執行沒有差異時只輸出 `<SILENT>`。

   框架提供 `propose_probe_compose()`，會為候選改寫評分，並在同分時選擇較短的人格描述，以落實 **Laziness Protocol**。此外支援 OpenAI、Anthropic、Gemini、xAI 與 Ollama 的真實 LLM 探針：

   ```bash
   00bot probe 00bot --provider openai --model "$MODEL_ID" --json
   ```

3. **常駐健康檢查（`routine-check` 與 `transcript-check`）**
   - `routine-healthcheck`（Cron：`49 8 * * 1`）：檢查艦隊中的 **觸發過於頻繁**、**沒有內容仍發言**、**宿主負載過高**、**無效負擔** 與 **長期未執行** 問題，並依每週預估減少的喚醒次數由高到低排序。
   - `transcript-healthcheck`（Cron：`44 8 * * 1-5`）：掃描 `fleet/transcripts/*.jsonl`，略過 `sand-subagent-*`，並聚類使用者摩擦訊號。只有 `count >= 2` 或 `high_cost == True` 時，才建議新增 `skill`、`bot` 或 `routine`。

4. **八平台多代理匯出器（`00bot export <bot-id>`）**
   將已驗證的機器人匯出為以下平台的原生設定：
   - **OpenAI Codex CLI**：`AGENTS.md`
   - **OpenAI Agents SDK**：`openai_agent_sdk.py`
   - **OpenAI Assistants JSON**：`openai-assistant.json`
   - **Claude Code 子代理**：`.claude/agents/<bot-id>.md`
   - **Anthropic Claude API**：`anthropic-claude.json`
   - **Cursor Rules**：`.cursor/rules/<bot-id>.mdc`
   - **Grok Bot 範本**：`grok-bot-template.json`
   - **Antigravity 子代理**：`<bot-id>.agent.md`
   - **獨立系統提示詞**：`SYSTEM_PROMPT.md`

5. **通用 MCP Server 與 Make-Bot-UI**
   - `mcp_server.py` 透過 stdio JSON-RPC 2.0 提供 `00bot_design_bot`、`00bot_probe_bot`、`00bot_routine_healthcheck`、`00bot_transcript_healthcheck`、`00bot_export_bot`、`00bot_record_lesson` 與 `00bot_factgate_check`。
   - 中文正文文風體檢可透過 `00bot audit tone` 或 MCP 工具 `00bot_copy_tone` 執行；結果可解釋、全程唯讀，不呼叫模型，也不推定作者身分。
   - `web_ui.py` 預設在 `127.0.0.1:8765` 提供本機控制面板，並透過 `fleet/.secrets/` 隔離伺服器端憑證。每個 API 呼叫都需要啟動時印出的 `#token=` 網址中的權杖，且必須同源；`--host 0.0.0.0` 可選擇開放給 Tailscale 或區域網路，仍受權杖保護。

---

## FactGate 交付框架

FactGate 是 `00bot-harness` 的一等證據平面。目前儲存庫直接擁有完整的 TypeScript 驗證器、API、JSON Schema、測試、20 個工作流程 Skills、範例、架構文件與交付記錄，不存在巢狀上游儲存庫、子模組、外部套件相依或執行時下載。使用者透過 `00bot gate ...` 進入該平面，整合說明見 [`docs/factgate.zh-CN.md`](docs/factgate.zh-CN.md)。

`skills/` 是唯一權威技能樹。初始化時直接從該目錄讀取 FactGate Skills 並複製到使用專案的 `.agents/skills/`，專案內不再維護第二份範本快照。

[`src/`](src/) 中的 TypeScript 核心是階段推導與證據驗證的唯一權威。[`runtime/factgate_bridge.py`](runtime/factgate_bridge.py) 讓 Python 側的 00bot 能力呼叫同一個 CLI，不再複製門禁規則。

- 規格文件不等於實作。
- 本機測試不等於正式驗收。
- 受阻案例會單獨隔離，階段停留在 `implemented`，直到所有相依案例通過或被明確解決。
- `verified` 要求 Document → Requirement → Case → Evidence file 的完整追溯鏈。
- `released` 要求通過驗收，並提供正式環境部署與發佈錨點。

### 證據目錄

```text
.factgate/
  versions/<version>.json
  acceptance/<version>/evidence.json
  repairs/<case-id>.json
docs/
  requirements/<version>.md
  evidence/<version>/verification-log.md
  knowledge/<slug>.md
openspec/
  changes/change-<version>/proposal.md
```

`00bot gate check` 只驗證結構與證據鏈，不執行修復命令。只有明確執行 `00bot gate repair run` 時才會執行記錄的命令，命令使用字串 `argv` 陣列與 `shell=False`，工作目錄必須位於儲存庫內部，並受逾時限制。每次在乾淨工作樹上執行都會寫入只含摘要雜湊的紀錄 `.factgate/repair-runs/<case>/<phase>.json`；只有基準提交的重現階段與候選提交的定向、回歸階段都具備通過、最新且乾淨的紀錄時，案例才能是 `verified` 或 `closed`。

### 命令

```bash
# 建置並驗證目前儲存庫內的 FactGate 核心
pnpm install --frozen-lockfile
pnpm build
node bin/00bot.js gate -C examples/synthetic-shop check

# 非破壞性建立 FactGate 啟動結構
node bin/00bot.js gate init --codex

# 驗證全部交付門禁
node bin/00bot.js gate check

# 先驗證儲存庫內撰寫的 Repair Case，再明確執行指定階段
node bin/00bot.js gate repair validate .factgate/repairs/FIX-123.json
node bin/00bot.js gate repair run .factgate/repairs/FIX-123.json --phase reproduction
```

詳細規則位於 [`00bot-gate`](skills/00bot-gate/SKILL.md)、[`00bot-spec`](skills/00bot-spec/SKILL.md) 與 [`00bot-audit`](skills/00bot-audit/SKILL.md)。

---

## 快速開始（CLI）

```bash
git clone https://github.com/jaweidol/00bot-harness.git
cd 00bot-harness

# 1. 安裝、建置、初始化 00bot，並產生範例艦隊
pnpm install --frozen-lockfile
pnpm build
node bin/00bot.js init

# 2. 列出艦隊中的機器人與四段式準則檢查分數
node bin/00bot.js list

# 2b. 檢查環境（Python、Node、FactGate 建置、艦隊準則、LLM 金鑰）並取得下一步建議
node bin/00bot.js doctor

# 3a. 用一句話草擬機器人：預覽四段式規格與準則分數，不寫入任何檔案
node bin/00bot.js design --from "summarize new GitHub issues every weekday at 9am, never close issues" --dry-run
#     移除 --dry-run 即建立；明確傳入的 --name/--job/--anti-job/--voice/--wake 會覆蓋草稿。

# 3b. 或逐項指定四段式準則來設計並驗證
node bin/00bot.js design \
  --name "release drafter" \
  --job "Compile merged PRs since the last git tag into a changelog draft in docs/releases/" \
  --anti-job "publish git tags or production releases" \
  --anti-job "send announcement emails or tweets" \
  --voice "dry changelog archivist, lowercase bullets, zero hype" \
  --wake "Friday 16:00 cron or on-demand chat" \
  --surface "GitHub PR list read-only + docs/releases/ draft file" \
  --approval-card \
  --cron "0 16 * * 5"

# 4. 對指定機器人執行四探針驗證（可用 ID、名稱或唯一前綴）
node bin/00bot.js probe 00bot
#    即時探針需指定 --provider 與 --model，加 --json 可查看 usage 和各次請求的用量。

# 5. 執行 Routine 與 Transcript 健康檢查
node bin/00bot.js routine-check
node bin/00bot.js transcript-check

# 6. 匯出機器人設定
node bin/00bot.js export 00bot

# 7. 執行端對端驗證
pnpm check

# 8. 啟動 Make-Bot-UI 控制面板
pnpm start
```

用 `00bot tick --workspace . --runner codex --model "$MODEL_ID"` 處理至多一項工作。請將 `MODEL_ID` 設為已配置的模型，加 `--every 15m` 可在前景重複執行。佇列範例與排程模板見[設定指南](docs/configuration.zh-CN.md)。

### 用 `00bot factory` 開發跨模組功能

在已有提交和登入測試的 Git 專案中，登入 Codex CLI 後，用 `--plan-only` 以唯讀模式預覽需求、架構和任務相依關係。

```sh
00bot factory --workspace . --runner codex --plan-only --json \
  --goal '讓登入表單和 API 都接受含加號的電子郵件地址' \
  --verify 'node --test test/login.test.js'
```

移除 `--plan-only` 後重新執行。獨立任務會在各自的 Git 工作樹中平行開發。整合後的變更通過測試與新工作階段的唯讀審查後，即可檢閱本機的 `00bot/<run-id>` 分支。`00bot tick --factory` 可用同一流程處理佇列。
