# LeetCode MCP Automation (`leetcode-mcp`)

An MCP-based LeetCode automation suite that pairs a local Model Context Protocol (MCP) server (`leetcode_mcp.py`) with a remote Ollama LLM (`qwen2.5-coder:14b`) hosted on Kaggle GPU (T4 x2) via a Cloudflare Tunnel.

It supports two workflows:
- **Interactive Chat (`mcp_chat.py`):** Talk to the model in your terminal to inspect your LeetCode profile, search problems, and build or manage your problem queue.
- **Automated Batch Solver (`kaggle_solver.py`):** Pull problems from `problem_queue.json`, generate Python 3 solutions, submit them to LeetCode, retry on failures, and track `completed`, `pending`, and `failed` progress persistently.

---

## Project Structure

```text
leetcode-mcp/
├── leetcode_mcp.py       # Local MCP server (10 LeetCode & queue tools)
├── kaggle_solver.py      # Automated batch solver loop with streaming & retries
├── mcp_chat.py           # Interactive CLI chat connected to all MCP tools
├── problem_queue.json    # Persistent queue state (completed / pending / failed)
├── requirements.txt      # Python dependencies
└── .env                  # LeetCode session cookies (do not commit)
```

---

## Prerequisites

- **Python 3.10+** (tested on Python 3.12)
- **LeetCode account** (active browser session for `LEETCODE_SESSION` and `csrftoken`)
- **Kaggle account** (phone-verified for **GPU T4 x2** and **Internet** access)

---

## 1. Local Setup

### Linux / macOS
```bash
git clone <your-repo-url>
cd leetcode-mcp

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### Windows (PowerShell)
```powershell
git clone <your-repo-url>
cd leetcode-mcp

python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:PYTHONUTF8 = "1"
```
*(If PowerShell blocks script activation, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once.)*

> **Note on `mcp` version:** Pin `mcp>=2.3.0,<3.0.0` in `requirements.txt` for MCP SDK v2, or `mcp>=1.26.0,<2.0.0` if your server still uses v1 imports (`FastMCP`).

---

## 2. Configure LeetCode Session Cookies

1. Log in to [leetcode.com](https://leetcode.com) in your browser.
2. Open Developer Tools (`F12` or `Ctrl+Shift+I`):
   - **Firefox:** `Storage → Cookies → https://leetcode.com`
   - **Chrome / Edge / Opera:** `Application → Cookies → https://leetcode.com`
3. Copy the values of **`LEETCODE_SESSION`** and **`csrftoken`**.
4. Save them in a `.env` file in the project root:

```env
LEETCODE_SESSION=your_leetcode_session_value
LEETCODE_CSRF_TOKEN=your_csrftoken_value
```

Or export them directly in your shell:

```bash
# Linux / macOS
export LEETCODE_SESSION="your_leetcode_session_value"
export LEETCODE_CSRF_TOKEN="your_csrftoken_value"
```

```powershell
# Windows (PowerShell)
$env:LEETCODE_SESSION = "your_leetcode_session_value"
$env:LEETCODE_CSRF_TOKEN = "your_csrftoken_value"
```

> **Switching LeetCode profiles:** `problem_queue.json` is stored locally. Before switching cookies to a different account, archive the old queue so you start clean:
> ```bash
> mv problem_queue.json problem_queue_old_profile.json
> ```

---

## 3. Start Ollama on Kaggle (GPU T4 x2)

1. Open a new Kaggle notebook.
2. In the right-hand **Session options** panel, set:
   - **Accelerator:** `GPU T4 x2`
   - **Internet:** `On`
3. Paste and run the following cell:

```python
import os, re, subprocess, time, urllib.request

# 1. Install zstd, Ollama, and cloudflared
subprocess.run(["apt-get", "update", "-qq"], check=True)
subprocess.run(["apt-get", "install", "-y", "-qq", "zstd"], check=True)
subprocess.run("curl -fsSL [https://ollama.com/install.sh](https://ollama.com/install.sh) | sh", shell=True, check=True)
subprocess.run(
    "wget -q [https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64](https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64) "
    "-O /usr/local/bin/cloudflared && chmod +x /usr/local/bin/cloudflared",
    shell=True,
    check=True,
)

# 2. Start Ollama bound to 0.0.0.0:11434
subprocess.run(["pkill", "-f", "ollama serve"], stderr=subprocess.DEVNULL)
time.sleep(2)

env = os.environ.copy()
env["OLLAMA_HOST"] = "0.0.0.0:11434"
env["OLLAMA_KEEP_ALIVE"] = "-1"

ollama_proc = subprocess.Popen(
    ["ollama", "serve"],
    env=env,
    stdout=open("/tmp/ollama.log", "w"),
    stderr=subprocess.STDOUT,
)

for _ in range(20):
    try:
        if urllib.request.urlopen("http://localhost:11434/api/tags", timeout=3).status == 200:
            print("Ollama is up!", flush=True)
            break
    except Exception:
        time.sleep(1)

# 3. Pull qwen2.5-coder:14b and warm it up in GPU VRAM
subprocess.run(["ollama", "pull", "qwen2.5-coder:14b"], check=True)
warmup_req = urllib.request.Request(
    "http://localhost:11434/api/generate",
    data=b'{"model":"qwen2.5-coder:14b","prompt":"return 1","stream":false}',
    headers={"Content-Type": "application/json"},
)
urllib.request.urlopen(warmup_req, timeout=240).read()
print("Model warmed up in VRAM!", flush=True)

# 4. Start Cloudflare Tunnel
subprocess.run(["pkill", "-f", "cloudflared"], stderr=subprocess.DEVNULL)
time.sleep(1)

tunnel_proc = subprocess.Popen(
    ["cloudflared", "tunnel", "--url", "http://localhost:11434", "--no-autoupdate"],
    stdout=open("/tmp/cf.log", "w"),
    stderr=subprocess.STDOUT,
)

public_url = None
for _ in range(25):
    time.sleep(1)
    m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", open("/tmp/cf.log").read())
    if m:
        public_url = m.group(0)
        break

print("KAGGLE_OLLAMA_URL =", public_url, flush=True)

# 5. Keep session alive (up to 11.5h)
start_ts = time.time()
while time.time() - start_ts < int(11.5 * 3600):
    time.sleep(60)
    if ollama_proc.poll() is not None:
        ollama_proc = subprocess.Popen(["ollama", "serve"], env=env, stdout=open("/tmp/ollama.log", "a"), stderr=subprocess.STDOUT)
    if tunnel_proc.poll() is not None:
        tunnel_proc = subprocess.Popen(["cloudflared", "tunnel", "--url", "http://localhost:11434", "--no-autoupdate"], stdout=open("/tmp/cf.log", "a"), stderr=subprocess.STDOUT)
        for _ in range(20):
            time.sleep(1)
            m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", open("/tmp/cf.log").read())
            if m:
                public_url = m.group(0)
                break
    mins = int((time.time() - start_ts) // 60)
    print(f"[ALIVE] {mins}m elapsed | URL: {public_url}", flush=True)
```

4. Verify from your local machine that the tunnel is live and the model is loaded in GPU VRAM:

```bash
curl -s [https://YOUR-URL.trycloudflare.com/api/ps](https://YOUR-URL.trycloudflare.com/api/ps)
```
You should see `qwen2.5-coder:14b` listed with a non-zero `size_vram`.

---

## 4. Build a Queue or Chat with Tools (`mcp_chat.py`)

Launch the interactive CLI to talk to the model with all 10 MCP tools attached:

```bash
# Linux / macOS
python3 mcp_chat.py [https://YOUR-URL.trycloudflare.com](https://YOUR-URL.trycloudflare.com)

# Windows (PowerShell)
python mcp_chat.py [https://YOUR-URL.trycloudflare.com](https://YOUR-URL.trycloudflare.com)
```

### Built-in Chat Commands
- `/tools` — List all loaded MCP tools
- `/clear` — Reset conversation history
- `/exit` — Quit the chat

### Example Prompts
- `Check my LeetCode profile and current queue status.`
- `Build a problem queue of 100 easy problems skipping any I already solved.`
- `Search for dynamic programming medium problems.`

---

## 5. Run the Automated Solver (`kaggle_solver.py`)

Once `problem_queue.json` has items in `"pending"`, start the batch solver:

### Linux / macOS
```bash
python3 kaggle_solver.py [https://YOUR-URL.trycloudflare.com](https://YOUR-URL.trycloudflare.com) 2>&1 | tee -a kaggle_solve.log
```

### Windows (PowerShell)
```powershell
python kaggle_solver.py [https://YOUR-URL.trycloudflare.com](https://YOUR-URL.trycloudflare.com) *>&1 | Tee-Object -FilePath kaggle_solve.log -Append
```

### How It Works
- Pulls the next slug from `"pending"` via `get_next_problem`.
- Streams a Python 3 solution from `qwen2.5-coder:14b` and submits it via `submit_solution`.
- If the first attempt is not `Accepted`, sends the judge verdict back to the model for one retry.
- Moves accepted slugs to `"completed"` and unsuccessful slugs to `"failed"` in `problem_queue.json`.
- Safe to stop (`Ctrl+C`) and resume anytime—even across new Kaggle sessions with a new tunnel URL.

### Re-Queueing Failed Problems
After `"pending"` reaches `0`, you can back up your queue and move `"failed"` items back to `"pending"` for another pass:

```bash
cp problem_queue.json problem_queue.backup.json && \
python3 -c 'import json; p="problem_queue.json"; q=json.load(open(p)); q["pending"].extend(q["failed"]); q["failed"]=[]; json.dump(q, open(p,"w"), indent=2); print("Completed:", len(q["completed"]), "| Pending:", len(q["pending"]), "| Failed:", len(q["failed"]))'
```

---

## Available MCP Tools (`leetcode_mcp.py`)

| Category | Tool | Description |
| :--- | :--- | :--- |
| **Queue Management** | `build_problem_queue` | Populates `problem_queue.json` with a batch of LeetCode problems. |
| | `get_next_problem` | Fetches the next pending problem statement and starter code. |
| | `mark_problem_status` | Marks a problem slug as `completed` or `failed`. |
| | `get_queue_status` | Returns counts of `pending`, `completed`, and `failed` problems. |
| **Authenticated** | `run_test_cases` | Runs code against sample or custom test cases on LeetCode. |
| | `submit_solution` | Submits code for judging and auto-marks accepted problems as completed. |
| **Read-Only** | `get_daily_problem` | Retrieves LeetCode's daily challenge problem. |
| | `get_problem` | Fetches details and starter code for a specific problem slug. |
| | `search_problems` | Searches LeetCode problems by topic, difficulty, or keyword. |
| | `get_user_profile` | Fetches your LeetCode profile and submission statistics. |

---

## Troubleshooting

| Symptom | Cause | Fix |
| :--- | :--- | :--- |
| `HTTP 403` from `trycloudflare.com` | Ollama rejecting forwarded `Host` header or Cloudflare blocking default urllib `User-Agent`. | Ensure Kaggle starts Ollama with `OLLAMA_HOST=0.0.0.0:11434` and requests include a browser `User-Agent` header. |
| `HTTP 524` from `trycloudflare.com` | Cloudflare 100s timeout during cold model load or non-streaming generation. | Warm up the model on Kaggle before starting the tunnel and keep `"stream": True` in `kaggle_solver.py`. |
| `HTTP 403` on `leetcode.com/.../submit/` | LeetCode / Cloudflare rate-limiting rapid submissions or expired cookies. | Pause for a cooldown window, increase `DELAY_SECONDS` (12s+ with random jitter), and refresh `LEETCODE_SESSION` / `csrftoken` if needed. |
| `[Errno -2] Name or service not known` | Temporary local DNS blip. | Verify with `getent hosts leetcode.com`; `kaggle_solver.py` automatically retries transient network errors. |
| Database / Shell problems fail with `200 OK` | `kaggle_solver.py` submits `python3` by default, which SQL/Bash problems reject. | Exclude SQL/Shell slugs from `problem_queue.json` or update the solver to submit `mysql`/`bash` for those problems. |
