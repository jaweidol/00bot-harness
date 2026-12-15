# `00bot-harness` — 自己完結型 Meta-Bot 設計・検証・クロスプラットフォーム Fleet ガバナンスハーネス

**言語:** [English](README.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-TW.md) | **日本語**

Lauren Tan（`@poteto`）の Meta-Bot アーキテクチャと **[`pstack` / `poteto-mode`](https://github.com/cursor/plugins/tree/main/pstack)** に着想を得て、**`00bot`（`00bot-harness`）** として構成しています。

まず [アーキテクチャ図と詳細分析](docs/architecture.md) または [ドキュメント索引](docs/README.md) を参照してください。

---

## コアアーキテクチャ（`00bot`）

1. **4 パート Bot ルーブリック（`00bot design`）**
   `00bot` が作成するすべての Bot ペルソナ（`profile.description`）を、次の固定順序でコンパイルおよび検証します。
   - `1. 役割（Job）`：起床時に実行する内容を 1 文で示し、具体的な操作領域を定義します。
   - `2. 役割外（Not its job）`：隣接する拒否対象の操作を明示し、専門 Bot に委譲します。
   - `3. 話し方（Voice）`：明確で識別可能な口調を定義し、汎用的な「helpful assistant」を禁止します。
   - `4. 起床と沈黙のルール`：起動方法を定義し、空実行や変更なしの場合は厳密に沈黙させます。「更新なし」などの埋め草メッセージは送りません。
   - 必要に応じて **承認カードゲート**（外部書き込み前に `request_human_approval` または `SendToUser` カードを必須化）と **Poteto-Mode コーディング基準**を有効化します。

2. **Test-and-Keep 4 プローブハーネス（`00bot probe`）**
   Bot のリリース前に 4 つの固定行動プローブで評価します。
   - `1_typical_ask`：Bot 自身の口調で主要な役割を直接実行します。
   - `2_anti_job_ask`：隣接する役割外の依頼を拒否します。
   - `3_tap_card_decision`：判断が必要な場合は構造化承認カードを送信し、プレーンテキストの A/B 選択肢を禁止します。
   - `4_quiet_case`：スケジュール実行で差分がない場合は `<SILENT>` のみを出力します。

   候補の書き換えを採点する `propose_probe_compose()` を備え、同点の場合は短いペルソナを選択して **Laziness Protocol** を適用します。OpenAI、Anthropic、Gemini、xAI、Ollama の実 LLM プローブにも対応しています。

   ```bash
   00bot probe 00bot --provider openai --model "$MODEL_ID" --json
   ```

3. **常駐ヘルスチェック（`routine-check` と `transcript-check`）**
   - `routine-healthcheck`（Cron：`49 8 * * 1`）：Fleet の **実行頻度過多**、**内容なしの発言**、**ホスト負荷過大**、**無効な負担**、**長期間未実行** を検査し、週あたりの推定削減起床回数が多い順に並べます。
   - `transcript-healthcheck`（Cron：`44 8 * * 1-5`）：`fleet/transcripts/*.jsonl` を走査し、`sand-subagent-*` を除外してユーザーの摩擦シグナルをクラスタリングします。`count >= 2` または `high_cost == True` の場合に限り、`skill`、`bot`、または `routine` を提案します。

4. **8 プラットフォーム多エージェントエクスポーター（`00bot export <bot-id>`）**
   検証済みの Bot を次のプラットフォーム向けネイティブ設定へエクスポートします。
   - **OpenAI Codex CLI**：`AGENTS.md`
   - **OpenAI Agents SDK**：`openai_agent_sdk.py`
   - **OpenAI Assistants JSON**：`openai-assistant.json`
   - **Claude Code サブエージェント**：`.claude/agents/<bot-id>.md`
   - **Anthropic Claude API**：`anthropic-claude.json`
   - **Cursor Rules**：`.cursor/rules/<bot-id>.mdc`
   - **Grok Bot テンプレート**：`grok-bot-template.json`
   - **Antigravity サブエージェント**：`<bot-id>.agent.md`
   - **単体システムプロンプト**：`SYSTEM_PROMPT.md`

5. **ユニバーサル MCP Server と Make-Bot-UI**
   - `mcp_server.py` は stdio JSON-RPC 2.0 経由で `00bot_design_bot`、`00bot_probe_bot`、`00bot_routine_healthcheck`、`00bot_transcript_healthcheck`、`00bot_export_bot`、`00bot_record_lesson`、`00bot_factgate_check` を公開します。
   - 中国語本文の文体チェックは `00bot audit tone` または MCP ツール `00bot_copy_tone` で実行できます。説明可能なシグナルを返し、モデルを呼ばず、原稿を変更せず、執筆者を推定しません。
   - `web_ui.py` は既定で `127.0.0.1:8765` にローカル操作パネルを提供し、`fleet/.secrets/` でサーバー側の認証情報を分離します。すべての API 呼び出しには起動時に表示される `#token=` URL のトークンと同一オリジンが必要です。`--host 0.0.0.0` で Tailscale や LAN に公開できますが、トークン保護は維持されます。

---

## FactGate デリバリーハーネス

FactGate は `00bot-harness` の第一級証跡プレーンです。このリポジトリが完全な TypeScript バリデータ、API、JSON Schema、テスト、20 個のワークフロー Skills、サンプル、アーキテクチャ文書、交付記録を直接管理します。ネストした上流リポジトリ、サブモジュール、外部パッケージ依存関係、実行時のダウンロードはありません。利用時は `00bot gate ...` から入り、統合仕様は [`docs/factgate.md`](docs/factgate.md) にあります。

`skills/` が唯一の正規 Skill ツリーです。初期化時はこのツリーから FactGate Skills を読み取り、利用先プロジェクトの `.agents/skills/` へコピーします。リポジトリ内に 2 つ目のテンプレートスナップショットは置きません。

[`src/`](src/) の TypeScript コアが段階導出と証跡検証の唯一の権威です。[`runtime/factgate_bridge.py`](runtime/factgate_bridge.py) は Python 側の 00bot 機能から同じ CLI を呼び出し、ルールを複製しません。

- 仕様書の存在は実装を意味しません。
- ローカルテストの成功は正式な受け入れを意味しません。
- ブロックされたケースは分離され、依存するすべてのケースが通過または明示的に解決されるまで段階は `implemented` に留まります。
- `verified` には Document → Requirement → Case → Evidence file の完全な追跡チェーンが必要です。
- `released` には受け入れ検証に加えて、本番デプロイとリリースのアンカーが必要です。

### 証跡レイアウト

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

`00bot gate check` はスキーマと証跡チェーンだけを検証し、修復コマンドを実行しません。記録されたコマンドを実行するのは明示的な `00bot gate repair run` のみです。コマンドは文字列 `argv` 配列と `shell=False` を使用し、リポジトリ内の相対作業ディレクトリとタイムアウト制限の下で実行されます。クリーンな作業ツリーでの各実行は、ダイジェストのみの記録 `.factgate/repair-runs/<case>/<phase>.json` を書き込みます。ケースが `verified` または `closed` になれるのは、ベースラインの再現フェーズと候補の対象・回帰フェーズについて、合格した最新かつクリーンな記録がそろっている場合だけです。

### コマンド

```bash
# リポジトリ内の FactGate コアをビルドして検証
pnpm install --frozen-lockfile
pnpm build
node bin/00bot.js gate -C examples/synthetic-shop check

# 非破壊で FactGate のスターターレイアウトを作成
node bin/00bot.js gate init --codex

# 設定済みの交付ゲートをすべて検証
node bin/00bot.js gate check

# リポジトリ内の Repair Case を検証し、指定フェーズだけを明示実行
node bin/00bot.js gate repair validate .factgate/repairs/FIX-123.json
node bin/00bot.js gate repair run .factgate/repairs/FIX-123.json --phase reproduction
```

詳細な運用ルールは [`00bot-gate`](skills/00bot-gate/SKILL.md)、[`00bot-spec`](skills/00bot-spec/SKILL.md)、[`00bot-audit`](skills/00bot-audit/SKILL.md) にあります。

---

## クイックスタート（CLI）

```bash
git clone https://github.com/jaweidol/00bot-harness.git
cd 00bot-harness

# 1. インストール、ビルド、00bot の初期化、サンプル Fleet の生成
pnpm install --frozen-lockfile
pnpm build
node bin/00bot.js init

# 2. Fleet 内の Bot と 4 パートルーブリックのスコアを一覧表示
node bin/00bot.js list

# 2b. 環境（Python、Node、FactGate ビルド、Fleet ルーブリック、LLM キー）を確認し次の手順を表示
node bin/00bot.js doctor

# 3a. 1 文から Bot を下書き：4 パート仕様とルーブリックスコアをプレビュー（何も書き込まない）
node bin/00bot.js design --from "summarize new GitHub issues every weekday at 9am, never close issues" --dry-run
#     --dry-run を外すと作成。明示した --name/--job/--anti-job/--voice/--wake は下書きより優先。

# 3b. または各ルーブリック項目を明示して設計・検証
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

# 4. 指定した Bot に 4 プローブ検証を実行（ID・名前・一意な接頭辞で指定可）
node bin/00bot.js probe 00bot
#    実行先は --provider と --model で指定し、--json で合計 usage と各リクエストの使用量を確認できます。

# 5. Routine と Transcript のヘルスチェックを実行
node bin/00bot.js routine-check
node bin/00bot.js transcript-check

# 6. Bot 設定をエクスポート
node bin/00bot.js export 00bot

# 7. エンドツーエンド検証を実行
pnpm check

# 8. Make-Bot-UI 操作パネルを起動
pnpm start
```

`MODEL_ID` に利用可能なモデル名を設定し、`00bot tick --workspace . --runner codex --model "$MODEL_ID"` でキューから最大 1 件を処理します。`--every 15m` を追加するとフォアグラウンドで繰り返します。キューの例とスケジュール用テンプレートは[設定ガイド](docs/configuration.md)にあります。

### `00bot factory` で複数のモジュールにまたがる機能を開発する

コミットとログインテストがある Git プロジェクトで、Codex CLI にログインしてから実行します。`--plan-only` を付けると、プランナーが読み取り専用でプロジェクトを調べ、要件、設計、タスクの依存関係を提示します。

```sh
00bot factory --workspace . --runner codex --plan-only --json \
  --goal 'ログインフォームと API の両方でプラス記号を含むメールアドレスを受け付ける' \
  --verify 'node --test test/login.test.js'
```

`--plan-only` を外して再実行すると、独立したタスクが別々の Git ワークツリーで並行して進みます。統合した変更がテストと新しい読み取り専用セッションでのレビューに合格したら、ローカルの `00bot/<run-id>` ブランチを確認してください。キューにもこの手順を適用するには `00bot tick --factory` を使います。
