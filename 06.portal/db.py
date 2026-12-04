"""Portal database. PostgreSQL in normal use; a SQLite file for tests and for a
quick local run. The SQL below is the common subset of the two."""
import json
import os
import sqlite3
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    email TEXT PRIMARY KEY,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tasks (
    task TEXT PRIMARY KEY,
    area TEXT NOT NULL,
    display_name TEXT NOT NULL,
    compute TEXT NOT NULL,
    running INTEGER NOT NULL,
    members TEXT NOT NULL,
    summary TEXT NOT NULL,
    synced_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS requests (
    request_id TEXT PRIMARY KEY,
    action TEXT NOT NULL,
    task TEXT NOT NULL,
    requested_by TEXT NOT NULL,
    status TEXT NOT NULL,
    note TEXT NOT NULL,
    payload TEXT NOT NULL,
    result TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS applications (
    task TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    requested_by TEXT NOT NULL,
    info TEXT NOT NULL,
    form TEXT NOT NULL,
    request_id TEXT NOT NULL,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS schedule_runs (
    task TEXT NOT NULL,
    day TEXT NOT NULL,
    kind TEXT NOT NULL,
    request_id TEXT NOT NULL,
    PRIMARY KEY (task, day, kind)
);
"""
# DISPATCHED: an UPGRADE handed every task over as its own request (followed there).
# SUPERSEDED: replaced in the queue by a newer document of the task (never started).
FINAL_STATUSES = ("SUCCEEDED", "FAILED", "PARTIAL", "REJECTED", "DISPATCHED", "SUPERSEDED")


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Database:
    """Thin wrapper: `?` placeholders everywhere, rows as dicts."""

    def __init__(self, url: str | None = None):
        self.url = url or os.environ.get("DATABASE_URL", "sqlite:///portal.db")
        self.postgres = self.url.startswith(("postgres://", "postgresql://"))

    def connect(self):
        if self.postgres:
            import psycopg2

            return psycopg2.connect(self.url)
        connection = sqlite3.connect(self.url.removeprefix("sqlite:///"))
        return connection

    def execute(self, sql: str, parameters: tuple = ()) -> list[dict]:
        connection = self.connect()
        try:
            cursor = connection.cursor()
            cursor.execute(sql.replace("?", "%s") if self.postgres else sql, parameters)
            rows = []
            if cursor.description:
                names = [column[0] for column in cursor.description]
                rows = [dict(zip(names, row)) for row in cursor.fetchall()]
            connection.commit()
            return rows
        finally:
            connection.close()

    def init(self) -> None:
        for statement in SCHEMA.split(";"):
            if statement.strip():
                self.execute(statement)

    # ------------------------------------------------------------------ users
    def user(self, email: str) -> dict | None:
        rows = self.execute("SELECT * FROM users WHERE email = ?", (email,))
        return rows[0] if rows else None

    def save_user(self, email: str, password_hash: str, role: str) -> None:
        self.execute("DELETE FROM users WHERE email = ?", (email,))
        self.execute("INSERT INTO users (email, password_hash, role, created_at) VALUES (?, ?, ?, ?)",
                     (email, password_hash, role, now()))

    # ------------------------------------------------------------------ tasks
    def replace_tasks(self, summaries: list[dict], members: dict[str, list[str]]) -> None:
        """Mirror of the Provisioner's task list (the task documents are the truth)."""
        self.execute("DELETE FROM tasks")
        for item in summaries:
            self.execute(
                "INSERT INTO tasks (task, area, display_name, compute, running, members, summary, synced_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (item["task"], item["area"], item["display_name"], item["compute"], int(item["running"]),
                 json.dumps(members.get(item["task"], [])), json.dumps(item, ensure_ascii=False), now()))

    def tasks(self) -> list[dict]:
        rows = self.execute("SELECT * FROM tasks ORDER BY task")
        for row in rows:
            row["summary"] = json.loads(row["summary"])
            row["members"] = json.loads(row["members"])
        return rows

    # ------------------------------------------------------------------ requests
    def add_request(self, payload: dict, requested_by: str, status: str, note: str, result: dict) -> None:
        task = payload.get("task", {}).get("name", "") if isinstance(payload.get("task"), dict) else payload.get("task", "")
        if payload["action"] == "BUILD_IMAGE":
            task = payload["image"]["name"]
        self.execute(
            "INSERT INTO requests (request_id, action, task, requested_by, status, note, payload, result, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (payload["request_id"], payload["action"], task, requested_by, status, note,
             json.dumps(payload, ensure_ascii=False), json.dumps(result, ensure_ascii=False), now(), now()))

    def update_request(self, request_id: str, status: str, result: dict) -> None:
        self.execute("UPDATE requests SET status = ?, result = ?, updated_at = ? WHERE request_id = ?",
                     (status, json.dumps(result, ensure_ascii=False), now(), request_id))

    # ------------------------------------------------------------------ applications (Sandbox 신청)
    # DRAFT 임시 저장 · PENDING 승인 대기 · REJECTED 반려 · SUBMITTED 승인되어 CREATE 제출됨.
    # info = 화면 정보 (분석 목적 · 기간 · 부서 · 인원 …), form = 신청 화면 값 (다시 열기 · 승인 때 사용).
    def save_application(self, task: str, status: str, requested_by: str, info: dict, form: dict,
                         request_id: str = "", reason: str = "") -> None:
        current = self.application(task)
        created = current["created_at"] if current else now()
        self.execute("DELETE FROM applications WHERE task = ?", (task,))
        self.execute(
            "INSERT INTO applications (task, status, requested_by, info, form, request_id, reason, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (task, status, requested_by, json.dumps(info, ensure_ascii=False), json.dumps(form, ensure_ascii=False),
             request_id, reason, created, now()))

    def application(self, task: str) -> dict | None:
        rows = self.execute("SELECT * FROM applications WHERE task = ?", (task,))
        return self._application(rows[0]) if rows else None

    def applications(self) -> list[dict]:
        return [self._application(row) for row in self.execute("SELECT * FROM applications ORDER BY created_at DESC")]

    @staticmethod
    def _application(row: dict) -> dict:
        row["info"] = json.loads(row["info"])
        row["form"] = json.loads(row["form"])
        return row

    def delete_application(self, task: str) -> None:
        self.execute("DELETE FROM applications WHERE task = ?", (task,))

    def requests(self, limit: int = 100, task: str = "") -> list[dict]:
        if task:
            rows = self.execute("SELECT * FROM requests WHERE task = ? ORDER BY created_at DESC LIMIT ?", (task, limit))
        else:
            rows = self.execute("SELECT * FROM requests ORDER BY created_at DESC LIMIT ?", (limit,))
        for row in rows:
            row["result"] = json.loads(row["result"])
        return rows

    def request(self, request_id: str) -> dict | None:
        rows = self.execute("SELECT * FROM requests WHERE request_id = ?", (request_id,))
        if not rows:
            return None
        rows[0]["result"] = json.loads(rows[0]["result"])
        rows[0]["payload"] = json.loads(rows[0]["payload"])
        return rows[0]

    def open_requests(self) -> list[dict]:
        marks = ", ".join("?" for _ in FINAL_STATUSES)
        return self.execute(f"SELECT request_id FROM requests WHERE status NOT IN ({marks})", FINAL_STATUSES)

    # ------------------------------------------------------------------ schedule
    def schedule_done(self, task: str, day: str, kind: str) -> bool:
        return bool(self.execute(
            "SELECT 1 AS done FROM schedule_runs WHERE task = ? AND day = ? AND kind = ?", (task, day, kind)))

    def mark_schedule(self, task: str, day: str, kind: str, request_id: str) -> None:
        if not self.schedule_done(task, day, kind):
            self.execute("INSERT INTO schedule_runs (task, day, kind, request_id) VALUES (?, ?, ?, ?)",
                         (task, day, kind, request_id))
