"""
database.py — SQLite storage for scraped jobs.

Uses a simple single-table design. Jobs are uniquely identified by their URL
to avoid duplicates across scrape runs.
"""

import logging
import re
import sqlite3
import os
from datetime import datetime
from typing import Optional

DB_PATH = os.environ.get("DB_PATH", os.path.join(os.path.dirname(__file__), "jobs.db"))

logger = logging.getLogger(__name__)


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db():
    """Create tables if they don't exist."""
    conn = get_connection()
    try:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS jobs (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                title       TEXT NOT NULL,
                organization TEXT NOT NULL DEFAULT '',
                location    TEXT NOT NULL DEFAULT '',
                url         TEXT NOT NULL UNIQUE,
                description TEXT NOT NULL DEFAULT '',
                source      TEXT NOT NULL,
                date_posted TEXT,
                category    TEXT DEFAULT '',
                grade       TEXT DEFAULT '',
                deadline    TEXT DEFAULT '',
                salary      TEXT DEFAULT '',
                created_at  TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at  TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE INDEX IF NOT EXISTS idx_jobs_source ON jobs(source);
            CREATE INDEX IF NOT EXISTS idx_jobs_date ON jobs(date_posted DESC);
        """)
        # Migrate existing databases that predate the salary column
        try:
            conn.execute("ALTER TABLE jobs ADD COLUMN salary TEXT DEFAULT ''")
            conn.commit()
        except sqlite3.OperationalError:
            pass  # Column already exists

        # Relevance scoring columns (claude-driven). Idempotent.
        for ddl in (
            "ALTER TABLE jobs ADD COLUMN relevance_score INTEGER",
            "ALTER TABLE jobs ADD COLUMN relevance_reason TEXT DEFAULT ''",
            "ALTER TABLE jobs ADD COLUMN relevance_scored_at TEXT",
            # Set by mark_duplicates(): id of the row this job duplicates.
            "ALTER TABLE jobs ADD COLUMN duplicate_of INTEGER",
        ):
            try:
                conn.execute(ddl)
            except sqlite3.OperationalError:
                pass
        conn.commit()
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_jobs_relevance ON jobs(relevance_score DESC)"
        )
        conn.commit()

        conn.executescript("""
            CREATE TABLE IF NOT EXISTS scrape_log (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                source     TEXT NOT NULL,
                job_count  INTEGER NOT NULL DEFAULT 0,
                status     TEXT NOT NULL DEFAULT 'success',
                message    TEXT DEFAULT '',
                scraped_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
        """)
    finally:
        conn.close()


def upsert_jobs(jobs: list[dict]) -> int:
    """
    Insert or update jobs. Returns count of successfully processed rows
    (includes both new inserts and updates to existing jobs).
    Uses URL as the unique key to avoid duplicates.
    """
    conn = get_connection()
    count = 0
    try:
        for job in jobs:
            try:
                conn.execute("""
                    INSERT INTO jobs (title, organization, location, url, description,
                                      source, date_posted, category, grade, deadline, salary)
                    VALUES (:title, :organization, :location, :url, :description,
                            :source, :date_posted, :category, :grade, :deadline, :salary)
                    ON CONFLICT(url) DO UPDATE SET
                        title = excluded.title,
                        organization = excluded.organization,
                        location = excluded.location,
                        description = excluded.description,
                        date_posted = excluded.date_posted,
                        category = excluded.category,
                        grade = excluded.grade,
                        deadline = excluded.deadline,
                        salary = excluded.salary,
                        updated_at = datetime('now')
                """, {
                    "title": job.get("title", ""),
                    "organization": job.get("organization", ""),
                    "location": job.get("location", ""),
                    "url": job.get("url", ""),
                    "description": job.get("description", ""),
                    "source": job.get("source", ""),
                    "date_posted": job.get("date_posted", ""),
                    "category": job.get("category", ""),
                    "grade": job.get("grade", ""),
                    "deadline": job.get("deadline", ""),
                    "salary": job.get("salary", ""),
                })
                count += 1
            except sqlite3.Error as e:
                import logging
                logging.getLogger(__name__).warning(
                    f"Failed to upsert job {job.get('url', '?')!r}: {e}"
                )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return count


def log_scrape(source: str, job_count: int, status: str = "success", message: str = ""):
    conn = get_connection()
    conn.execute(
        "INSERT INTO scrape_log (source, job_count, status, message) VALUES (?, ?, ?, ?)",
        (source, job_count, status, message)
    )
    conn.commit()
    conn.close()


def search_jobs(
    query: str = "",
    source: str = "",
    location: str = "",
    grade: str = "",
    page: int = 1,
    per_page: int = 20,
    sort: str = "newest",
    min_score: int = 0,
) -> dict:
    """
    Full-text search across title, organization, description, location.
    Returns { jobs: [...], total: int, page: int, per_page: int, sort: str }.

    sort: "newest" (default) — date_posted DESC, created_at DESC
          "relevance"        — relevance_score DESC NULLS LAST, then date_posted DESC
    """
    conn = get_connection()

    where_clauses = ["duplicate_of IS NULL"]
    params = []

    if query:
        where_clauses.append(
            "(title LIKE ? OR organization LIKE ? OR description LIKE ? OR location LIKE ?)"
        )
        like = f"%{query}%"
        params.extend([like, like, like, like])

    if source:
        where_clauses.append("source = ?")
        params.append(source)

    if location:
        where_clauses.append("location LIKE ?")
        params.append(f"%{location}%")

    if grade:
        where_clauses.append("grade LIKE ?")
        params.append(f"%{grade}%")

    if min_score > 0:
        where_clauses.append("COALESCE(relevance_score, -1) >= ?")
        params.append(min_score)

    where_sql = " AND ".join(where_clauses)

    if sort == "relevance":
        order_sql = (
            "ORDER BY (relevance_score IS NULL), relevance_score DESC, "
            "date_posted DESC, created_at DESC"
        )
    else:
        order_sql = "ORDER BY date_posted DESC, created_at DESC"

    # Count total
    total = conn.execute(
        f"SELECT COUNT(*) as cnt FROM jobs WHERE {where_sql}", params
    ).fetchone()["cnt"]

    # Fetch page
    offset = (page - 1) * per_page
    rows = conn.execute(
        f"""SELECT * FROM jobs WHERE {where_sql}
            {order_sql}
            LIMIT ? OFFSET ?""",
        params + [per_page, offset]
    ).fetchall()

    conn.close()

    return {
        "jobs": [dict(r) for r in rows],
        "total": total,
        "page": page,
        "per_page": per_page,
        "sort": sort,
    }


def upsert_relevance_scores(scores: dict) -> int:
    """
    Persist relevance scores into the jobs table.
    `scores` is a mapping of job_id -> {"score": int, "reason": str}.
    Returns count of rows updated.
    """
    if not scores:
        return 0
    conn = get_connection()
    count = 0
    try:
        for jid, payload in scores.items():
            score = payload.get("score")
            if score is None:
                continue
            reason = (payload.get("reason") or "")[:500]
            conn.execute(
                """UPDATE jobs
                   SET relevance_score = ?,
                       relevance_reason = ?,
                       relevance_scored_at = datetime('now')
                   WHERE id = ?""",
                (int(score), reason, int(jid)),
            )
            count += 1
        conn.commit()
    finally:
        conn.close()
    return count


def fetch_unscored_jobs(limit: int = 2000) -> list[dict]:
    """Return jobs that have not been scored yet, newest first."""
    conn = get_connection()
    try:
        rows = conn.execute(
            """SELECT id, title, organization, location, grade, source, description, url
               FROM jobs
               WHERE relevance_score IS NULL AND duplicate_of IS NULL
               ORDER BY date_posted DESC, created_at DESC
               LIMIT ?""",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def _words(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


# A parenthesized title suffix that is only a grade, e.g. "(AD6)", "(P-3)", after _words().
# Unparenthesized ", P3" is not enough: UNjobs uses it for posts that also omit the city.
_GRADE_SUFFIX = re.compile(r"^(ad|ast|sc|fg|p|g|d|no) ?[0-9a-d]{1,2}$")


def _same_post(a: dict, b: dict) -> bool:
    """
    Titles match if the shorter is a word-prefix of the longer (UNjobs appends
    ", City, Country" to titles). A leftover suffix must be a grade or contain
    one of the shorter row's locations, so "Officer" in Addis Ababa doesn't swallow
    "Officer, Niamey, Niger". The grade case only counts in parentheses: "(AD6)".
    """
    short, long_ = sorted((a, b), key=lambda r: len(r["_title"]))
    if not (long_["_title"] + " ").startswith(short["_title"] + " "):
        return False
    rest = long_["_title"][len(short["_title"]):]
    if not rest.strip():
        return True
    if long_["title"].rstrip().endswith(")") and _GRADE_SUFFIX.match(rest.strip()):
        return True
    places = [_words(p) for p in re.split(r"[,|]", short["location"]) if _words(p)]
    return not places or any(f" {p} " in f" {rest} " for p in places)


def mark_duplicates(source_priority: list[str]) -> int:
    """
    Flag the same post scraped from different sources. Same organization
    (acronym before " - ") and matching title (see _same_post) = duplicate; the
    row from the source earliest in `source_priority` is kept, the others get
    duplicate_of = kept id and are hidden from search, scoring and the digest.
    A kept row hides at most one row per other source, so a generic title
    can't absorb several different posts.

    Recomputed from scratch on every run, so a hidden row comes back if the row
    it duplicated is cleaned up. Returns the number of rows flagged.
    """
    rank = {src: i for i, src in enumerate(source_priority)}
    conn = get_connection()
    try:
        rows = [dict(r) for r in conn.execute(
            "SELECT id, source, title, organization, location FROM jobs"
        )]
        rows.sort(key=lambda r: (rank.get(r["source"], len(rank)), r["id"]))

        kept_by_org: dict[str, list[dict]] = {}
        absorbed = set()  # (kept id, source) pairs already used
        dupes = []
        for r in rows:
            r["_title"] = _words(r["title"])
            org = _words(r["organization"].split(" - ")[0])
            match = next(
                (k for k in kept_by_org.get(org, [])
                 if k["source"] != r["source"] and (k["id"], r["source"]) not in absorbed
                 and _same_post(r, k)),
                None,
            ) if org and r["_title"] else None
            if match:
                absorbed.add((match["id"], r["source"]))
                dupes.append((match["id"], r["id"]))
            else:
                kept_by_org.setdefault(org, []).append(r)

        conn.execute("UPDATE jobs SET duplicate_of = NULL WHERE duplicate_of IS NOT NULL")
        conn.executemany("UPDATE jobs SET duplicate_of = ? WHERE id = ?", dupes)
        conn.commit()
        logger.info(f"Marked {len(dupes)} cross-source duplicates")
        return len(dupes)
    finally:
        conn.close()


# A post with no deadline that no scrape has seen for this long is treated as
# closed. Covers sources that don't prune unseen posts (UNjobs) and runs whose
# prune was skipped because the listing was incomplete.
STALE_DAYS = 30


def prune_unseen_jobs(source: str, run_started: str) -> int:
    """Delete `source` rows not upserted since `run_started` (UTC 'YYYY-MM-DD HH:MM:SS').

    Call only after a run that returned the source's complete listing: every
    open post was upserted, which sets updated_at, so older rows have closed.
    """
    conn = get_connection()
    try:
        cur = conn.execute(
            "DELETE FROM jobs WHERE source = ? AND updated_at < ?", (source, run_started)
        )
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def cleanup_expired_jobs() -> int:
    """Delete jobs whose deadline has passed, and deadline-less jobs unseen for
    STALE_DAYS. Returns count of deleted rows."""
    import logging
    import re
    logger = logging.getLogger(__name__)

    conn = get_connection()
    try:
        stale = conn.execute(
            "DELETE FROM jobs WHERE deadline = '' AND updated_at < datetime('now', ?)",
            (f"-{STALE_DAYS} days",),
        ).rowcount
        conn.commit()
        if stale:
            logger.info(f"Cleaned up {stale} jobs with no deadline unseen for {STALE_DAYS} days")

        rows = conn.execute(
            "SELECT id, deadline FROM jobs WHERE deadline <> ''"
        ).fetchall()

        today = datetime.now().date()
        expired_ids = []

        for row in rows:
            parsed = _parse_deadline(row["deadline"])
            if parsed and parsed < today:
                expired_ids.append(row["id"])

        if expired_ids:
            placeholders = ",".join("?" for _ in expired_ids)
            conn.execute(f"DELETE FROM jobs WHERE id IN ({placeholders})", expired_ids)
            conn.commit()
            logger.info(f"Cleaned up {len(expired_ids)} expired jobs")

        return stale + len(expired_ids)
    finally:
        conn.close()


def _parse_deadline(deadline: str):
    """Parse deadline string to a date object. Returns None if unparseable."""
    from datetime import date

    # NATO format: "09-Apr-2026, 12:59:00 AM"
    for fmt in ("%d-%b-%Y, %I:%M:%S %p", "%d-%b-%Y"):
        try:
            return datetime.strptime(deadline.strip(), fmt).date()
        except ValueError:
            continue

    # ISO format: "2026-03-11"
    try:
        return datetime.strptime(deadline.strip(), "%Y-%m-%d").date()
    except ValueError:
        pass

    return None


def get_job(job_id: int) -> dict | None:
    """Fetch a single job by primary key."""
    conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def get_stats() -> dict:
    """Return per-source counts and last scrape times."""
    conn = get_connection()

    source_counts = conn.execute(
        "SELECT source, COUNT(*) as count FROM jobs WHERE duplicate_of IS NULL GROUP BY source"
    ).fetchall()

    last_scrapes = conn.execute(
        """SELECT source, MAX(scraped_at) as last_scraped, status
           FROM scrape_log GROUP BY source"""
    ).fetchall()

    locations = conn.execute(
        "SELECT DISTINCT location FROM jobs WHERE location != '' ORDER BY location"
    ).fetchall()

    grades = conn.execute(
        "SELECT DISTINCT grade FROM jobs WHERE grade != '' ORDER BY grade"
    ).fetchall()

    conn.close()

    return {
        "sources": {r["source"]: r["count"] for r in source_counts},
        "last_scrapes": {r["source"]: {"at": r["last_scraped"], "status": r["status"]} for r in last_scrapes},
        "total_jobs": sum(r["count"] for r in source_counts),
        "locations": [r["location"] for r in locations],
        "grades": [r["grade"] for r in grades],
    }
