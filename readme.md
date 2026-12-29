# LeetCode MCP Automation (`leetcode-mcp`)

A local **Model Context Protocol (MCP)** server and automation suite for LeetCode, powered by a remote **Ollama** LLM (`qwen2.5-coder:14b`) running on free **Kaggle GPUs** and exposed over **ngrok**.

It runs identically on **Linux** and **Windows (via WSL2)** through a single `startup.sh` launcher.

---

## Features

- **11-Tool Local MCP Server (`leetcode_mcp.py`):** Wraps LeetCode's GraphQL and authenticated submission endpoints over `stdio` using `FastMCP` (`mcp<2`) and `curl_cffi` (Chrome TLS/HTTP2 impersonation).
- **Automated Batch Solver (`kaggle_solver.py`):** Pulls unsolved, free **algorithms-only** problems from `problem_queue.json` (skipping SQL/Shell problems), streams Python 3 solutions from Kaggle Ollama, submits them to LeetCode, retries once with judge feedback on failure, and handles rate limits with backoff + jitter.
- **Interactive MCP Chat (`mcp_chat.py`):** Chat with `qwen2.5-coder:14b` directly in your terminal with all 11 MCP tools attached (includes a fallback JSON tool-call parser).
- **One-Command Launcher (`startup.sh`):** Automatically creates `.venv`, activates it, installs `requirements.txt`, scaffolds `.env`, verifies your ngrok tunnel and GPU VRAM, builds a queue if missing, and starts solving.

---

## Project Structure

```text
leetcode-mcp/
├── startup.sh            # One-command setup, queue builder, chat, and solver launcher
├── leetcode_mcp.py       # Local stdio MCP server (11 LeetCode & queue tools)
├── kaggle_solver.py      # Automated batch solver with streaming & 403/429 backoff
├── mcp_chat.py           # Interactive CLI chat connected to all MCP tools
├── requirements.txt      # Pinned Python dependencies (mcp<2, httpx, python-dotenv, curl_cffi)
├── .gitignore            # Excludes .env, .venv/, logs, and local queue state
├── .env                  # Local LeetCode cookies & saved ngrok URL (auto-created, gitignored)
└── problem_queue.json    # Persistent queue state: pending / completed / failed (gitignored)
```

---

## Prerequisites

- **LeetCode account** with a **verified email address** (unverified accounts receive `HTTP 404` on `/submit/`).
- **Kaggle account** (phone-verified for **GPU T4 x2** or **GPU P100** and **Internet** access).
- **ngrok account** (free tier) for your personal authtoken from [dashboard.ngrok.com](https://dashboard.ngrok.com/get-started/your-authtoken).
- **Linux** (Ubuntu/Debian/Arch/etc.) **or Windows 10/11 with WSL2 (Ubuntu)**.

---

## 1. Local Setup

### Option A: Windows (via WSL2 — Recommended)

Running inside **WSL2 (Ubuntu)** avoids Windows Python `stdio` quirks, PowerShell `python3` alias issues, and console encoding errors, while letting you use the exact same `startup.sh` workflow as Linux.

#### Step 1: Install WSL2 and Ubuntu
1. Open **PowerShell as Administrator** (`Win + X` → **Terminal (Admin)**).
2. Install WSL2 with Ubuntu:
   ```powershell
   wsl --install -d Ubuntu
   ```
3. **Restart your PC** if prompted.
4. Open **Ubuntu** from the Start Menu and create your Linux username and password when prompted.

#### Step 2: Install System Dependencies in Ubuntu (WSL)
Inside your Ubuntu WSL terminal, run:
```bash
sudo apt update && sudo apt install -y git python3 python3-venv python3-pip
```

#### Step 3: Clone the Repository Inside Your WSL Home Directory
> **Important:** Always clone into your Linux home directory (`~/leetcode-mcp`), **not** under `/mnt/c/...`. Storing files on the Windows filesystem (`/mnt/c/`) causes slow virtual-environment I/O and permission/line-ending issues.

```bash
cd ~
git clone https://github.com/<YOUR_USERNAME>/<YOUR_REPO_NAME>.git leetcode-mcp
cd leetcode-mcp
chmod +x startup.sh
```

*(If you copied files from Windows and see `\r` line-ending errors when running `startup.sh`, strip CRLF endings once with `sed -i 's/\r$//' startup.sh`.)*

---

### Option B: Native Linux

```bash
sudo apt update && sudo apt install -y git python3 python3-venv python3-pip

cd ~
git clone https://github.com/<YOUR_USERNAME>/<YOUR_REPO_NAME>.git leetcode-mcp
cd leetcode-mcp
chmod +x startup.sh
```

---

## 2. Initialize `.venv` and Configure `.env`

Run `startup.sh` once to create `.venv`, install `requirements.txt`, and generate a `.env` template:

```bash
./startup.sh status
```
*(To keep your current terminal prompt inside `(.venv)`, run `source ./startup.sh` instead.)*

### Get Your LeetCode Session Cookies
1. Log in to [leetcode.com](https://leetcode.com) in your browser and confirm your email is verified at `https://leetcode.com/profile/account/`.
2. Open any problem page (e.g., `https://leetcode.com/problems/two-sum/`).
3. Open Developer Tools (`F12`):
   - **Chrome / Edge / Opera:** `Application → Cookies → https://leetcode.com`
   - **Firefox:** `Storage → Cookies → https://leetcode.com`
4. Filter for **`LEETCODE_SESSION`** (starts with `eyJ...`, several hundred characters) and copy the **full** value from the bottom preview box.
5. Filter for **`csrftoken`** (~32–64 characters) and copy its **full** value.
6. Paste both into `.env` with **no quotes and no trailing spaces**:

```env
LEETCODE_SESSION=paste_full_leetcode_session_here
LEETCODE_CSRF_TOKEN=paste_full_csrftoken_here
OLLAMA_URL=
OLLAMA_MODEL=qwen2.5-coder:14b
DELAY_SECONDS=15
```

*(Optional: If Cloudflare ever challenges `/submit/`, you can also add `LEETCODE_CF_CLEARANCE=paste_cf_clearance_here` to `.env`.)*

### Verify Your LeetCode Authentication
```bash
.venv/bin/python -c 'import os, httpx; from dotenv import load_dotenv; load_dotenv(".env", override=True); s, c = os.getenv("LEETCODE_SESSION",""), os.getenv("LEETCODE_CSRF_TOKEN",""); r = httpx.post("https://leetcode.com/graphql", json={"query":"{ userStatus { isSignedIn username isVerified } }"}, headers={"Cookie":f"LEETCODE_SESSION={s}; csrftoken={c}","x-csrftoken":c,"Referer":"https://leetcode.com"}, timeout=15); print(r.text)'
```
Confirm the output shows `"isSignedIn":true` and `"isVerified":true`.

> **Tip:** Do not export `LEETCODE_SESSION` or `LEETCODE_CSRF_TOKEN` in `~/.bashrc` or `~/.zshrc`—keep `.env` as the single source of truth so stale shell variables never override it.

---

## 3. Start Ollama + ngrok on Kaggle

1. Create a new Kaggle notebook.
2. Open **Add-ons → Secrets**, click **Add Secret**, set the label to `NGROK_AUTHTOKEN`, paste your raw token from [dashboard.ngrok.com](https://dashboard.ngrok.com/get-started/your-authtoken), and **toggle it On** for the notebook.
3. In the right-hand **Session options** panel, set:
   - **Accelerator:** `GPU T4 x2` (or `GPU P100`)
   - **Internet:** `On`
4. Paste and run this cell:

```python
import json, os, subprocess, time, urllib.request
from kaggle_secrets import UserSecretsClient

MODEL = "qwen2.5-coder:14b"
NGROK_TOKEN = UserSecretsClient().get_secret("NGROK_AUTHTOKEN")
if not NGROK_TOKEN:
    raise ValueError("Add NGROK_AUTHTOKEN in Kaggle Add-ons -> Secrets and attach it.")

# 1. Install zstd, Ollama, and official ngrok v3 binary
subprocess.run(["apt-get", "update", "-qq"], check=True)
subprocess.run(["apt-get", "install", "-y", "-qq", "zstd"], check=True)
subprocess.run("curl -fsSL https://ollama.com/install.sh | sh", shell=True, check=True)
subprocess.run(
    "curl -fsSL https://bin.equinox.io/c/bNyj1mQVY4c/ngrok-v3-stable-linux-amd64.tgz "
    "| tar -xz -C /usr/local/bin",
    shell=True,
    check=True,
)
subprocess.run(["ngrok", "config", "add-authtoken", NGROK_TOKEN], check=True)

# 2. Start Ollama bound to 0.0.0.0:11434 with permanent VRAM keep-alive
subprocess.run(["pkill", "-f", "ollama serve"], stderr=subprocess.DEVNULL)
time.sleep(2)

env = os.environ.copy()
env["OLLAMA_HOST"] = "0.0.0.0:11434"
env["OLLAMA_ORIGINS"] = "*"
env["OLLAMA_KEEP_ALIVE"] = "-1"

def start_ollama():
    return subprocess.Popen(
        ["ollama", "serve"],
        env=env,
        stdout=open("/tmp/ollama.log", "w"),
        stderr=subprocess.STDOUT,
    )

ollama_proc = start_ollama()
for _ in range(25):
    try:
        if urllib.request.urlopen("http://localhost:11434/api/tags", timeout=3).status == 200:
            print("Ollama is up!", flush=True)
            break
    except Exception:
        time.sleep(1)

# 3. Pull model and warm it up into GPU VRAM once
subprocess.run(["ollama", "pull", MODEL], check=True)
warmup_req = urllib.request.Request(
    "http://localhost:11434/api/generate",
    data=json.dumps({"model": MODEL, "prompt": "return 1", "stream": False}).encode(),
    headers={"Content-Type": "application/json"},
)
urllib.request.urlopen(warmup_req, timeout=240).read()
print(f"{MODEL} warmed up in VRAM!", flush=True)

# 4. Start ngrok tunnel rewriting Host header to localhost:11434
def start_ngrok():
    subprocess.run(["pkill", "-f", "ngrok http"], stderr=subprocess.DEVNULL)
    time.sleep(1)
    proc = subprocess.Popen(
        ["ngrok", "http", "11434", "--host-header=localhost:11434", "--log=stdout"],
        stdout=open("/tmp/ngrok.log", "w"),
        stderr=subprocess.STDOUT,
    )
    public_url = None
    for _ in range(25):
        time.sleep(1)
        try:
            data = json.loads(urllib.request.urlopen("http://127.0.0.1:4040/api/tunnels", timeout=3).read())
            for t in data.get("tunnels", []):
                if t.get("public_url", "").startswith("https://"):
                    public_url = t["public_url"]
                    break
            if public_url:
                break
        except Exception:
            pass
    print("NGROK_OLLAMA_URL =", public_url, flush=True)
    return proc, public_url

ngrok_proc, url = start_ngrok()

# 5. Keep-alive loop (11.5h max before Kaggle's 12h cap)
start_ts = time.time()
while time.time() - start_ts < int(11.5 * 3600):
    time.sleep(60)
    if ollama_proc.poll() is not None:
        print("[WARN] Ollama stopped — restarting...", flush=True)
        ollama_proc = start_ollama()
    if ngrok_proc.poll() is not None:
        print("[WARN] ngrok stopped — restarting...", flush=True)
        ngrok_proc, url = start_ngrok()
    mins = int((time.time() - start_ts) // 60)
    print(f"[ALIVE] {mins}m elapsed | URL: {url}", flush=True)
```

Wait until the cell prints `NGROK_OLLAMA_URL = https://xxxx.ngrok-free.app` (or `.ngrok-free.dev`) and `[ALIVE]`.

---

## 4. Usage (`startup.sh`)

Pass your ngrok URL once to launch the full workflow in **one command**:

```bash
./startup.sh https://xxxx.ngrok-free.app
```

That single command saves the URL into `.env`, verifies `qwen2.5-coder:14b` is warm in GPU VRAM, builds a 500-problem **algorithms-only** queue if `problem_queue.json` does not exist yet, and begins solving while logging to `kaggle_solve.log`.

### All `startup.sh` Commands

| Command | Description |
| :--- | :--- |
| `./startup.sh https://xxxx.ngrok-free.app` | One-command run: verify tunnel, build queue if missing, and start solving |
| `./startup.sh solve [NGROK_URL]` | Start or resume the automated solver (uses saved `OLLAMA_URL` if omitted) |
| `./startup.sh chat [NGROK_URL]` | Launch interactive MCP chat terminal (`mcp_chat.py`) |
| `./startup.sh queue [COUNT] [DIFFICULTY]` | Build unsolved, free algorithms-only queue (default: `500 EASY`) |
| `./startup.sh status` | Show `Completed`, `Pending`, and `Failed` counts |
| `./startup.sh requeue` | Back up `problem_queue.json` and move `Failed` → `Pending` |
| `./startup.sh check [NGROK_URL]` | Test ngrok tunnel connectivity and GPU VRAM status |
| `./startup.sh install` | Force re-install packages from `requirements.txt` |
| `source ./startup.sh` | Set up `.venv`, install dependencies, and keep your shell prompt in `(.venv)` |

### Switching LeetCode Accounts
`problem_queue.json` is stored locally. Before replacing `.env` cookies with a different LeetCode account, archive the old queue:
```bash
mv problem_queue.json problem_queue_old_profile.json
./startup.sh queue 500 EASY
```

---

## Available MCP Tools (`leetcode_mcp.py`)

| Category | Tool | Description |
| :--- | :--- | :--- |
| **Queue** | `build_problem_queue` | Fetches unsolved, free problems (`category="algorithms"` by default) into `problem_queue.json` |
| | `get_next_problem` | Returns the next pending problem statement and starter code |
| | `mark_problem_status` | Marks a queued slug as `completed` or `failed` |
| | `get_queue_status` | Returns counts of `pending`, `completed`, and `failed` problems |
| | `requeue_failed` | Moves all `failed` slugs back into `pending` |
| **Authenticated** | `run_test_cases` | Runs code against sample or custom test cases on LeetCode |
| | `submit_solution` | Submits code, polls for the verdict, and auto-marks `Accepted` problems as `completed` |
| **Read-Only** | `get_daily_problem` | Fetches today's LeetCode Daily Coding Challenge |
| | `get_problem` | Fetches a specific problem by URL slug (e.g., `two-sum`) |
| | `search_problems` | Searches problems by keyword, difficulty, and category |
| | `get_user_profile` | Fetches a user's solved counts and recent accepted submissions |

---

## Troubleshooting

| Symptom | Cause | Fix |
| :--- | :--- | :--- |
| `MCPError: Connection closed` | `mcp` 2.x installed instead of 1.x | Run `./startup.sh install` (ensures `mcp>=1.26.0,<2.0.0`). |
| `HTTP 403` from ngrok URL | Ollama rejecting external `Host` header | Ensure Kaggle launches ngrok with `--host-header=localhost:11434` and `OLLAMA_ORIGINS="*"`. |
| `HTTP 403` on LeetCode `/submit/` | Cloudflare bot/TLS check, rate limiting, or stale shell exports | Remove any old `LEETCODE_SESSION` exports from `~/.bashrc`/`~/.zshrc`, ensure `curl_cffi` is installed, increase `DELAY_SECONDS` in `.env`, or add `LEETCODE_CF_CLEARANCE` from browser DevTools. |
| `HTTP 404` on LeetCode `/submit/` | LeetCode account email is not verified or session is logged out | Verify email at `https://leetcode.com/profile/account/` and refresh `.env` cookies. |
| `Could not resolve host` on `.ngrok-free.dev` | Local/ISP DNS failing to resolve ngrok domains | Switch Linux/WSL DNS to `8.8.8.8` / `1.1.1.1` (or verify with `dig +short <host> @8.8.8.8`). |
| `startup.sh: bad interpreter` in WSL | Windows CRLF line endings | Run `sed -i 's/\r$//' startup.sh` inside WSL. |