import asyncio
import html
import json
import os
import re
from pathlib import Path
from typing import Optional

import httpx
from curl_cffi.requests import AsyncSession
from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env", override=True)

mcp = FastMCP("leetcode")

LEETCODE_GQL = "https://leetcode.com/graphql"
QUEUE_FILE = BASE_DIR / "problem_queue.json"


def _clean_html(raw: Optional[str]) -> str:
    if not raw:
        return ""
    text = re.sub(r"<[^>]+>", "", raw)
    return html.unescape(text).strip()


def _auth_headers(title_slug: str) -> dict:
    load_dotenv(BASE_DIR / ".env", override=True)
    session = os.getenv("LEETCODE_SESSION")
    csrf = os.getenv("LEETCODE_CSRF_TOKEN")
    if not session or not csrf:
        raise RuntimeError(
            "Missing LEETCODE_SESSION or LEETCODE_CSRF_TOKEN in .env or environment."
        )
    cf = os.getenv("LEETCODE_CF_CLEARANCE", "")
    cookie = f"LEETCODE_SESSION={session}; csrftoken={csrf}"
    if cf:
        cookie += f"; cf_clearance={cf}"
    return {
        "Content-Type": "application/json",
        "Accept": "*/*",
        "Origin": "https://leetcode.com",
        "Referer": f"https://leetcode.com/problems/{title_slug}/",
        "Cookie": cookie,
        "x-csrftoken": csrf,
    }


async def _gql_request(query: str, variables: dict | None = None) -> dict:
    load_dotenv(BASE_DIR / ".env", override=True)
    headers = {
        "Content-Type": "application/json",
        "Referer": "https://leetcode.com",
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36",
    }
    session = os.getenv("LEETCODE_SESSION")
    csrf = os.getenv("LEETCODE_CSRF_TOKEN")
    if session and csrf:
        headers["Cookie"] = f"LEETCODE_SESSION={session}; csrftoken={csrf}"
        headers["x-csrftoken"] = csrf

    async with httpx.AsyncClient(timeout=25.0) as client:
        resp = await client.post(
            LEETCODE_GQL,
            json={"query": query, "variables": variables or {}},
            headers=headers,
        )
        resp.raise_for_status()
        payload = resp.json()
        if "errors" in payload:
            raise RuntimeError(payload["errors"])
        return payload["data"]


async def _get_question_meta(title_slug: str) -> dict:
    query = """
    query questionMeta($titleSlug: String!) {
      question(titleSlug: $titleSlug) {
        questionId
        exampleTestcases
      }
    }
    """
    data = await _gql_request(query, {"titleSlug": title_slug})
    q = data.get("question")
    if not q:
        raise RuntimeError(f"Problem '{title_slug}' not found.")
    return q


async def _poll_check(
    client: httpx.AsyncClient, check_id: str, headers: dict, max_attempts: int = 25
) -> dict:
    url = f"https://leetcode.com/submissions/detail/{check_id}/check/"
    for _ in range(max_attempts):
        await asyncio.sleep(1.5)
        resp = await client.get(url, headers=headers)
        if resp.status_code >= 400:
            return {"state": "ERROR", "status_msg": f"HTTP {resp.status_code}", "error": resp.text[:250]}
        result = resp.json()
        if result.get("state") == "SUCCESS":
            return result
    return {"state": "TIMEOUT", "status_msg": "TIMEOUT", "error": "Timed out waiting for LeetCode judge."}


def _load_queue() -> dict:
    if not QUEUE_FILE.exists():
        return {"pending": [], "completed": [], "failed": []}
    return json.loads(QUEUE_FILE.read_text(encoding="utf-8"))


def _save_queue(queue: dict) -> None:
    QUEUE_FILE.write_text(json.dumps(queue, indent=2), encoding="utf-8")


@mcp.tool()
async def get_daily_problem(language: str = "python3") -> dict:
    """Fetch today's LeetCode Daily Coding Challenge with description and starter code."""
    query = """
    query questionOfToday {
      activeDailyCodingChallengeQuestion {
        date
        link
        question {
          questionFrontendId
          title
          titleSlug
          difficulty
          topicTags { name }
          content
          codeSnippets { langSlug code }
        }
      }
    }
    """
    data = await _gql_request(query)
    daily = data["activeDailyCodingChallengeQuestion"]
    q = daily["question"]
    snippet = next(
        (s["code"] for s in (q.get("codeSnippets") or []) if s["langSlug"] == language),
        None,
    )
    return {
        "date": daily["date"],
        "id": q["questionFrontendId"],
        "title": q["title"],
        "slug": q["titleSlug"],
        "difficulty": q["difficulty"],
        "url": f"https://leetcode.com{daily['link']}",
        "tags": [t["name"] for t in q["topicTags"]],
        "description": _clean_html(q["content"]),
        "starter_code": snippet,
    }


@mcp.tool()
async def get_problem(title_slug: str, language: str = "python3") -> dict:
    """Fetch a LeetCode problem by its URL slug (e.g., 'two-sum', 'lru-cache')."""
    query = """
    query questionData($titleSlug: String!) {
      question(titleSlug: $titleSlug) {
        questionFrontendId
        title
        titleSlug
        difficulty
        topicTags { name }
        content
        hints
        codeSnippets { langSlug code }
      }
    }
    """
    data = await _gql_request(query, {"titleSlug": title_slug})
    q = data.get("question")
    if not q:
        return {"error": f"Problem '{title_slug}' not found."}

    snippets = q.get("codeSnippets") or []
    snippet = next((s["code"] for s in snippets if s["langSlug"] == language), None)
    return {
        "id": q["questionFrontendId"],
        "title": q["title"],
        "slug": q["titleSlug"],
        "difficulty": q["difficulty"],
        "url": f"https://leetcode.com/problems/{q['titleSlug']}/",
        "tags": [t["name"] for t in q["topicTags"]],
        "hints": [_clean_html(h) for h in (q.get("hints") or [])],
        "description": _clean_html(q["content"]),
        "starter_code": snippet,
        "available_languages": [s["langSlug"] for s in snippets],
    }


@mcp.tool()
async def search_problems(
    keyword: str = "",
    difficulty: Optional[str] = None,
    category: str = "algorithms",
    limit: int = 10,
) -> dict:
    """Search LeetCode problems. difficulty: EASY, MEDIUM, HARD. category: algorithms, database, shell, or ''."""
    filters: dict = {}
    if keyword:
        filters["searchKeywords"] = keyword
    if difficulty:
        filters["difficulty"] = difficulty.upper()

    query = """
    query problemsetQuestionList($categorySlug: String, $limit: Int, $skip: Int, $filters: QuestionListFilterInput) {
      problemsetQuestionList: questionList(
        categorySlug: $categorySlug
        limit: $limit
        skip: $skip
        filters: $filters
      ) {
        total: totalNum
        questions: data {
          frontendQuestionId: questionFrontendId
          title
          titleSlug
          difficulty
          acRate
          paidOnly: isPaidOnly
          topicTags { name }
        }
      }
    }
    """
    data = await _gql_request(
        query,
        {"categorySlug": category, "limit": min(limit, 50), "skip": 0, "filters": filters},
    )
    return data["problemsetQuestionList"]


@mcp.tool()
async def get_user_profile(username: str, recent_limit: int = 5) -> dict:
    """Fetch a LeetCode user's solved problem counts and recent accepted submissions."""
    query = """
    query userProfile($username: String!, $limit: Int!) {
      matchedUser(username: $username) {
        username
        profile { ranking reputation }
        submitStatsGlobal {
          acSubmissionNum { difficulty count }
        }
      }
      recentAcSubmissionList(username: $username, limit: $limit) {
        title
        titleSlug
        timestamp
      }
    }
    """
    data = await _gql_request(query, {"username": username, "limit": recent_limit})
    if not data.get("matchedUser"):
        return {"error": f"User '{username}' not found."}
    return data


@mcp.tool()
async def run_test_cases(
    title_slug: str,
    code: str,
    language: str = "python3",
    custom_input: Optional[str] = None,
) -> dict:
    """Run code against LeetCode's example (or custom) test cases without submitting."""
    headers = _auth_headers(title_slug)
    meta = await _get_question_meta(title_slug)
    data_input = custom_input if custom_input is not None else meta["exampleTestcases"]

    payload = {
        "lang": language,
        "question_id": str(meta["questionId"]),
        "typed_code": code,
        "data_input": data_input,
    }

    async with AsyncSession(impersonate="chrome", timeout=30.0) as client:
        resp = await client.post(
            f"https://leetcode.com/problems/{title_slug}/interpret_solution/",
            json=payload,
            headers=headers,
        )
        if resp.status_code >= 400:
            return {"status": f"HTTP {resp.status_code}", "error": resp.text[:250]}
        interpret_id = resp.json()["interpret_id"]
        result = await _poll_check(client, interpret_id, headers)

    return {
        "status": result.get("status_msg"),
        "correct_answer": result.get("correct_answer"),
        "code_answer": result.get("code_answer"),
        "expected_code_answer": result.get("expected_code_answer"),
        "stdout": result.get("std_output_list"),
        "compile_error": result.get("full_compile_error"),
        "runtime_error": result.get("full_runtime_error"),
        "runtime": result.get("status_runtime"),
    }


@mcp.tool()
async def submit_solution(
    title_slug: str,
    code: str,
    language: str = "python3",
) -> dict:
    """Submit a solution to LeetCode, return the verdict, and auto-update the queue if Accepted."""
    headers = _auth_headers(title_slug)
    meta = await _get_question_meta(title_slug)

    payload = {
        "lang": language,
        "question_id": str(meta["questionId"]),
        "typed_code": code,
    }

    async with AsyncSession(impersonate="chrome", timeout=30.0) as client:
        resp = await client.post(
            f"https://leetcode.com/problems/{title_slug}/submit/",
            json=payload,
            headers=headers,
        )
        if resp.status_code >= 400:
            return {"status": f"HTTP {resp.status_code}", "error": resp.text[:250]}
        submission_id = str(resp.json()["submission_id"])
        result = await _poll_check(client, submission_id, headers)

    if result.get("status_msg") == "Accepted":
        queue = _load_queue()
        if title_slug in queue["pending"]:
            queue["pending"].remove(title_slug)
            if title_slug not in queue["completed"]:
                queue["completed"].append(title_slug)
            _save_queue(queue)

    return {
        "submission_id": submission_id,
        "status": result.get("status_msg"),
        "passed": f"{result.get('total_correct')}/{result.get('total_testcases')}",
        "runtime": result.get("status_runtime"),
        "runtime_percentile": result.get("runtime_percentile"),
        "memory": result.get("status_memory"),
        "memory_percentile": result.get("memory_percentile"),
        "last_testcase": result.get("last_testcase"),
        "expected_output": result.get("expected_output"),
        "code_output": result.get("code_output"),
        "compile_error": result.get("full_compile_error"),
        "runtime_error": result.get("full_runtime_error"),
    }


@mcp.tool()
async def build_problem_queue(
    count: int = 500,
    difficulty: str = "EASY",
    category: str = "algorithms",
) -> dict:
    """Fetch up to `count` unsolved, free LeetCode problems (algorithms only by default) and save to queue."""
    query = """
    query problemsetQuestionList($categorySlug: String, $limit: Int, $skip: Int, $filters: QuestionListFilterInput) {
      problemsetQuestionList: questionList(
        categorySlug: $categorySlug
        limit: $limit
        skip: $skip
        filters: $filters
      ) {
        questions: data {
          titleSlug
          paidOnly: isPaidOnly
          status
        }
      }
    }
    """
    target = min(max(count, 1), 1000)
    queue = _load_queue()
    already_tracked = (
        set(queue["pending"]) | set(queue["completed"]) | set(queue["failed"])
    )

    added = []
    skip = 0

    while len(added) < target:
        data = await _gql_request(
            query,
            {
                "categorySlug": category,
                "limit": 50,
                "skip": skip,
                "filters": {"difficulty": difficulty.upper()},
            },
        )
        batch = data["problemsetQuestionList"]["questions"]
        if not batch:
            break

        for q in batch:
            slug = q["titleSlug"]
            if (
                not q["paidOnly"]
                and q["status"] != "ac"
                and slug not in already_tracked
            ):
                queue["pending"].append(slug)
                already_tracked.add(slug)
                added.append(slug)
                if len(added) == target:
                    break

        skip += 50
        await asyncio.sleep(0.5)

    _save_queue(queue)
    return {
        "added": len(added),
        "category": category or "all",
        "total_pending": len(queue["pending"]),
        "total_completed": len(queue["completed"]),
        "total_failed": len(queue["failed"]),
        "queue_file": str(QUEUE_FILE),
    }


@mcp.tool()
async def get_next_problem(language: str = "python3") -> dict:
    """Return the next pending problem from the queue with full description and starter code."""
    queue = _load_queue()
    if not queue["pending"]:
        return {"done": True, "message": "Queue is empty. Run build_problem_queue first."}

    slug = queue["pending"][0]
    problem = await get_problem(slug, language=language)
    problem["remaining_in_queue"] = len(queue["pending"])
    return problem


@mcp.tool()
async def mark_problem_status(title_slug: str, status: str) -> dict:
    """Mark a queued problem as 'completed' or 'failed' so it is not repeated."""
    status = status.lower()
    if status not in ("completed", "failed"):
        return {"error": "status must be 'completed' or 'failed'."}

    queue = _load_queue()
    if title_slug in queue["pending"]:
        queue["pending"].remove(title_slug)
    if title_slug not in queue[status]:
        queue[status].append(title_slug)
    _save_queue(queue)

    return {
        "slug": title_slug,
        "marked": status,
        "remaining_pending": len(queue["pending"]),
        "total_completed": len(queue["completed"]),
        "total_failed": len(queue["failed"]),
    }


@mcp.tool()
async def get_queue_status() -> dict:
    """Check how many problems are pending, completed, and failed in the local queue."""
    queue = _load_queue()
    return {
        "pending": len(queue["pending"]),
        "completed": len(queue["completed"]),
        "failed": len(queue["failed"]),
        "next_5": queue["pending"][:5],
    }


@mcp.tool()
async def requeue_failed() -> dict:
    """Move all failed problems back into pending for another attempt."""
    queue = _load_queue()
    moved = len(queue["failed"])
    queue["pending"].extend(queue["failed"])
    queue["failed"] = []
    _save_queue(queue)
    return {
        "moved": moved,
        "pending": len(queue["pending"]),
        "completed": len(queue["completed"]),
        "failed": 0,
    }


if __name__ == "__main__":
    mcp.run(transport="stdio")
