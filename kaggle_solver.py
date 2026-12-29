import asyncio
import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from dotenv import load_dotenv
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env", override=True)

OLLAMA_URL = (sys.argv[1] if len(sys.argv) > 1 else os.getenv("OLLAMA_URL", "")).rstrip("/")
MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5-coder:14b")
DELAY_SECONDS = int(os.getenv("DELAY_SECONDS", "15"))
QUEUE_FILE = BASE_DIR / "problem_queue.json"

if not OLLAMA_URL:
    sys.exit("Usage: python kaggle_solver.py https://xxxx.ngrok-free.app (or set OLLAMA_URL in .env)")

NGROK_HEADERS = {
    "Content-Type": "application/json",
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36",
    "ngrok-skip-browser-warning": "true",
}


def ask_ollama(messages: list[dict]) -> str:
    payload = json.dumps({
        "model": MODEL,
        "messages": messages,
        "stream": True,
        "keep_alive": -1,
        "options": {"temperature": 0.1, "num_predict": 2048},
    }).encode("utf-8")

    for attempt in range(1, 5):
        req = urllib.request.Request(f"{OLLAMA_URL}/api/chat", data=payload, headers=NGROK_HEADERS)
        try:
            chunks = []
            with urllib.request.urlopen(req, timeout=180) as r:
                for raw_line in r:
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line:
                        continue
                    data = json.loads(line)
                    msg = data.get("message") or {}
                    if msg.get("content"):
                        chunks.append(msg["content"])
                    if data.get("done"):
                        break
            return "".join(chunks)
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="replace")[:200]
            if e.code in (429, 502, 503, 504, 524) and attempt < 4:
                print(
                    f"[{time.strftime('%H:%M:%S')}] [OLLAMA RETRY {attempt}/4] HTTP {e.code} — waiting 10s...",
                    flush=True,
                )
                time.sleep(10)
                continue
            raise RuntimeError(f"Ollama HTTP {e.code}: {body}") from e
        except (TimeoutError, urllib.error.URLError, OSError) as e:
            if attempt < 4:
                print(
                    f"[{time.strftime('%H:%M:%S')}] [OLLAMA RETRY {attempt}/4] {e} — waiting 10s...",
                    flush=True,
                )
                time.sleep(10)
                continue
            raise


def extract_code(text: str) -> str:
    m = re.search(r"```(?:python3?|py)?\s*\n(.*?)```", text, re.S)
    return m.group(1).strip() if m else text.strip()


def queue_counts() -> tuple[int, int, int]:
    if not QUEUE_FILE.exists():
        return 0, 0, 0
    q = json.loads(QUEUE_FILE.read_text(encoding="utf-8"))
    return len(q["completed"]), len(q["pending"]), len(q["failed"])


def is_accepted(verdict: str) -> bool:
    try:
        return json.loads(verdict).get("status") == "Accepted"
    except Exception:
        return '"status": "Accepted"' in verdict


def is_rate_limited(verdict: str) -> bool:
    low = verdict.lower()
    return any(tok in low for tok in ("http 403", "http 429", "403 forbidden", "too soon", "rate limit"))


async def main() -> None:
    params = StdioServerParameters(
        command=sys.executable,
        args=[str(BASE_DIR / "leetcode_mcp.py")],
        env=os.environ.copy(),
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            print(f"[{time.strftime('%H:%M:%S')}] Connected to MCP + {MODEL} @ {OLLAMA_URL}", flush=True)

            while True:
                c, p, f = queue_counts()
                if p == 0:
                    print(
                        f"[{time.strftime('%H:%M:%S')}] ALL DONE! Completed: {c} | Pending: {p} | Failed: {f}",
                        flush=True,
                    )
                    break

                raw = ""
                for net_try in range(1, 6):
                    nxt_res = await session.call_tool("get_next_problem", {"language": "python3"})
                    raw = "\n".join(getattr(x, "text", str(x)) for x in nxt_res.content)
                    if not raw.startswith("Error executing tool"):
                        break
                    print(
                        f"[{time.strftime('%H:%M:%S')}] [NET RETRY {net_try}/5] {raw[:140]} — waiting 15s...",
                        flush=True,
                    )
                    time.sleep(15)

                try:
                    data = json.loads(raw)
                except Exception:
                    print(f"[{time.strftime('%H:%M:%S')}] Stopping — unreadable response: {raw[:200]}", flush=True)
                    break

                if data.get("done"):
                    print(f"[{time.strftime('%H:%M:%S')}] {data.get('message')}", flush=True)
                    break

                slug = data.get("slug")
                if not slug:
                    print(f"[{time.strftime('%H:%M:%S')}] Missing slug in response: {raw[:200]}", flush=True)
                    break

                if not data.get("starter_code"):
                    await session.call_tool("mark_problem_status", {"title_slug": slug, "status": "failed"})
                    c, p, f = queue_counts()
                    print(
                        f"[{time.strftime('%H:%M:%S')}] [SKIP] {slug} | No python3 starter code (SQL/Shell) | Pending: {p}",
                        flush=True,
                    )
                    continue

                print(f"[{time.strftime('%H:%M:%S')}] Solving {slug}...", flush=True)
                messages = [
                    {
                        "role": "system",
                        "content": (
                            "You are an expert competitive programmer. Return ONLY valid Python 3 code "
                            "matching the exact class/method signature in the starter code inside a single "
                            "```python block. No explanations."
                        ),
                    },
                    {"role": "user", "content": raw},
                ]

                accepted = False
                last_verdict = ""
                try:
                    for attempt in (1, 2):
                        reply = ask_ollama(messages)
                        code = extract_code(reply)

                        for rl_try in range(1, 4):
                            sub_res = await session.call_tool(
                                "submit_solution",
                                {"title_slug": slug, "language": "python3", "code": code},
                            )
                            last_verdict = "\n".join(getattr(x, "text", str(x)) for x in sub_res.content)
                            if is_rate_limited(last_verdict):
                                wait = 45 * rl_try
                                print(
                                    f"[{time.strftime('%H:%M:%S')}] [RATE LIMIT {rl_try}/3] {slug} — sleeping {wait}s...\n  VERDICT: {last_verdict[:220]}\n  CODE: {repr(code[:120])}",
                                    flush=True,
                                )
                                time.sleep(wait)
                                continue
                            break

                        if is_accepted(last_verdict):
                            accepted = True
                            break
                        if is_rate_limited(last_verdict):
                            break

                        messages.append({"role": "assistant", "content": reply})
                        messages.append({
                            "role": "user",
                            "content": (
                                f"Submission failed:\n{last_verdict}\n"
                                "Fix the bug and return ONLY the corrected ```python code block."
                            ),
                        })
                        time.sleep(DELAY_SECONDS + random.uniform(3, 8))
                except Exception as e:
                    last_verdict = str(e)
                    print(f"[{time.strftime('%H:%M:%S')}] [ERROR] {slug}: {e}", flush=True)

                if not accepted:
                    await session.call_tool("mark_problem_status", {"title_slug": slug, "status": "failed"})

                c, p, f = queue_counts()
                tag = "ACCEPTED" if accepted else "FAILED"
                reason = ""
                if not accepted:
                    try:
                        v = json.loads(last_verdict)
                        reason = f" | {v.get('status') or v.get('error', '')}"
                    except Exception:
                        reason = f" | {last_verdict.splitlines()[0][:80] if last_verdict else 'unknown'}"
                print(
                    f"[{time.strftime('%H:%M:%S')}] [{tag}] {slug} | Completed: {c} | Pending: {p} | Failed: {f}{reason}",
                    flush=True,
                )
                time.sleep(DELAY_SECONDS + random.uniform(3, 8))


if __name__ == "__main__":
    asyncio.run(main())
