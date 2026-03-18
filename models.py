import sqlite3
import os
import json
from datetime import datetime, timezone

DB_PATH = os.path.join(os.path.abspath(os.path.dirname(__file__)), "instance", "siteupxr.db")


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = get_db()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            created_at TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS sites (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            url TEXT UNIQUE NOT NULL,
            check_interval INTEGER DEFAULT 30,
            diff_threshold REAL DEFAULT 5.0,
            is_active INTEGER DEFAULT 1,
            created_at TEXT DEFAULT (datetime('now')),
            updated_at TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS checks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            site_id INTEGER NOT NULL,
            status_code INTEGER,
            response_time_ms REAL,
            is_up INTEGER DEFAULT 0,
            ssl_valid INTEGER DEFAULT 1,
            ssl_expiry TEXT,
            screenshot_path TEXT,
            diff_percent REAL,
            diff_flagged INTEGER DEFAULT 0,
            error_message TEXT,
            headers_json TEXT,
            checked_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (site_id) REFERENCES sites(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS health_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            site_id INTEGER NOT NULL,
            event_type TEXT NOT NULL,
            message TEXT,
            resolved INTEGER DEFAULT 0,
            resolved_at TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (site_id) REFERENCES sites(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            site_id INTEGER,
            notification_type TEXT NOT NULL,
            message TEXT NOT NULL,
            sent INTEGER DEFAULT 0,
            created_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (site_id) REFERENCES sites(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_checks_site_id ON checks(site_id);
        CREATE INDEX IF NOT EXISTS idx_checks_checked_at ON checks(checked_at);
        CREATE INDEX IF NOT EXISTS idx_health_events_site_id ON health_events(site_id);
    """)
    conn.commit()
    conn.close()


# --- Site CRUD ---

def create_site(name, url, check_interval=30, diff_threshold=5.0):
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO sites (name, url, check_interval, diff_threshold) VALUES (?, ?, ?, ?)",
            (name, url, check_interval, diff_threshold)
        )
        conn.commit()
        return conn.execute("SELECT * FROM sites WHERE url = ?", (url,)).fetchone()
    except sqlite3.IntegrityError:
        return None
    finally:
        conn.close()


def get_all_sites(active_only=False):
    conn = get_db()
    if active_only:
        rows = conn.execute("SELECT * FROM sites WHERE is_active = 1 ORDER BY name").fetchall()
    else:
        rows = conn.execute("SELECT * FROM sites ORDER BY name").fetchall()
    conn.close()
    return rows


def get_site(site_id):
    conn = get_db()
    row = conn.execute("SELECT * FROM sites WHERE id = ?", (site_id,)).fetchone()
    conn.close()
    return row


def update_site(site_id, **kwargs):
    conn = get_db()
    allowed = {"name", "url", "check_interval", "diff_threshold", "is_active"}
    fields = {k: v for k, v in kwargs.items() if k in allowed}
    if not fields:
        conn.close()
        return
    fields["updated_at"] = datetime.now(timezone.utc).isoformat()
    set_clause = ", ".join(f"{k} = ?" for k in fields)
    values = list(fields.values()) + [site_id]
    conn.execute(f"UPDATE sites SET {set_clause} WHERE id = ?", values)
    conn.commit()
    conn.close()


def delete_site(site_id):
    conn = get_db()
    conn.execute("DELETE FROM sites WHERE id = ?", (site_id,))
    conn.commit()
    conn.close()


# --- Checks ---

def create_check(site_id, **kwargs):
    conn = get_db()
    cols = ["site_id"]
    vals = [site_id]
    allowed = {
        "status_code", "response_time_ms", "is_up", "ssl_valid", "ssl_expiry",
        "screenshot_path", "diff_percent", "diff_flagged", "error_message", "headers_json"
    }
    for k, v in kwargs.items():
        if k in allowed:
            cols.append(k)
            vals.append(v)
    placeholders = ", ".join("?" for _ in cols)
    col_names = ", ".join(cols)
    conn.execute(f"INSERT INTO checks ({col_names}) VALUES ({placeholders})", vals)
    conn.commit()
    conn.close()


def get_latest_check(site_id):
    conn = get_db()
    row = conn.execute(
        "SELECT * FROM checks WHERE site_id = ? ORDER BY checked_at DESC LIMIT 1",
        (site_id,)
    ).fetchone()
    conn.close()
    return row


def get_checks_for_site(site_id, limit=100):
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM checks WHERE site_id = ? ORDER BY checked_at DESC LIMIT ?",
        (site_id, limit)
    ).fetchall()
    conn.close()
    return rows


def get_uptime_history(site_id, hours=24):
    conn = get_db()
    rows = conn.execute(
        """SELECT is_up, checked_at FROM checks
           WHERE site_id = ? AND checked_at >= datetime('now', ?)
           ORDER BY checked_at ASC""",
        (site_id, f"-{hours} hours")
    ).fetchall()
    conn.close()
    return rows


def get_all_latest_checks():
    conn = get_db()
    rows = conn.execute("""
        SELECT c.*, s.name as site_name, s.url as site_url, s.diff_threshold
        FROM checks c
        INNER JOIN (
            SELECT site_id, MAX(checked_at) as max_checked
            FROM checks GROUP BY site_id
        ) latest ON c.site_id = latest.site_id AND c.checked_at = latest.max_checked
        INNER JOIN sites s ON c.site_id = s.id
        ORDER BY s.name
    """).fetchall()
    conn.close()
    return rows


# --- Health Events CRUD ---

def create_health_event(site_id, event_type, message):
    conn = get_db()
    conn.execute(
        "INSERT INTO health_events (site_id, event_type, message) VALUES (?, ?, ?)",
        (site_id, event_type, message)
    )
    conn.commit()
    conn.close()


def get_health_events(site_id=None, unresolved_only=False, limit=50):
    conn = get_db()
    query = """SELECT h.*, s.name as site_name, s.url as site_url
               FROM health_events h JOIN sites s ON h.site_id = s.id"""
    conditions = []
    params = []
    if site_id:
        conditions.append("h.site_id = ?")
        params.append(site_id)
    if unresolved_only:
        conditions.append("h.resolved = 0")
    if conditions:
        query += " WHERE " + " AND ".join(conditions)
    query += " ORDER BY h.created_at DESC LIMIT ?"
    params.append(limit)
    rows = conn.execute(query, params).fetchall()
    conn.close()
    return rows


def resolve_health_event(event_id):
    conn = get_db()
    conn.execute(
        "UPDATE health_events SET resolved = 1, resolved_at = datetime('now') WHERE id = ?",
        (event_id,)
    )
    conn.commit()
    conn.close()


def delete_health_event(event_id):
    conn = get_db()
    conn.execute("DELETE FROM health_events WHERE id = ?", (event_id,))
    conn.commit()
    conn.close()


# --- Notifications ---

def create_notification(site_id, notification_type, message):
    conn = get_db()
    conn.execute(
        "INSERT INTO notifications (site_id, notification_type, message) VALUES (?, ?, ?)",
        (site_id, notification_type, message)
    )
    conn.commit()
    conn.close()


def get_notifications(limit=50):
    conn = get_db()
    rows = conn.execute(
        """SELECT n.*, s.name as site_name FROM notifications n
           LEFT JOIN sites s ON n.site_id = s.id
           ORDER BY n.created_at DESC LIMIT ?""",
        (limit,)
    ).fetchall()
    conn.close()
    return rows


# --- Settings ---

def get_setting(key, default=None):
    conn = get_db()
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    conn.close()
    return row["value"] if row else default


def set_setting(key, value):
    conn = get_db()
    conn.execute(
        "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
        (key, str(value))
    )
    conn.commit()
    conn.close()
