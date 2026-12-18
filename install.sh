#!/usr/bin/env bash
# install.sh — One-click installer for `00bot-harness`
# Installs:
# 1. Global CLI commands (`00bot`, `00bot-autopilot`, `00bot-mcp`, `00bot-factgate`) into `~/.local/bin`
# 2. Antigravity Global Plugin (`~/.gemini/config/plugins/00bot-harness`) — single source, zero duplicate loose skills
# 3. Universal `.agents/skills/00bot-*` symlinks for Codex / Claude Code without polluting `~/.gemini/config/skills/`

set -euo pipefail

HARNESS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOCAL_BIN="${HOME}/.local/bin"
AGY_SKILLS_DIR="${HOME}/.gemini/config/skills"
AGY_PLUGINS_DIR="${HOME}/.gemini/config/plugins/00bot-harness"
UNIVERSAL_SKILLS_DIR="${HOME}/.agents/skills"
SKILL_COUNT="$(find "${HARNESS_DIR}/skills" -mindepth 1 -maxdepth 1 -type d | wc -l | tr -d ' ')"

echo "=== [1/3] Building and installing the 00bot command suite into ${LOCAL_BIN} ==="
mkdir -p "${LOCAL_BIN}"

if [ ! -f "${HARNESS_DIR}/dist/cli.js" ] || [ ! -f "${HARNESS_DIR}/node_modules/@babel/parser/package.json" ]; then
  if command -v pnpm >/dev/null 2>&1; then
    (cd "${HARNESS_DIR}" && pnpm install --frozen-lockfile && pnpm build)
  elif command -v corepack >/dev/null 2>&1; then
    (cd "${HARNESS_DIR}" && corepack pnpm install --frozen-lockfile && corepack pnpm build)
  else
    echo "pnpm 11.19.0 is required to build the integrated FactGate CLI." >&2
    exit 1
  fi
fi

cat > "${LOCAL_BIN}/00bot" <<EOF
#!/usr/bin/env bash
exec node "${HARNESS_DIR}/bin/00bot.js" "\$@"
EOF

cat > "${LOCAL_BIN}/00bot-autopilot" <<EOF
#!/usr/bin/env bash
exec node "${HARNESS_DIR}/bin/00bot-autopilot.js" "\$@"
EOF

cat > "${LOCAL_BIN}/00bot-mcp" <<EOF
#!/usr/bin/env bash
exec node "${HARNESS_DIR}/bin/00bot-mcp.js" "\$@"
EOF

cat > "${LOCAL_BIN}/00bot-factgate" <<EOF
#!/usr/bin/env bash
exec node "${HARNESS_DIR}/dist/cli.js" "\$@"
EOF

rm -f "${LOCAL_BIN}/00bot-proofgate" "${LOCAL_BIN}/00bot-deliveryguard"
chmod +x "${LOCAL_BIN}/00bot" "${LOCAL_BIN}/00bot-autopilot" "${LOCAL_BIN}/00bot-mcp" "${LOCAL_BIN}/00bot-factgate"

echo "=== [2/3] Installing ${SKILL_COUNT} Unified 00bot-* Skills into Plugin Bundle (${AGY_PLUGINS_DIR}) ==="
mkdir -p "${AGY_SKILLS_DIR}" "${AGY_PLUGINS_DIR}" "${UNIVERSAL_SKILLS_DIR}"

# Remove legacy duplicate loose skills from ~/.gemini/config/skills/ so Antigravity loads them once via the plugin
rm -rf \
  "${AGY_SKILLS_DIR}/00bot-"* \
  "${AGY_SKILLS_DIR}/factgate-"* \
  "${AGY_SKILLS_DIR}/proofgate-"* \
  "${AGY_SKILLS_DIR}/acceptance-gate" \
  "${AGY_SKILLS_DIR}/design-bot" \
  "${AGY_SKILLS_DIR}/knowledge-capture" \
  "${AGY_SKILLS_DIR}/make-bot-ui" \
  "${AGY_SKILLS_DIR}/openspec-workflow" \
  "${AGY_SKILLS_DIR}/poteto-mode" \
  "${AGY_SKILLS_DIR}/repair-case" \
  "${AGY_SKILLS_DIR}/request-diagnosis" \
  "${AGY_SKILLS_DIR}/routine-healthcheck" \
  "${AGY_SKILLS_DIR}/transcript-healthcheck" \
  "${AGY_SKILLS_DIR}/repo-audit" \
  "${AGY_SKILLS_DIR}/copy-review"

# Clean and populate the Antigravity plugin skills directory
rm -rf "${AGY_PLUGINS_DIR}/skills"
mkdir -p "${AGY_PLUGINS_DIR}/skills" "${AGY_PLUGINS_DIR}/agents" "${AGY_PLUGINS_DIR}/rules"
cp "${HARNESS_DIR}/plugin.json" "${AGY_PLUGINS_DIR}/"
cp "${HARNESS_DIR}/README.md" "${AGY_PLUGINS_DIR}/"
cp "${HARNESS_DIR}/THIRD_PARTY_NOTICES.md" "${AGY_PLUGINS_DIR}/"
cp -R "${HARNESS_DIR}/skills/"* "${AGY_PLUGINS_DIR}/skills/"
cp -R "${HARNESS_DIR}/agents/"* "${AGY_PLUGINS_DIR}/agents/"

# Sync universal ~/.agents/skills/00bot-* for Codex / Claude Code
rm -rf "${UNIVERSAL_SKILLS_DIR}/00bot-"* "${UNIVERSAL_SKILLS_DIR}/factgate-"* "${UNIVERSAL_SKILLS_DIR}/proofgate-"*
cp -R "${HARNESS_DIR}/skills/"* "${UNIVERSAL_SKILLS_DIR}/"
if [ -d "${HOME}/.claude/skills" ]; then
  rm -rf "${HOME}/.claude/skills/00bot-"* "${HOME}/.claude/skills/repo-audit" "${HOME}/.claude/skills/copy-review"
  for sdir in "${UNIVERSAL_SKILLS_DIR}/00bot-"*; do
    ln -sfn "${sdir}" "${HOME}/.claude/skills/$(basename "${sdir}")"
  done
fi

{
  echo '# AGENTS.md — 00bot (`00bot`)'
  echo
  sed -n '/^Job:/,$p' "${HARNESS_DIR}/agents/00bot.md"
} > "${AGY_PLUGINS_DIR}/rules/AGENTS.md"

cat > "${AGY_PLUGINS_DIR}/mcp_config.json" <<EOF
{
  "mcpServers": {
    "00bot-harness": {
      "command": "python3",
      "args": [
        "${HARNESS_DIR}/runtime/mcp_server.py"
      ]
    }
  }
}
EOF

echo "=== [3/3] Initializing 00bot fleet & standing healthcheck routines ==="
python3 "${HARNESS_DIR}/runtime/harness.py" init --empty > /dev/null

echo ""
echo "00bot-harness installed cleanly from ${HARNESS_DIR}!"
echo "  - Global CLI binaries: ${LOCAL_BIN}/00bot, ${LOCAL_BIN}/00bot-autopilot, ${LOCAL_BIN}/00bot-mcp, ${LOCAL_BIN}/00bot-factgate"
echo "  - Antigravity Plugin:  ${AGY_PLUGINS_DIR} (${SKILL_COUNT} unified 00bot-* skills, zero duplicate loose copies)"
echo "  - Universal Skills:    ${UNIVERSAL_SKILLS_DIR}/00bot-*"
