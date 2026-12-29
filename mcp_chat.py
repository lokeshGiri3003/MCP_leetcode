import asyncio
import json
import os
import re
import sys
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

if not OLLAMA_URL:
    sys.exit("Usage: python3 mcp_chat.py https://xxxx.ngrok-free.app (or set OLLAMA_URL in .env)")

SYSTEM_PROMPT = (
    "You are a LeetCode assistant connected to local MCP tools. "
    "Use the provided tools whenever the user asks to check their profile, "
    "inspect/build/modify the problem queue, search problems, or run/submit code. "
    "After receiving tool output, summarize the result clearly and concisely."
)


def extract_fallback_tool_calls(content: str, valid_names: set[str]) -> list[dict]:
    text = (content or "").strip()
    if not text:
        return []
    fenced = re.search(r"```(?:json)?\s*\n?(.*?)```", text, re.S)
    candidate = fenced.group(1).strip() if fenced else text
    try:
        obj = json.loads(candidate)
    except Exception:
        return []
    items = obj if isinstance(obj, list) else [obj]
    calls = []
    for item in items:
        if isinstance(item, dict) and item.get("name") in valid_names:
            calls.append({
                "function": {
                    "name": item["name"],
                    "arguments": item.get("arguments", {}),
                }
            })
    return calls


def ask_ollama(messages: list[dict], tools: list[dict]) -> dict:
    payload = json.dumps({
        "model": MODEL,
        "messages": messages,
        "tools": tools,
        "stream": True,
        "keep_alive": -1,
        "options": {"temperature": 0.1},
    }).encode("utf-8")
    req = urllib.request.Request(
        f"{OLLAMA_URL}/api/chat",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36",
            "ngrok-skip-browser-warning": "true",
        },
    )
    content_parts = []
    tool_calls = []
    with urllib.request.urlopen(req, timeout=180) as r:
        for raw_line in r:
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            data = json.loads(line)
            msg = data.get("message", {})
            if msg.get("content"):
                content_parts.append(msg["content"])
            if msg.get("tool_calls"):
                tool_calls.extend(msg["tool_calls"])
            if data.get("done"):
                break
    return {"role": "assistant", "content": "".join(content_parts), "tool_calls": tool_calls}


async def main() -> None:
    params = StdioServerParameters(
        command=sys.executable,
        args=[str(BASE_DIR / "leetcode_mcp.py")],
        env=os.environ.copy(),
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            mcp_tools = (await session.list_tools()).tools
            valid_names = {t.name for t in mcp_tools}
            ollama_tools = [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description or "",
                        "parameters": t.inputSchema or {"type": "object", "properties": {}},
                    },
                }
                for t in mcp_tools
            ]

            print(f"Connected to leetcode_mcp.py ({len(mcp_tools)} tools) + {MODEL}")
            print("Commands: /tools | /clear | /exit")

            messages = [{"role": "system", "content": SYSTEM_PROMPT}]

            while True:
                try:
                    user_text = (await asyncio.to_thread(input, "\nYou > ")).strip()
                except (EOFError, KeyboardInterrupt):
                    print("\nBye.")
                    break

                if not user_text:
                    continue
                if user_text in ("/exit", "/quit"):
                    break
                if user_text == "/clear":
                    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
                    print("Chat history cleared.")
                    continue
                if user_text == "/tools":
                    for t in mcp_tools:
                        print(f"  - {t.name}: {(t.description or '').splitlines()[0]}")
                    continue

                messages.append({"role": "user", "content": user_text})

                for _ in range(8):
                    try:
                        reply = await asyncio.to_thread(ask_ollama, messages, ollama_tools)
                    except urllib.error.HTTPError as e:
                        print(f"[HTTP {e.code}] {e.read().decode(errors='replace')[:250]}")
                        break
                    except Exception as e:
                        print(f"[ERROR] {e}")
                        break

                    tool_calls = reply.get("tool_calls") or extract_fallback_tool_calls(
                        reply.get("content", ""), valid_names
                    )
                    assistant_msg = {"role": "assistant", "content": reply.get("content", "")}
                    if tool_calls:
                        assistant_msg["tool_calls"] = tool_calls
                    messages.append(assistant_msg)

                    if not tool_calls:
                        print(f"\nAI > {reply.get('content', '').strip()}")
                        break

                    for tc in tool_calls:
                        fn = tc.get("function", {})
                        name = fn.get("name")
                        args = fn.get("arguments", {})
                        if isinstance(args, str):
                            args = json.loads(args) if args.strip() else {}
                        print(f"  [TOOL] {name}({json.dumps(args)})")
                        try:
                            res = await session.call_tool(name, args)
                            out = "\n".join(getattr(x, "text", str(x)) for x in res.content)
                        except Exception as e:
                            out = f"Tool error: {e}"
                        preview = out.replace("\n", " ")[:180]
                        print(f"  [RESULT] {preview}{'...' if len(out) > 180 else ''}")
                        messages.append({"role": "tool", "content": out})


if __name__ == "__main__":
    asyncio.run(main())
