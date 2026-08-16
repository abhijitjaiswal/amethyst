#!/usr/bin/env bash
# amethyst — one-command setup.
#
# Deliberately does NOT ask for an API key, because there is nothing to ask for:
# no model endpoint is called anywhere in this project. See the README section
# "There is no AI API in this project".
set -euo pipefail
cd "$(dirname "$0")"

say()  { printf '\n\033[1m%s\033[0m\n' "$*"; }
ok()   { printf '  \033[32m✓\033[0m %s\n' "$*"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$*"; }

say "1. Python"
PY=""
for c in python3.14 python3.13 python3.12 python3; do
  command -v "$c" >/dev/null 2>&1 || continue
  v=$("$c" -c 'import sys; print("%d.%d" % sys.version_info[:2])')
  maj=${v%%.*}; min=${v##*.}
  if [ "$maj" -eq 3 ] && [ "$min" -ge 12 ]; then PY="$c"; break; fi
done
if [ -z "$PY" ]; then
  echo "  Python 3.12+ is required (scrapegraphai does not support older)." >&2
  echo "  Found: $(python3 --version 2>&1 || echo none)" >&2
  exit 1
fi
ok "$PY ($("$PY" --version 2>&1 | cut -d' ' -f2))"

say "2. Virtual environment"
if [ -d .venv ]; then
  # A venv records absolute paths in its scripts' shebangs, so moving or
  # renaming the project silently breaks pip while python itself keeps working
  # (that one is a symlink). Detect and repair rather than fail with
  # "bad interpreter", which reads as a Python problem and is not one.
  if ! ./.venv/bin/pip --version >/dev/null 2>&1; then
    warn ".venv points at an old path (project moved?) — rebuilding"
    rm -rf .venv && "$PY" -m venv .venv && ok "rebuilt .venv"
  else
    ok ".venv exists"
  fi
else
  "$PY" -m venv .venv && ok "created .venv"
fi
./.venv/bin/python -m pip install --quiet --upgrade pip

say "3. Dependencies"
echo "  installing (this pulls the LangChain stack — a few minutes, ~440 MB)"
./.venv/bin/pip install --quiet -r requirements.txt
ok "installed"

say "4. Checks"
./.venv/bin/python - <<'PY'
import importlib.util, sys
missing = [m for m in ("httpx", "bs4", "ddgs", "yaml") if not importlib.util.find_spec(m)]
print("  \033[31m✗\033[0m missing: " + ", ".join(missing)) if missing else print("  \033[32m✓\033[0m imports resolve")
sys.exit(1 if missing else 0)
PY
command -v dig >/dev/null 2>&1 && ok "dig present (used to resolve your mail host)" \
  || warn "dig not found — set AMETHYST_IMAP_HOST manually when sending"

AGENT=""
for c in claude codex cursor-agent ollama; do
  command -v "$c" >/dev/null 2>&1 && { AGENT="$c"; break; }
done
if [ -n "$AGENT" ]; then
  ok "coding agent found: $AGENT"
  case "$AGENT" in
    claude) echo "      export AMETHYST_AGENT_CMD=\"claude -p\"" ;;
    codex)  echo "      export AMETHYST_AGENT_CMD=\"codex exec\"" ;;
    ollama) echo "      export AMETHYST_AGENT_CMD=\"ollama run llama3\"" ;;
    *)      echo "      export AMETHYST_AGENT_CMD=\"$AGENT -p\"" ;;
  esac
else
  warn "no coding agent on PATH — the review and ICP steps fall back to 'Copy prompt'"
fi

say "Ready"
cat <<'TXT'
  Try the worked example:

      ./.venv/bin/python -m src.main run --icp travel-advisors --locale us --count 40

  Or target your own market — write an ICP with your agent:

      claude          # then paste prompts/make_icp.md with your two blanks filled

  Then browse what came back:

      ./run-ui.sh     # http://127.0.0.1:8765

  No API key is needed for any of the above.
TXT
