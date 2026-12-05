import asyncio, json, os, re, sys, time, urllib.error, urllib.request
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

KAGGLE_URL = (sys.argv[1] if len(sys.argv) > 1 else os.environ.get("KAGGLE_OLLAMA_URL", "")).rstrip("/")
MODEL = os.environ.get("OLLAMA_MODEL", "qwen2.5-coder:14b")
DELAY_SECONDS = 3

if not KAGGLE_URL:
    sys.exit("Usage: python3 kaggle_solver.py https://xxxx.trycloudflare.com")

def ask_kaggle(messages):
    payload = json.dumps({
        "model": MODEL,
        "messages": messages,
        "stream": True,
        "keep_alive": -1,
        "options": {"temperature": 0.1, "num_predict": 2048},
    }).encode()
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36",
    }
    for attempt in range(1, 5):
        req = urllib.request.Request(f"{KAGGLE_URL}/api/chat", data=payload, headers=headers)
        try:
            chunks = []
            with urllib.request.urlopen(req, timeout=120) as r:
                for raw_line in r:
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line:
                        continue
                    data = json.loads(line)
                    if "message" in data and "content" in data["message"]:
                        chunks.append(data["message"]["content"])
                    if data.get("done"):
                        break
            return "".join(chunks)
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="replace")[:200]
            if e.code in (502, 503, 504, 524) and attempt < 4:
                print(f"[{time.strftime('%H:%M:%S')}] [RETRY {attempt}/4] HTTP {e.code} — waiting 10s...", flush=True)
                time.sleep(10)
                continue
            raise RuntimeError(f"HTTP {e.code}: {body}") from e
        except (TimeoutError, urllib.error.URLError, OSError) as e:
            if attempt < 4:
                print(f"[{time.strftime('%H:%M:%S')}] [RETRY {attempt}/4] {e} — waiting 10s...", flush=True)
                time.sleep(10)
                continue
            raise

def extract_code(text):
    m = re.search(r"```(?:python3?|py)?\s*\n(.*?)```", text, re.S)
    return m.group(1).strip() if m else text.strip()

def map_args(schema_props, values):
    out = {}
    for key in schema_props:
        kl = key.lower()
        if "slug" in kl and "slug" in values:
            out[key] = values["slug"]
        elif "lang" in kl and "lang" in values:
            out[key] = values["lang"]
        elif "code" in kl and "code" in values:
            out[key] = values["code"]
        elif "status" in kl and "status" in values:
            out[key] = values["status"]
    return out

def queue_counts():
    q = json.load(open("problem_queue.json"))
    return len(q["completed"]), len(q["pending"]), len(q["failed"])

async def main():
    params = StdioServerParameters(
        command=sys.executable,
        args=["leetcode_mcp.py"],
        env=os.environ.copy(),
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = {t.name: t.inputSchema.get("properties", {}) for t in (await session.list_tools()).tools}

            while True:
                c, p, f = queue_counts()
                if p == 0:
                    print(f"[{time.strftime('%H:%M:%S')}] ALL DONE! Completed: {c} | Pending: {p} | Failed: {f}", flush=True)
                    break

                nxt_args = map_args(tools["get_next_problem"], {"lang": "python3"})
                nxt_res = await session.call_tool("get_next_problem", nxt_args)
                raw = "\n".join(getattr(x, "text", str(x)) for x in nxt_res.content)
                slug = None
                try:
                    data = json.loads(raw)
                    slug = data.get("title_slug") or data.get("slug") or data.get("titleSlug")
                except Exception:
                    m = re.search(r'"(?:title_?slug|slug)"\s*:\s*"([^"]+)"', raw, re.I)
                    slug = m.group(1) if m else None

                if not slug:
                    print(f"[{time.strftime('%H:%M:%S')}] Queue empty or unreadable response: {raw[:200]}", flush=True)
                    break

                messages = [
                    {"role": "system", "content": "You are an expert competitive programmer. Return ONLY valid Python 3 code matching the exact class/method signature in the starter code inside a single ```python block. No explanations."},
                    {"role": "user", "content": raw},
                ]

                accepted = False
                try:
                    for attempt in (1, 2):
                        reply = ask_kaggle(messages)
                        code = extract_code(reply)
                        sub_args = map_args(tools["submit_solution"], {"slug": slug, "lang": "python3", "code": code})
                        sub_res = await session.call_tool("submit_solution", sub_args)
                        last_verdict = "\n".join(getattr(x, "text", str(x)) for x in sub_res.content)

                        if "Accepted" in last_verdict:
                            accepted = True
                            break
                        messages.append({"role": "assistant", "content": reply})
                        messages.append({"role": "user", "content": f"Submission failed:\n{last_verdict}\nFix the bug and return ONLY the corrected ```python code block."})
                        time.sleep(DELAY_SECONDS)
                except Exception as e:
                    print(f"[{time.strftime('%H:%M:%S')}] [ERROR] {slug}: {e} — marking failed and continuing...", flush=True)

                if not accepted:
                    mark_args = map_args(tools["mark_problem_status"], {"slug": slug, "status": "failed"})
                    await session.call_tool("mark_problem_status", mark_args)

                c, p, f = queue_counts()
                tag = "ACCEPTED" if accepted else "FAILED"
                print(f"[{time.strftime('%H:%M:%S')}] [{tag}] {slug} | Completed: {c} | Pending: {p} | Failed: {f}", flush=True)
                time.sleep(DELAY_SECONDS)

asyncio.run(main())
