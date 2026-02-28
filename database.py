"""
database.py — SQLite storage for scraped jobs.

Uses a simple single-table design. Jobs are uniquely identified by their URL
to avoid duplicates across scrape runs.
"""

import sqlite3
import os
from datetime import datetime
from typing import Optional

DB_PATH = os.environ.get("DB_PATH", os.path.join(os.path.dirname(__file__), "jobs.db"))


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
) -> dict:
    """
    Full-text search across title, organization, description, location.
    Returns { jobs: [...], total: int, page: int, per_page: int }.
    """
    conn = get_connection()

    where_clauses = []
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

    where_sql = " AND ".join(where_clauses) if where_clauses else "1=1"

    # Count total
    total = conn.execute(
        f"SELECT COUNT(*) as cnt FROM jobs WHERE {where_sql}", params
    ).fetchone()["cnt"]

    # Fetch page
    offset = (page - 1) * per_page
    rows = conn.execute(
        f"""SELECT * FROM jobs WHERE {where_sql}
            ORDER BY date_posted DESC, created_at DESC
            LIMIT ? OFFSET ?""",
        params + [per_page, offset]
    ).fetchall()

    conn.close()

    return {
        "jobs": [dict(r) for r in rows],
        "total": total,
        "page": page,
        "per_page": per_page,
    }


def cleanup_expired_jobs() -> int:
    """Delete jobs whose deadline has passed. Returns count of deleted rows."""
    import logging
    import re
    logger = logging.getLogger(__name__)

    conn = get_connection()
    try:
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

        return len(expired_ids)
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

    # JobsIO format: "11.03.2026"
    try:
        return datetime.strptime(deadline.strip(), "%d.%m.%Y").date()
    except ValueError:
        pass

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
        "SELECT source, COUNT(*) as count FROM jobs GROUP BY source"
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
