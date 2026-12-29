#!/usr/bin/env bash

# Detect whether the script is sourced (safe in both bash and zsh)
_is_sourced=0
if [ -n "${ZSH_VERSION:-}" ]; then
  case "${ZSH_EVAL_CONTEXT:-}" in *:file*) _is_sourced=1 ;; esac
  SCRIPT_PATH="$(eval 'printf "%s" "${(%):-%x}"')"
else
  if [ "${BASH_SOURCE[0]:-}" != "$0" ]; then
    _is_sourced=1
  fi
  SCRIPT_PATH="${BASH_SOURCE[0]:-$0}"
fi

if [ "$_is_sourced" -eq 0 ]; then
  set -euo pipefail
fi

_die() {
  echo "$1" >&2
  if [ "$_is_sourced" -eq 1 ]; then
    return 1
  else
    exit 1
  fi
}

DIR="$(cd "$(dirname "$SCRIPT_PATH")" && pwd)"
cd "$DIR"

VENV_DIR="$DIR/.venv"
ENV_FILE="$DIR/.env"
REQ_FILE="$DIR/requirements.txt"
REQ_HASH_FILE="$VENV_DIR/.req.sha256"

ensure_requirements_file() {
  if [ ! -f "$REQ_FILE" ]; then
    cat << 'EOF' > "$REQ_FILE"
mcp>=1.26.0,<2.0.0
httpx>=0.27.0
python-dotenv>=1.0.0
EOF
    echo "[SETUP] Created default requirements.txt"
  fi
}

ensure_venv_and_activate() {
  if [ ! -f "$VENV_DIR/bin/activate" ]; then
    echo "[SETUP] No .venv found — creating virtual environment..."
    if ! python3 -m venv "$VENV_DIR"; then
      _die "[ERROR] Failed to create .venv. Install python3-venv first: sudo apt update && sudo apt install -y python3-venv python3-pip"
      return 1
    fi
  fi

  # Always activate .venv on startup
  # shellcheck disable=SC1091
  source "$VENV_DIR/bin/activate"
}

install_requirements() {
  local force="${1:-0}"
  local cur_hash prev_hash=""
  cur_hash="$(sha256sum "$REQ_FILE" | awk '{print $1}')"
  [ -f "$REQ_HASH_FILE" ] && prev_hash="$(cat "$REQ_HASH_FILE")"

  local missing_pkgs=0
  if ! python -c "import mcp, httpx, dotenv" >/dev/null 2>&1; then
    missing_pkgs=1
  fi

  if [ "$force" -eq 1 ] || [ "$cur_hash" != "$prev_hash" ] || [ "$missing_pkgs" -eq 1 ]; then
    echo "[SETUP] Downloading & installing packages from requirements.txt..."
    pip install --upgrade pip
    pip install -r "$REQ_FILE"
    echo "$cur_hash" > "$REQ_HASH_FILE"
  fi
}

ensure_env() {
  if [ ! -f "$ENV_FILE" ]; then
    cat << 'EOF' > "$ENV_FILE"
LEETCODE_SESSION=
LEETCODE_CSRF_TOKEN=
OLLAMA_URL=
OLLAMA_MODEL=qwen2.5-coder:14b
DELAY_SECONDS=15
EOF
    echo "[SETUP] Created $ENV_FILE"
    echo "Paste LEETCODE_SESSION and LEETCODE_CSRF_TOKEN into .env, then run ./startup.sh again."
    return 2
  fi

  # Strip accidental Windows CRLF line endings
  sed -i 's/\r$//' "$ENV_FILE"
}

save_env_url() {
  local new_url="${1%/}"
  python - "$ENV_FILE" "$new_url" << 'PY'
import sys
from pathlib import Path

env_path, url = Path(sys.argv[1]), sys.argv[2]
lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
out, found = [], False
for line in lines:
    if line.startswith("OLLAMA_URL="):
        out.append(f"OLLAMA_URL={url}")
        found = True
    else:
        out.append(line)
if not found:
    out.append(f"OLLAMA_URL={url}")
env_path.write_text("\n".join(out) + "\n", encoding="utf-8")
PY
}

get_env_val() {
  python - "$ENV_FILE" "$1" << 'PY'
import os, sys
from dotenv import load_dotenv
load_dotenv(sys.argv[1], override=True)
print(os.getenv(sys.argv[2], ""))
PY
}

require_cookies() {
  local s c
  s="$(get_env_val LEETCODE_SESSION)"
  c="$(get_env_val LEETCODE_CSRF_TOKEN)"
  if [ -z "$s" ] || [ -z "$c" ]; then
    _die "[ERROR] LEETCODE_SESSION or LEETCODE_CSRF_TOKEN is empty in .env"
    return 1
  fi
}

resolve_url() {
  local arg_url="${1:-}"
  if [ -n "$arg_url" ]; then
    save_env_url "$arg_url"
    echo "${arg_url%/}"
  else
    local saved
    saved="$(get_env_val OLLAMA_URL)"
    if [ -z "$saved" ]; then
      _die "[ERROR] No ngrok URL provided or saved in .env. Usage: ./startup.sh https://xxxx.ngrok-free.app"
      return 1
    fi
    echo "${saved%/}"
  fi
}

check_tunnel() {
  local url="$1"
  echo "[CHECK] Testing ngrok Ollama tunnel: $url"
  python - "$url" << 'PY'
import json, sys, urllib.request

url = sys.argv[1].rstrip("/")
req = urllib.request.Request(
    f"{url}/api/ps",
    headers={
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36",
        "ngrok-skip-browser-warning": "true",
    },
)
with urllib.request.urlopen(req, timeout=20) as r:
    data = json.loads(r.read().decode())
models = data.get("models", [])
if not models:
    print("[WARN] Tunnel is reachable, but no model is currently warm in VRAM.")
else:
    for m in models:
        gb = m.get("size_vram", 0) / (1024**3)
        print(f"[OK] Loaded in VRAM: {m.get('name')} ({gb:.2f} GB)")
PY
}

build_queue() {
  local count="${1:-500}"
  local diff="${2:-EASY}"
  echo "[QUEUE] Fetching up to $count unsolved free $diff algorithm problems..."
  python - "$count" "$diff" << 'PY'
import asyncio, json, sys
import leetcode_mcp

count, diff = int(sys.argv[1]), sys.argv[2]
res = asyncio.run(leetcode_mcp.build_problem_queue(count=count, difficulty=diff, category="algorithms"))
print(json.dumps(res, indent=2))
PY
}

show_status() {
  if [ ! -f "$DIR/problem_queue.json" ]; then
    echo "No problem_queue.json found. Run: ./startup.sh queue 500 EASY"
    return 0
  fi
  python - << 'PY'
import json
with open("problem_queue.json", encoding="utf-8") as f:
    q = json.load(f)
print(f"Completed: {len(q['completed'])} | Pending: {len(q['pending'])} | Failed: {len(q['failed'])}")
PY
}

requeue_failed() {
  if [ ! -f "$DIR/problem_queue.json" ]; then
    _die "[ERROR] problem_queue.json not found."
    return 1
  fi
  cp "$DIR/problem_queue.json" "$DIR/problem_queue.backup.json"
  python - << 'PY'
import json
p = "problem_queue.json"
with open(p, encoding="utf-8") as f:
    q = json.load(f)
q["pending"].extend(q["failed"])
q["failed"] = []
with open(p, "w", encoding="utf-8") as f:
    json.dump(q, f, indent=2)
print(f"Completed: {len(q['completed'])} | Pending: {len(q['pending'])} | Failed: {len(q['failed'])}")
PY
}

usage() {
  cat << 'EOF'
Active venv: .venv (activated automatically on every run)

Usage:
  source ./startup.sh                        # Setup .venv, install requirements.txt, and keep terminal inside (.venv)
  ./startup.sh https://xxxx.ngrok-free.app   # One-command run: verify tunnel, build queue if missing, start solver
  ./startup.sh solve [NGROK_URL]             # Start/resume automated solver (uses saved URL if omitted)
  ./startup.sh chat  [NGROK_URL]             # Launch interactive MCP chat terminal
  ./startup.sh queue [COUNT] [DIFFICULTY]    # Build algorithms-only queue (default: 500 EASY)
  ./startup.sh status                        # Show Completed / Pending / Failed counts
  ./startup.sh requeue                       # Back up queue and move Failed -> Pending
  ./startup.sh check [NGROK_URL]             # Verify ngrok tunnel and GPU VRAM status
  ./startup.sh install                       # Force re-install packages from requirements.txt
EOF
}

_main() {
  ensure_requirements_file
  ensure_venv_and_activate || return 1

  local cmd="${1:-}"
  if [ "$cmd" = "install" ]; then
    install_requirements 1 || return 1
    echo "[OK] Dependencies installed in .venv."
    return 0
  fi

  install_requirements 0 || return 1

  local env_rc=0
  ensure_env || env_rc=$?
  if [ "$env_rc" -eq 2 ]; then
    return 0
  fi

  case "$cmd" in
    http://*|https://*)
      [ -f "$DIR/kaggle_solver.py" ] || { _die "[ERROR] kaggle_solver.py not found in $DIR"; return 1; }
      require_cookies || return 1
      local url
      url="$(resolve_url "$cmd")" || return 1
      check_tunnel "$url" || return 1
      if [ ! -f "$DIR/problem_queue.json" ]; then
        build_queue 500 EASY || return 1
      fi
      python kaggle_solver.py "$url" 2>&1 | tee -a kaggle_solve.log
      ;;
    solve)
      [ -f "$DIR/kaggle_solver.py" ] || { _die "[ERROR] kaggle_solver.py not found in $DIR"; return 1; }
      require_cookies || return 1
      local url
      url="$(resolve_url "${2:-}")" || return 1
      check_tunnel "$url" || return 1
      python kaggle_solver.py "$url" 2>&1 | tee -a kaggle_solve.log
      ;;
    chat)
      require_cookies || return 1
      local url
      url="$(resolve_url "${2:-}")" || return 1
      check_tunnel "$url" || return 1
      python mcp_chat.py "$url"
      ;;
    queue)
      require_cookies || return 1
      build_queue "${2:-500}" "${3:-EASY}"
      ;;
    status)
      show_status
      ;;
    requeue)
      requeue_failed
      ;;
    check)
      local url
      url="$(resolve_url "${2:-}")" || return 1
      check_tunnel "$url"
      ;;
    -h|--help|"")
      if [ "$_is_sourced" -eq 1 ]; then
        echo "[OK] .venv is now active in this terminal ($(which python))."
      fi
      usage
      ;;
    *)
      _die "[ERROR] Unknown command: $cmd"
      usage
      return 1
      ;;
  esac
}

_main "$@"
