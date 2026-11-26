"""
analyzer.py — Score recent jobs against the user profile via the Claude Code CLI.

Scores unscored jobs by asking Claude (via the local `claude` CLI in --print
mode, using the user's logged-in subscription) to rate each 0-10 for relevance
in batches, and builds the weekly digest from the top-N jobs first seen in the
last N days.
"""

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
from datetime import datetime, timedelta

import httpx

import digest_config as cfg
from database import get_connection, fetch_unscored_jobs, upsert_relevance_scores

logger = logging.getLogger(__name__)


def fetch_recent_jobs(window_days: int = cfg.DIGEST_WINDOW_DAYS) -> list[dict]:
    """Pull jobs first seen (created_at) within the last `window_days`, with their scores."""
    cutoff = (datetime.utcnow() - timedelta(days=window_days)).strftime("%Y-%m-%d %H:%M:%S")
    conn = get_connection()
    try:
        rows = conn.execute(
            """SELECT id, title, organization, location, url, description,
                      source, grade, deadline, salary, date_posted, created_at,
                      relevance_score, relevance_reason
               FROM jobs
               WHERE created_at >= ? AND duplicate_of IS NULL
               ORDER BY created_at DESC""",
            (cutoff,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


CLAUDE_CLI = os.environ.get("CLAUDE_CLI", shutil.which("claude") or "/home/moltbot/.local/bin/claude")
CLAUDE_MODEL = os.environ.get("CLAUDE_SCORE_MODEL", "haiku")
CLAUDE_TIMEOUT = int(os.environ.get("CLAUDE_SCORE_TIMEOUT", "600"))
BATCH_SIZE = int(os.environ.get("CLAUDE_BATCH_SIZE", "150"))
# Optional OpenAI-compatible chat endpoint used instead of the claude CLI, e.g. the
# local model server on s1max: SCORER_URL=http://127.0.0.1:8080/v1
# SCORER_MODEL=qwen3.8-flash-next. The profile then never leaves the host.
SCORER_URL = os.environ.get("SCORER_URL", "").rstrip("/")
SCORER_MODEL = os.environ.get("SCORER_MODEL", "")
# Description excerpt per job: long enough to get past the org blurb into the duties.
DESC_CHARS = 1500

SCORER_SYSTEM_PROMPT = (
    "You are a JSON-only job-scoring service. The user message contains a "
    "candidate profile and a list of jobs. For each job, output an integer "
    "score 0-10 for fit and a one-sentence reason (<=20 words). Reply ONLY "
    "with the requested JSON object — no prose, no markdown fences, no "
    "explanations outside the JSON."
)


def _build_batch_prompt(profile: str, jobs: list[dict]) -> str:
    lines = [
        "Score each job 0-10 for fit to the user profile below. Higher = better fit.",
        "",
        "USER PROFILE:",
        profile.strip(),
        "",
        "Reply with EXACTLY this JSON shape, no other text:",
        '{"items":[{"id":<int>,"score":<int 0-10>,"reason":"<=20 words"}, ...]}',
        "",
        "JOBS (id|title|organization|location|grade|source|description excerpt):",
    ]
    for j in jobs:
        desc = (j.get("description") or "").strip()
        desc = " ".join(desc.split())[:DESC_CHARS].replace("|", "/")
        title = (j.get("title") or "").replace("|", "/")
        org = (j.get("organization") or "").replace("|", "/")
        loc = (j.get("location") or "").replace("|", "/")
        grade = (j.get("grade") or "").replace("|", "/")
        src = (j.get("source") or "").replace("|", "/")
        lines.append(f"{j['id']}|{title}|{org}|{loc}|{grade}|{src}|{desc}")
    return "\n".join(lines)


def _strip_fences(s: str) -> str:
    s = s.strip()
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*", "", s)
        s = re.sub(r"\s*```\s*$", "", s)
    return s.strip()


def _parse_batch_response(raw: str) -> dict[int, dict]:
    """Parse Claude's JSON reply into {id: {score, reason}}."""
    text = _strip_fences(raw)
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.DOTALL)
        if not m:
            return {}
        try:
            data = json.loads(m.group(0))
        except json.JSONDecodeError:
            return {}
    out: dict[int, dict] = {}
    for item in data.get("items", []) or []:
        try:
            jid = int(item.get("id"))
            score = max(0, min(10, int(item.get("score", 0))))
        except (TypeError, ValueError):
            continue
        reason = str(item.get("reason", "")).strip()[:200]
        out[jid] = {"score": score, "reason": reason}
    return out


def _run_claude_batch(profile: str, jobs: list[dict]) -> dict[int, dict]:
    if not jobs:
        return {}
    prompt = _build_batch_prompt(profile, jobs)
    if SCORER_URL:
        return _run_openai_batch(prompt, len(jobs))
    cmd = [
        CLAUDE_CLI,
        "-p",
        "--model", CLAUDE_MODEL,
        "--output-format", "json",
        "--system-prompt", SCORER_SYSTEM_PROMPT,
        "--disable-slash-commands",
        "--disallowedTools",
        "Bash", "Edit", "Read", "Write", "Glob", "Grep",
        "Task", "WebFetch", "WebSearch", "TodoWrite", "NotebookEdit",
    ]
    try:
        proc = subprocess.run(
            cmd,
            input=prompt,
            capture_output=True,
            text=True,
            timeout=CLAUDE_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        logger.warning(f"claude batch scorer timed out after {CLAUDE_TIMEOUT}s")
        return {}
    if proc.returncode != 0:
        logger.warning(f"claude CLI exited {proc.returncode}: {proc.stderr[:300]}")
        return {}
    try:
        envelope = json.loads(proc.stdout)
    except json.JSONDecodeError:
        logger.warning(f"claude CLI returned non-JSON envelope: {proc.stdout[:300]}")
        return {}
    if envelope.get("is_error"):
        logger.warning(f"claude CLI reported error: {envelope.get('result', '')[:300]}")
        return {}
    raw_result = envelope.get("result", "")
    parsed = _parse_batch_response(raw_result)
    usage = envelope.get("usage", {})
    logger.info(
        f"claude batch: scored {len(parsed)}/{len(jobs)} "
        f"(in_tok={usage.get('input_tokens')}, out_tok={usage.get('output_tokens')}, "
        f"cache_create={usage.get('cache_creation_input_tokens')}, "
        f"cache_read={usage.get('cache_read_input_tokens')}, "
        f"cost_usd={envelope.get('total_cost_usd')})"
    )
    return parsed


def _run_openai_batch(prompt: str, n_jobs: int) -> dict[int, dict]:
    """Score one batch through the OpenAI-compatible SCORER_URL."""
    try:
        resp = httpx.post(
            f"{SCORER_URL}/chat/completions",
            json={
                "model": SCORER_MODEL,
                "messages": [
                    {"role": "system", "content": SCORER_SYSTEM_PROMPT},
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0,
            },
            timeout=CLAUDE_TIMEOUT,
        )
        resp.raise_for_status()
        reply = resp.json()["choices"][0]["message"]["content"] or ""
    except (httpx.HTTPError, KeyError, IndexError, ValueError) as e:
        logger.warning(f"scorer {SCORER_URL} failed: {e}")
        return {}
    # Reasoning models may prefix their answer with a <think> block
    reply = re.sub(r"<think>.*?</think>", "", reply, flags=re.DOTALL)
    parsed = _parse_batch_response(reply)
    logger.info(f"scorer {SCORER_MODEL}: scored {len(parsed)}/{n_jobs}")
    return parsed


async def score_jobs_via_claude(jobs: list[dict], profile: str) -> dict[int, dict]:
    """Batch-score jobs by calling the local `claude` CLI off-thread."""
    results: dict[int, dict] = {}
    for i in range(0, len(jobs), BATCH_SIZE):
        chunk = jobs[i : i + BATCH_SIZE]
        batch_result = await asyncio.to_thread(_run_claude_batch, profile, chunk)
        results.update(batch_result)
    if results:
        upsert_relevance_scores(results)
    return results


async def score_unscored_jobs(limit: int = 2000) -> dict:
    """Score every job in the DB that has no relevance score yet."""
    jobs = fetch_unscored_jobs(limit=limit)
    if not jobs:
        return {"requested": 0, "scored": 0}
    logger.info(f"Scoring {len(jobs)} unscored jobs via claude CLI...")
    results = await score_jobs_via_claude(jobs, cfg.USER_PROFILE)
    return {"requested": len(jobs), "scored": len(results)}


async def build_digest(
    window_days: int = cfg.DIGEST_WINDOW_DAYS,
    top_n: int = cfg.DIGEST_TOP_N,
    min_score: int = cfg.DIGEST_MIN_SCORE,
) -> dict:
    """
    Return the best-scoring jobs first seen in the last `window_days`.

    Jobs are normally scored right after each scrape; anything still unscored
    is scored here first, so stored scores are reused instead of re-scoring the
    whole window.

    Returns:
        {
          "window_days": int,
          "total_recent": int,
          "scored": int,
          "top": [ { ...job, score, reason }, ... ]   # length <= top_n
        }
    """
    await score_unscored_jobs()
    jobs = fetch_recent_jobs(window_days)
    scored = [
        {**j, "score": j["relevance_score"], "reason": j["relevance_reason"]}
        for j in jobs
        if j["relevance_score"] is not None
    ]
    scored.sort(key=lambda j: j["score"], reverse=True)
    top = [j for j in scored if j["score"] >= min_score][:top_n]

    logger.info(
        f"Digest: {len(jobs)} new in {window_days}d, {len(scored)} scored, "
        f"{len(top)} >= {min_score} (top score: {scored[0]['score'] if scored else 0})"
    )
    return {
        "window_days": window_days,
        "total_recent": len(jobs),
        "scored": len(scored),
        "top": top,
    }


def format_digest_message(digest: dict) -> str:
    """Render a digest dict as a plain-text nostr DM (Hermes voice — terse)."""
    top = digest.get("top", [])
    total = digest.get("total_recent", 0)
    window = digest.get("window_days", 7)

    if not top:
        return (
            f"weekly job digest. {total} new in last {window}d. "
            "nothing scored above threshold. profile may be too narrow."
        )

    lines = [
        f"weekly job digest. {total} new in {window}d. top {len(top)}:",
        "",
    ]
    for j in top:
        title = j.get("title", "(untitled)")
        org = j.get("organization") or j.get("source", "?")
        loc = j.get("location") or "—"
        score = j.get("score", 0)
        reason = j.get("reason", "")
        url = j.get("url", "")
        lines.append(f"[{score}/10] {title} — {org} ({loc})")
        if reason:
            lines.append(f"  {reason}")
        if url:
            lines.append(f"  {url}")
        lines.append("")
    return "\n".join(lines).rstrip()
